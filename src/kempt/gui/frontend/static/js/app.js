"use strict";

const $ = (id) => document.getElementById(id);
const state = { bridge: null, data: null, inboxes: [], view: "home", action: null, summary: null, pending: false, language: "en", strings: {} };
let number = new Intl.NumberFormat("en");

// Translate a key from the catalog loaded from the bridge; {name} placeholders are filled from vars.
function t(key, vars) {
  const text = state.strings[key] ?? key;
  return vars ? text.replace(/\{(\w+)\}/g, (match, name) => (name in vars ? String(vars[name]) : match)) : text;
}

// Static markup carries data-i18n (textContent), data-i18n-aria-label and data-i18n-title.
function applyI18n(root = document) {
  document.documentElement.lang = state.language;
  for (const element of root.querySelectorAll("[data-i18n]")) element.textContent = t(element.dataset.i18n);
  for (const element of root.querySelectorAll("[data-i18n-aria-label]")) element.setAttribute("aria-label", t(element.dataset.i18nAriaLabel));
  for (const element of root.querySelectorAll("[data-i18n-title]")) element.title = t(element.dataset.i18nTitle);
  for (const element of root.querySelectorAll("[data-i18n-placeholder]")) element.placeholder = t(element.dataset.i18nPlaceholder);
}

async function loadI18n() {
  const result = await call("i18n_catalog");
  state.language = result.language;
  state.strings = result.strings;
  number = new Intl.NumberFormat(state.language);
  applyI18n();
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(label, action, className) {
  const element = node("button", label, className);
  element.type = "button";
  element.addEventListener("click", action);
  return element;
}

function call(method, ...args) {
  return new Promise((resolve, reject) => {
    state.bridge[method](...args, (response) => {
      try {
        const result = typeof response === "string" && method !== "pick_folder" ? JSON.parse(response) : response;
        if (result?.ok === false) throw new Error(result.message || t("ui.error_operation_failed"));
        resolve(result);
      } catch (error) {
        reject(error);
      }
    });
  });
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 1024) return (bytes || 0) + " " + t("ui.unit_b");
  if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + " " + t("ui.unit_kb");
  const megabytes = new Intl.NumberFormat(state.language, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(bytes / (1024 * 1024));
  return megabytes + " " + t("ui.unit_mb");
}

function fileExt(name) {
  const idx = name.lastIndexOf(".");
  return idx > 0 ? name.slice(idx).toUpperCase() : t("ui.ext_file");
}

function shortTarget(fullPath) {
  const parts = String(fullPath || "").replaceAll("/", "\\").split("\\").filter(Boolean);
  return parts.length >= 2 ? parts.slice(-2).join(" / ") : fullPath;
}

function showToast(message, error = false) {
  const container = $("toast-container");
  if (!container || !message) return;
  const el = node("div", message, error ? "toast error" : "toast");
  container.append(el);
  setTimeout(() => el.remove(), error ? 6000 : 4200);
}

function notify(message = "", error = false) {
  if (!message) {
    $("notice").textContent = "";
    $("notice").hidden = true;
    $("notice").classList.remove("error");
    return;
  }
  if (error) {
    $("notice").textContent = message;
    $("notice").hidden = false;
    $("notice").classList.add("error");
    showToast(message, true);
  } else {
    $("notice").hidden = true;
    showToast(message, false);
  }
}

function showError(error) {
  notify(error.message, true);
}

function show(view) {
  state.view = view;
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== view;
  for (const tab of document.querySelectorAll("nav button")) {
    if (tab.dataset.view === view) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
  if (view === "review") refreshReview().catch(showError);
  if (view === "history") refreshHistory().catch(showError);
}

function updateControls() {
  const blocked = !state.data || state.action !== null || state.pending;
  const canRun = state.data?.settings.inboxes.some((item) => item.enabled && Object.values(item.routes).some(Boolean));
  for (const id of ["preview", "cleanup"]) $(id).disabled = blocked || !canRun || state.data?.paused;
  for (const id of ["add-source", "save-folders", "save-schedule", "auto-enabled", "language-select"]) $(id).disabled = blocked;
  $("toggle-pause").disabled = !state.data || state.pending;
  $("windows-startup").disabled = !state.data || state.pending;
  for (const control of document.querySelectorAll("[data-review-action]")) {
    control.disabled = blocked || control.dataset.unavailable === "true";
  }
}

function renderStatus() {
  const { settings, task, paused } = state.data;
  const running = settings.enabled && task.matches_config && !paused;
  $("schedule-state").textContent = paused ? t("ui.schedule_paused") : running ? t("ui.schedule_on") : settings.enabled ? t("ui.schedule_needs_save") : t("ui.schedule_off");
  $("schedule-state").classList.toggle("active", running);
  const next = task.next_run ? new Date(task.next_run) : null;
  $("next-run").textContent = running
    ? next && Number.isFinite(next.getTime()) ? t("ui.next_run", { time: next.toLocaleString(state.language) }) : t("ui.next_run_daily", { time: settings.at })
    : settings.enabled && !paused ? t("ui.schedule_mismatch") : "";
  $("active-sources").textContent = settings.inboxes.filter((item) => item.enabled)
    .map((item) => item.name).join(" · ") || t("ui.no_active_sources");
  const last = state.data.last_auto_run || state.data.last_run;
  if (last) {
    const time = new Date(last.started_at);
    const label = last.mode === "auto" ? t("ui.last_cleanup") : t("ui.last_check");
    const status = { completed: t("ui.last_status_completed"), aborted: t("ui.last_status_aborted"), running: t("ui.last_status_running"), recovered: t("ui.last_status_recovered") };
    $("last-run").textContent = label + " · " + (status[last.status] || last.status) +
      (Number.isFinite(time.getTime()) ? " · " + time.toLocaleString(state.language) : "");
  } else {
    $("last-run").textContent = t("ui.no_runs");
  }
  const reviewTab = document.querySelector('[data-view="review"]');
  reviewTab.setAttribute("aria-label", t("ui.review_aria", { count: state.data.review_count }));
  const badge = $("review-badge");
  if (badge) {
    badge.textContent = number.format(state.data.review_count || 0);
    badge.hidden = !(state.data.review_count > 0);
  }
  if ($("kpi-moved")) $("kpi-moved").textContent = number.format(state.data.total_moved || 0);
  if ($("kpi-review")) $("kpi-review").textContent = number.format(state.data.review_count || 0);
  if ($("kpi-l2")) $("kpi-l2").textContent = number.format(state.data.l2_profiles || 0);
  if ($("kpi-guard")) $("kpi-guard").textContent = paused ? t("ui.guard_paused") : state.data.recovery_conflicts ? t("ui.guard_conflict") : t("ui.guard_active");
  if ($("onboarding-card")) $("onboarding-card").hidden = Boolean(last);
  renderLearnedProfiles();
  $("pause-label").textContent = paused ? t("ui.pause_label_resume") : t("ui.pause_label_stop");
  $("pause-description").textContent = paused ? t("ui.pause_desc_paused") : t("ui.pause_desc_stop");
  if (state.data.recovery_conflicts && !state.action) {
    notify(t("ui.recovery_notice"), true);
  }
  $("windows-startup").checked = state.data.startup;
  updateControls();
}

async function changeLanguage() {
  const select = $("language-select");
  const previous = state.data.settings.language || state.language;
  if (select.value === previous) return;
  const settings = structuredClone(state.data.settings);
  settings.language = select.value;
  state.pending = true;
  updateControls();
  try {
    state.data = await call("personal_save", JSON.stringify(settings));
    await loadI18n();
    select.value = state.data.settings.language || state.language;
    fillSchedule();
    renderInboxes();
    renderStatus();
    show(state.view);
  } catch (error) {
    select.value = previous;
    throw error;
  } finally {
    state.pending = false;
    updateControls();
  }
}

async function togglePause() {
  state.pending = true;
  updateControls();
  try {
    const result = await call("pause_set", !state.data.paused);
    state.data.paused = result.paused;
    notify(result.paused
      ? t("ui.toast_paused")
      : t("ui.toast_resumed"));
    renderStatus();
  } finally {
    state.pending = false;
    updateControls();
  }
}

async function toggleStartup() {
  state.pending = true;
  updateControls();
  try {
    const result = await call("personal_startup", $("windows-startup").checked);
    state.data.startup = result.startup;
    notify(result.startup ? t("ui.toast_startup_on") : t("ui.toast_startup_off"));
  } finally {
    state.pending = false;
    renderStatus();
  }
}

function fillSchedule() {
  const { settings } = state.data;
  $("auto-enabled").checked = settings.enabled;
  $("schedule-at").value = settings.at;
  $("schedule-mode").value = settings.mode;
  $("catch-up").checked = settings.catch_up;
  if ($("cond-ac")) $("cond-ac").checked = Boolean(settings.on_ac_only);
  if ($("cond-fullscreen")) $("cond-fullscreen").checked = Boolean(settings.skip_fullscreen);
}

function renderLearnedProfiles() {
  const card = $("l2-card");
  const list = $("l2-profiles-list");
  if (!card || !list) return;
  const profiles = state.data?.l2_profile_list || [];
  card.hidden = profiles.length === 0;
  if (!profiles.length) return;
  $("l2-summary-pill").textContent = t("ui.profiles_pill", { count: number.format(profiles.length) });
  list.replaceChildren();
  for (const prof of profiles) {
    const row = node("div", undefined, "ops-row");
    const info = node("div");
    info.append(
      node("strong", prof.label),
      node("p", prof.source_root, "small path"),
    );
    const metrics = node("span",
      t("ui.profile_metrics", { samples: number.format(prof.samples), decisions: number.format(prof.total_decisions), pct: prof.wilson_pct }),
      "small",
    );
    const pill = node("span", prof.is_demoted ? t("ui.profile_demoted") : prof.wilson_pct >= 98 ? t("ui.profile_auto") : t("ui.profile_learning"),
      prof.wilson_pct >= 98 && !prof.is_demoted ? "pill active" : "pill");
    row.append(info, metrics, pill);
    list.append(row);
  }
}

function renderInboxes() {
  const root = $("inboxes");
  root.replaceChildren();
  if (!state.inboxes.length) root.append(node("p", t("ui.inbox_empty"), "empty"));
  for (const [index, item] of state.inboxes.entries()) {
    const card = node("article", undefined, "card");
    const header = node("div", undefined, "inbox-header");
    const title = node("div");
    title.append(node("h2", item.name), node("p", item.path, "small"));
    const controls = node("div", undefined, "folder-action");
    const enabled = node("label", undefined, "small check");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.checked = item.enabled;
    checkbox.addEventListener("change", () => { item.enabled = checkbox.checked; });
    enabled.append(checkbox, " " + t("ui.inbox_enabled"));
    controls.append(enabled, button(t("ui.inbox_remove"), () => {
      state.inboxes.splice(index, 1);
      renderInboxes();
    }));
    header.append(title, controls);
    const details = node("details");
    details.open = index === 0;
    details.append(node("summary", t("ui.inbox_details")));
    const routes = node("div", undefined, "routes");
    const hints = Array.from(state.data.categories);
    for (const category of hints) {
      const wrapper = node("div", undefined, "route");
      const label = node("label", category.label);
      const input = node("input");
      input.value = item.routes[category.id] || "";
      input.placeholder = t("ui.route_placeholder");
      input.maxLength = 200;
      if (category.extensions.length) label.title = category.extensions.join(", ");
      input.addEventListener("input", () => { item.routes[category.id] = input.value.trim(); });
      label.append(input);
      wrapper.append(label);
      routes.append(wrapper);
    }
    const exclude = node("label", t("ui.exclude_label"), "exclude small");
    const patterns = node("input");
    patterns.value = item.exclude.join(", ");
    patterns.placeholder = t("ui.exclude_placeholder");
    patterns.addEventListener("input", () => {
      item.exclude = patterns.value.split(",").map((value) => value.trim()).filter(Boolean);
    });
    exclude.append(patterns);
    details.append(node("p", t("ui.routes_hint"), "small"), routes);
    const hasDocFolders = Object.keys(item.document_folders || {}).length > 0;
    if (hasDocFolders) {
      const documentRules = node("div", undefined, "document-rules");
      documentRules.append(node("h3", t("ui.docs_title")));
      documentRules.append(node("p", t("ui.docs_desc"), "small"));
      const fields = node("div", undefined, "routes");
      for (const [topic, labelText] of Object.entries(state.data.document_topics)) {
        const wrapper = node("div", undefined, "route");
        const label = node("label", labelText);
        const input = node("input");
        input.value = item.document_folders[topic] || "";
        input.placeholder = t("ui.docs_placeholder");
        input.maxLength = 200;
        input.addEventListener("input", () => { item.document_folders[topic] = input.value.trim(); });
        label.append(input);
        wrapper.append(label);
        fields.append(wrapper);
      }
      documentRules.append(fields);
      const projectRules = node("label", t("ui.projects_label"), "exclude small");
      const projectText = node("textarea");
      projectText.rows = 3;
      projectText.placeholder = t("ui.projects_placeholder");
      projectText.value = (item.projects || []).map((project) => {
        const words = project.keywords.join(", ");
        const doms = (project.domains || []).length ? " | " + project.domains.join(", ") : "";
        return project.name + ": " + words + doms;
      }).join("\n");
      projectText.addEventListener("input", () => {
        item.projects = projectText.value.split("\n").filter((line) => line.trim()).map((line) => {
          const split = line.indexOf(":");
          const name = split < 0 ? line.trim() : line.slice(0, split).trim();
          const rhs = split < 0 ? "" : line.slice(split + 1);
          const [kwPart, domPart = ""] = rhs.split("|");
          return {
            name,
            keywords: kwPart.split(",").map((word) => word.trim()).filter(Boolean),
            domains: domPart.split(",").map((dom) => dom.trim()).filter(Boolean),
          };
        });
      });
      projectRules.append(projectText);
      documentRules.append(projectRules, node("p", t("ui.projects_hint"), "small"));
      details.append(documentRules);
    } else {
      details.append(button(t("ui.docs_enable"), () => {
        item.document_folders = structuredClone(state.data.document_topic_suggestions?.[item.path] ?? state.data.document_topics);
        renderInboxes();
      }));
    }
    details.append(exclude);
    card.append(header, details);
    root.append(card);
  }
}

async function addFolder() {
  const path = await call("pick_folder");
  if (!path) return;
  const inbox = await call("personal_add", path);
  if (state.inboxes.some((item) => item.path.toLowerCase() === inbox.path.toLowerCase())) {
    throw new Error(t("ui.folder_duplicate"));
  }
  state.inboxes.push(inbox);
  renderInboxes();
  const last = $("inboxes").lastElementChild;
  last.querySelector("details").open = true;
  last.scrollIntoView({ block: "nearest" });
  notify(t("ui.folder_added"));
}

async function save(kind) {
  const settings = structuredClone(state.data.settings);
  if (kind === "schedule") {
    if (!$("schedule-at").reportValidity()) return;
    Object.assign(settings, {
      enabled: $("auto-enabled").checked,
      at: $("schedule-at").value,
      mode: $("schedule-mode").value,
      catch_up: $("catch-up").checked,
      on_ac_only: $("cond-ac") ? $("cond-ac").checked : false,
      skip_fullscreen: $("cond-fullscreen") ? $("cond-fullscreen").checked : false,
    });
  } else {
    if (!$("min-age").reportValidity()) return;
    settings.min_age_minutes = $("min-age").valueAsNumber;
    settings.inboxes = state.inboxes;
  }
  state.pending = true;
  updateControls();
  try {
    state.data = await call("personal_save", JSON.stringify(settings));
    notify(kind === "schedule" ? t("ui.schedule_saved") : t("ui.rules_saved"));
    if (kind === "schedule") fillSchedule();
    renderStatus();
  } finally {
    state.pending = false;
    updateControls();
  }
}

function confirmAction(title, message, actionLabel) {
  const dialog = $("confirm");
  $("confirm-title").textContent = title;
  $("confirm-message").textContent = message;
  $("confirm-action").textContent = actionLabel;
  dialog.returnValue = "";
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
    dialog.showModal();
  });
}

async function start(dryRun) {
  if (state.action) return;
  if (!dryRun && !await confirmAction(t("ui.confirm_cleanup_title"), t("ui.confirm_cleanup_message"), t("ui.cleanup"))) return;
  state.action = dryRun ? "preview" : "cleanup";
  state.summary = null;
  $("plan").replaceChildren();
  $("plan-container").hidden = true;
  $("run-warnings").replaceChildren();
  $("run-title").textContent = dryRun ? t("ui.run_title_preview") : t("ui.run_title_cleanup");
  $("run-state").textContent = t("ui.run_state_running");
  $("run-summary").textContent = t("ui.run_reading");
  $("run-panel").hidden = false;
  if ($("run-progress")) $("run-progress").hidden = false;
  if ($("cancel-run")) $("cancel-run").hidden = false;
  notify();
  updateControls();
  try {
    await call("personal_run", dryRun);
  } catch (error) {
    state.action = null;
    $("run-progress").hidden = true;
    $("cancel-run").hidden = true;
    $("run-state").textContent = t("ui.run_state_error");
    $("run-summary").textContent = error.message;
    updateControls();
    throw error;
  }
}

function onEvent(raw) {
  const event = JSON.parse(raw);
  if (state.action === "review" || state.action === "recovery") {
    if (event.message) state.reviewMessage = event.message;
    return;
  }
  if (event.type === "decision" && state.action !== "rollback") {
    const row = node("tr");
    const fileCell = node("td", shortTarget(event.file));
    fileCell.title = event.file;
    const dstCell = node("td", shortTarget(event.destination));
    dstCell.title = event.destination;
    const reasonCell = node("td");
    reasonCell.append(node("span", event.reason || t("ui.reason_default"), "reason-pill"));
    row.append(fileCell, dstCell, reasonCell);
    $("plan").append(row);
    $("plan-container").hidden = false;
  } else if (event.type === "run_finished") {
    state.summary = event;
  } else if (["warning", "error", "run_skipped", "fuse_tripped", "log"].includes(event.type)
             || event.state === "FAILED") {
    const message = event.message || event.reason || event.error;
    if (message && state.action === "rollback") notify(message);
    else if (message) $("run-warnings").append(node("p", message));
  }
}

function onFinished(code) {
  const action = state.action;
  state.action = null;
  if ($("run-progress")) $("run-progress").hidden = true;
  if ($("cancel-run")) $("cancel-run").hidden = true;
  updateControls();
  if (action === "review") {
    notify(state.reviewMessage || t("ui.no_response"), code !== 0);
    refreshReview().catch(showError);
    call("personal_get").then((data) => { state.data = data; renderStatus(); }).catch(showError);
    return;
  }
  if (action === "recovery") {
    notify(state.reviewMessage || t("ui.no_response"), code !== 0);
    refreshHistory().catch(showError);
    call("personal_get").then((data) => { state.data = data; renderStatus(); }).catch(showError);
    return;
  }
  if (action === "rollback") {
    notify(code === 0 ? t("ui.rollback_ok") : t("ui.rollback_partial"), code !== 0);
    refreshHistory().catch(showError);
    return;
  }
  if (!action) return;
  const stats = state.summary;
  $("run-state").textContent = stats?.paused ? t("ui.run_state_stopped") : code === 20 ? t("ui.run_state_skipped") : stats?.warnings ? t("ui.run_state_warnings") : code === 0 || code === 10 ? t("ui.run_state_done") : t("ui.run_state_errors");
  if (!stats) {
    $("run-summary").textContent = code === 20 ? t("ui.run_check_pause") : t("ui.run_no_report");
  } else {
    const counts = [
      t("ui.count_scanned", { n: number.format(stats.scanned) }),
      t(action === "preview" ? "ui.count_to_move" : "ui.count_moved", { n: number.format(stats.moves) }),
      t("ui.count_to_review", { n: number.format(stats.to_review) }),
      t("ui.count_skipped", { n: number.format(stats.skipped) }),
    ];
    if (stats.deferred) counts.push(t("ui.count_deferred", { n: number.format(stats.deferred) }));
    if (stats.errors) counts.push(t("ui.count_errors", { n: number.format(stats.errors) }));
    if (stats.warnings) counts.push(t("ui.count_warnings", { n: number.format(stats.warnings) }));
    $("run-summary").textContent = counts.join(" · ");
  }
  if (action === "cleanup") {
    $("plan-container").hidden = true;
    $("plan").replaceChildren();
  }
  call("personal_get").then((data) => { state.data = data; renderStatus(); }).catch(showError);
}

async function refreshReview() {
  const items = await call("personal_review");
  const root = $("review-folders");
  root.replaceChildren();
  if (!items.length) root.append(node("p", t("ui.review_empty"), "empty"));
  for (const item of items) {
    const card = node("article", undefined, "card review-card");
    const header = node("div", undefined, "card-top");
    const title = node("div");
    title.append(node("h2", item.label), node("p", item.path, "small path"),
      node("p", item.error || t("ui.review_count", { count: number.format(item.count) }), "small"));
    const open = button(t("ui.open_explorer"), () => call("personal_open_review", item.root).catch(showError));
    open.disabled = Boolean(item.error);
    header.append(title, open);
    card.append(header);
    const listId = "targets-" + item.root.replace(/[^a-zA-Z0-9_-]/g, "_");
    const datalist = document.createElement("datalist");
    datalist.id = listId;
    for (const suggestion of state.data?.suggested_targets?.[item.root] || []) {
      const opt = document.createElement("option");
      opt.value = suggestion;
      datalist.append(opt);
    }
    card.append(datalist);
    for (const file of item.files) {
      const row = node("div", undefined, "review-row");
      const text = node("div", undefined, "review-details");
      const metaRow = node("div", undefined, "file-meta-row");
      metaRow.append(
        node("span", fileExt(file.name), "ext-pill"),
        node("strong", file.name),
        node("span", formatBytes(file.size), "small"),
      );
      text.append(metaRow, node("p", file.reason, "small"));
      if (file.original) {
        const origin = node("p", t("ui.review_origin", { path: file.original }), "small path");
        text.append(origin);
      }
      const actions = node("div", undefined, "actions");
      const moveBox = node("div", undefined, "move-learn");
      const targetInput = node("input");
      targetInput.setAttribute("list", listId);
      targetInput.placeholder = t("ui.review_target_placeholder");
      const moveBtn = button(t("ui.review_move_learn"), () => {
        const folder = targetInput.value.trim();
        if (!folder) { notify(t("ui.review_folder_required"), true); return; }
        reviewMoveLearn(item, file, folder).catch(showError);
      });
      moveBtn.dataset.reviewAction = "move";
      moveBox.append(targetInput, moveBtn);
      actions.append(moveBox);
      for (const [action, label, style] of [
        ["confirm", t("ui.review_confirm"), "primary"],
        ["return", t("ui.review_return"), ""],
        ["trash", t("ui.review_trash"), "danger"],
      ]) {
        const control = button(label, () => reviewAction(action, item, file).catch(showError), style);
        control.dataset.reviewAction = action;
        control.dataset.unavailable = String(action === "return" && !file.original);
        if (control.dataset.unavailable === "true") control.title = t("ui.review_return_unavailable");
        actions.append(control);
      }
      row.append(text, actions);
      card.append(row);
    }
    root.append(card);
  }
  updateControls();
}

async function reviewMoveLearn(inbox, file, targetFolder) {
  if (state.action) return;
  state.action = "review";
  state.reviewMessage = "";
  updateControls();
  try {
    await call("personal_review_move", inbox.root, file.path, file.key, targetFolder);
  } catch (error) {
    state.action = null;
    updateControls();
    throw error;
  }
}

async function reviewAction(action, inbox, file) {
  if (state.action) return;
  state.action = "review";
  state.reviewMessage = "";
  updateControls();
  try {
    await call("personal_review_action", action, inbox.root, file.path, file.key);
  } catch (error) {
    state.action = null;
    updateControls();
    throw error;
  }
}

async function refreshHistory() {
  const [items, conflicts] = await Promise.all([call("personal_history"), call("personal_conflicts")]);
  const recovery = $("recovery-conflicts");
  recovery.replaceChildren();
  for (const conflict of conflicts) {
    const card = node("article", undefined, "card recovery-card");
    card.append(node("h2", t("ui.recovery_title")));
    card.append(node("p", t("ui.recovery_desc"), "small"));
    card.append(node("p", t("ui.recovery_src", { path: conflict.src_path }), "small path"));
    card.append(node("p", t("ui.recovery_dst", { path: conflict.dst_path }), "small path"));
    if (conflict.staging_path) card.append(node("p", t("ui.recovery_staging", { path: conflict.staging_path }), "small path"));
    if (conflict.error_msg) card.append(node("p", t("ui.recovery_error", { message: conflict.error_msg }), "small path"));
    card.append(node("p", t("ui.recovery_state", { state: conflict.state }), "small"));
    card.append(button(t("ui.recovery_checked"), async () => {
      if (state.action) return;
      if (!await confirmAction(t("ui.recovery_confirm_title"), t("ui.recovery_confirm_message"), t("ui.review_confirm"))) return;
      state.action = "recovery";
      state.reviewMessage = "";
      updateControls();
      try { await call("personal_resolve_conflict", conflict.op_id); }
      catch (error) { state.action = null; updateControls(); showError(error); }
    }));
    recovery.append(card);
  }
  const root = $("history-items");
  root.replaceChildren();
  const query = ($("history-search")?.value || "").trim().toLowerCase();
  const filtered = query
    ? items.filter((item) => JSON.stringify(item).toLowerCase().includes(query))
    : items;
  if (!filtered.length) root.append(node("p", query ? t("ui.history_not_found") : t("ui.no_runs"), "empty"));
  for (const item of filtered) {
    const card = node("article", undefined, "card");
    const top = node("div", undefined, "current-card");
    const content = node("div");
    const time = new Date(item.started_at);
    const date = Number.isFinite(time.getTime()) ? time.toLocaleString(state.language) : item.started_at;
    const names = {
      "review-return": t("ui.job_review_return"),
      "review-move": t("ui.job_review_move"),
      "restore-old-sorted": t("ui.job_restore_old"),
    };
    content.append(node("h2", names[item.job_name] || (item.mode === "auto" || item.mode === "manual" ? t("ui.history_cleanup") : t("ui.history_check"))));
    const status = { completed: t("ui.history_status_completed"), aborted: t("ui.history_status_aborted"), running: t("ui.history_status_running"), recovered: t("ui.history_status_recovered") };
    content.append(node("p", date + " · " + (status[item.status] || item.status), "small"));
    if (item.stats?.scanned !== undefined || item.committed) {
      const parts = [];
      if (item.stats?.scanned !== undefined) parts.push(t("ui.count_scanned", { n: number.format(item.stats.scanned) }));
      if (item.mode === "auto") parts.push(t("ui.count_moved", { n: number.format(item.stats?.moves ?? item.committed) }));
      if (item.stats?.to_review) parts.push(t("ui.count_to_review", { n: number.format(item.stats.to_review) }));
      if (item.stats?.deferred) parts.push(t("ui.count_deferred", { n: number.format(item.stats.deferred) }));
      content.append(node("p", parts.join(" · "), "small"));
    }
    if (item.error_msg) content.append(node("p", item.error_msg, "small path"));
    top.append(content);
    const btnGroup = node("div", undefined, "actions");
    const opsBox = node("div", undefined, "ops-list");
    opsBox.hidden = true;
    if (item.committed > 0 && item.status !== "running") {
      btnGroup.append(button(t("ui.history_files"), async () => {
        if (!opsBox.hidden) { opsBox.hidden = true; return; }
        const ops = await call("personal_run_operations", item.run_id);
        opsBox.replaceChildren();
        for (const op of ops) {
          const row = node("div", undefined, "ops-row");
          row.append(node("span", op.src_path + " → " + op.dst_path, "small path"));
          if (op.state === "COMMITTED") {
            row.append(button(t("ui.history_return_file"), async () => {
              if (state.action) return;
              state.action = "rollback";
              updateControls();
              try {
                await call("personal_rollback_file", op.dst_path, op.op_id);
                notify(t("ui.history_returning_file"));
              } catch (error) {
                state.action = null;
                updateControls();
                showError(error);
              }
            }));
          }
          opsBox.append(row);
        }
        opsBox.hidden = false;
      }));
      btnGroup.append(button(t("ui.history_return_all"), async () => {
        if (state.action) return;
        if (!await confirmAction(t("ui.rollback_confirm_title"), t("ui.rollback_confirm_message"), t("ui.rollback_confirm_action"))) return;
        state.action = "rollback";
        updateControls();
        try {
          await call("personal_rollback", item.run_id);
          notify(t("ui.history_returning_files"));
        } catch (error) {
          state.action = null;
          updateControls();
          showError(error);
        }
      }));
    }
    top.append(btnGroup);
    card.append(top, opsBox);
    root.append(card);
  }
}

for (const tab of document.querySelectorAll("[data-view], [data-target]")) {
  tab.addEventListener("click", () => show(tab.dataset.view || tab.dataset.target));
}
$("preview").addEventListener("click", () => start(true).catch(showError));
$("cleanup").addEventListener("click", () => start(false).catch(showError));
$("add-source").addEventListener("click", () => addFolder().catch(showError));
$("save-folders").addEventListener("click", () => save("folders").catch(showError));
$("save-schedule").addEventListener("click", () => save("schedule").catch(showError));
$("toggle-pause").addEventListener("click", () => togglePause().catch(showError));
$("language-select").addEventListener("change", () => changeLanguage().catch(showError));
$("windows-startup").addEventListener("change", () => toggleStartup().catch(showError));
$("refresh-history").addEventListener("click", () => refreshHistory().catch(showError));
if ($("history-search")) $("history-search").addEventListener("input", () => refreshHistory().catch(showError));
if ($("cancel-run")) $("cancel-run").addEventListener("click", () => call("run_cancel").then((r) => notify(r.message)).catch(showError));
window.addEventListener("keydown", (e) => {
  if (!e.ctrlKey || e.altKey || e.shiftKey) return;
  const views = { "1": "home", "2": "sources", "3": "review", "4": "history", "5": "help" };
  if (views[e.key]) { e.preventDefault(); show(views[e.key]); }
});

if (typeof qt === "undefined") {
  notify("Start Kempt to use this window.", true);
} else {
  new QWebChannel(qt.webChannelTransport, async (channel) => {
    state.bridge = channel.objects.bridge;
    state.bridge.runner_event.connect(onEvent);
    state.bridge.runner_finished.connect(onFinished);
    try {
      await loadI18n();
      state.data = await call("personal_get");
      state.inboxes = structuredClone(state.data.settings.inboxes);
      $("min-age").value = state.data.settings.min_age_minutes;
      $("language-select").value = state.data.settings.language || state.language;
      fillSchedule();
      renderInboxes();
      renderStatus();
    } catch (error) { showError(error); }
  });
}
