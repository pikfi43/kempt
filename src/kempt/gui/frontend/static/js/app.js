"use strict";

const $ = (id) => document.getElementById(id);
const state = { bridge: null, data: null, inboxes: [], view: "home", action: null, summary: null, pending: false };
const number = new Intl.NumberFormat("ru");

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
        if (result?.ok === false) throw new Error(result.message || "Операция не выполнена.");
        resolve(result);
      } catch (error) {
        reject(error);
      }
    });
  });
}

function notify(message = "", error = false) {
  $("notice").textContent = message;
  $("notice").hidden = !message;
  $("notice").classList.toggle("error", error);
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
  for (const id of ["add-source", "save-folders", "save-schedule", "auto-enabled"]) $(id).disabled = blocked;
  $("toggle-pause").disabled = !state.data || state.pending;
  $("windows-startup").disabled = !state.data || state.pending;
  for (const control of document.querySelectorAll("[data-review-action]")) {
    control.disabled = blocked || control.dataset.unavailable === "true";
  }
}

function renderStatus() {
  const { settings, task, paused } = state.data;
  const running = settings.enabled && task.matches_config && !paused;
  $("schedule-state").textContent = paused ? "На паузе" : running ? "Включено" : settings.enabled ? "Нужно сохранить" : "Выключено";
  $("schedule-state").classList.toggle("active", running);
  const next = task.next_run ? new Date(task.next_run) : null;
  $("next-run").textContent = running
    ? next && Number.isFinite(next.getTime()) ? "Следующий запуск " + next.toLocaleString("ru") : "Каждый день в " + settings.at
    : settings.enabled && !paused ? "Расписание в Windows отличается от настроек. Сохраните его заново." : "";
  $("active-sources").textContent = settings.inboxes.filter((item) => item.enabled)
    .map((item) => item.name).join(" · ") || "Выберите папки в разделе «Папки и правила».";
  const last = state.data.last_auto_run || state.data.last_run;
  if (last) {
    const time = new Date(last.started_at);
    const label = last.mode === "auto" ? "Последняя уборка" : "Последняя проверка";
    const status = { completed: "завершена", aborted: "ошибка", running: "в процессе", recovered: "восстановлена" };
    $("last-run").textContent = label + " · " + (status[last.status] || last.status) +
      (Number.isFinite(time.getTime()) ? " · " + time.toLocaleString("ru") : "");
  } else {
    $("last-run").textContent = "Запусков пока нет.";
  }
  const reviewTab = document.querySelector('[data-view="review"]');
  reviewTab.setAttribute("aria-label", "На проверку, файлов " + state.data.review_count);
  $("pause-label").textContent = paused ? "Возобновить Kempt" : "Остановить Kempt";
  $("pause-description").textContent = paused ? "Ручная и ежедневная уборка на паузе." : "Ставит ручную и ежедневную уборку на паузу.";
  if (state.data.recovery_conflicts && !state.action) {
    notify("Есть проблема восстановления. Откройте историю, чтобы проверить файлы.", true);
  }
  $("windows-startup").checked = state.data.startup;
  updateControls();
}

async function togglePause() {
  state.pending = true;
  updateControls();
  try {
    const result = await call("pause_set", !state.data.paused);
    state.data.paused = result.paused;
    notify(result.paused
      ? "Kempt на паузе. Если файл уже перемещается, приложение завершит эту операцию."
      : "Kempt возобновлён. Ручная уборка снова доступна.");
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
    notify(result.startup ? "Kempt будет открываться при входе в Windows." : "Открытие окна при входе в Windows выключено.");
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
}

function renderInboxes() {
  const root = $("inboxes");
  root.replaceChildren();
  if (!state.inboxes.length) root.append(node("p", "Добавьте папку, где скапливаются файлы.", "empty"));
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
    enabled.append(checkbox, " Сортировать");
    controls.append(enabled, button("Убрать из списка", () => {
      state.inboxes.splice(index, 1);
      renderInboxes();
    }));
    header.append(title, controls);
    const details = node("details");
    details.open = index === 0;
    details.append(node("summary", "Папки назначения и исключения"));
    const routes = node("div", undefined, "routes");
    const hints = Array.from(state.data.categories);
    for (const category of hints) {
      const wrapper = node("div", undefined, "route");
      const label = node("label", category.label);
      const input = node("input");
      input.value = item.routes[category.id] || "";
      input.placeholder = "Оставлять на месте";
      input.maxLength = 200;
      if (category.extensions.length) label.title = category.extensions.join(", ");
      input.addEventListener("input", () => { item.routes[category.id] = input.value.trim(); });
      label.append(input);
      wrapper.append(label);
      routes.append(wrapper);
    }
    const exclude = node("label", "Исключить файлы по имени или маске", "exclude small");
    const patterns = node("input");
    patterns.value = item.exclude.join(", ");
    patterns.placeholder = "Например, *.log, work-*";
    patterns.addEventListener("input", () => {
      item.exclude = patterns.value.split(",").map((value) => value.trim()).filter(Boolean);
    });
    exclude.append(patterns);
    details.append(node("p", "Введите имя подпапки. Пустое поле оставляет эту категорию на месте.", "small"), routes);
    if (Object.keys(item.document_folders || {}).length) {
      const documentRules = node("div", undefined, "document-rules");
      documentRules.append(node("h3", "Подпапки документов"));
      documentRules.append(node("p", "Тема определяется по имени, заголовку или началу текста. Если тема неясна, файл останется в общей папке документов.", "small"));
      const fields = node("div", undefined, "routes");
      for (const [topic, labelText] of Object.entries(state.data.document_topics)) {
        const wrapper = node("div", undefined, "route");
        const label = node("label", labelText);
        const input = node("input");
        input.value = item.document_folders[topic] || "";
        input.placeholder = "Общая папка документов";
        input.maxLength = 200;
        input.addEventListener("input", () => { item.document_folders[topic] = input.value.trim(); });
        label.append(input);
        wrapper.append(label);
        fields.append(wrapper);
      }
      documentRules.append(fields);
      const projectRules = node("label", "Проекты и ключевые слова", "exclude small");
      const projectText = node("textarea");
      projectText.rows = 3;
      projectText.placeholder = "ORION: orion, орион\nУчёба: college";
      projectText.value = (item.projects || []).map((project) => project.name + ": " + project.keywords.join(", ")).join("\n");
      projectText.addEventListener("input", () => {
        item.projects = projectText.value.split("\n").filter((line) => line.trim()).map((line) => {
          const split = line.indexOf(":");
          return { name: split < 0 ? line.trim() : line.slice(0, split).trim(),
            keywords: split < 0 ? [] : line.slice(split + 1).split(",").map((word) => word.trim()).filter(Boolean) };
        });
      });
      projectRules.append(projectText);
      documentRules.append(projectRules, node("p", "По одному проекту на строку. Файлы с ключевым словом в названии попадут в Документы / Проекты / название проекта.", "small"));
      details.append(documentRules);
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
    throw new Error("Эта папка уже в списке.");
  }
  state.inboxes.push(inbox);
  renderInboxes();
  const last = $("inboxes").lastElementChild;
  last.querySelector("details").open = true;
  last.scrollIntoView({ block: "nearest" });
  notify("Папка добавлена в список. Сохраните правила, чтобы включить её в уборку.");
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
    notify(kind === "schedule" ? "Расписание сохранено." : "Правила сохранены.");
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
  if (!dryRun && !await confirmAction("Начать уборку?", "Kempt заново проверит папки и переместит файлы по сохранённым правилам. Результат появится в истории.", "Начать уборку")) return;
  state.action = dryRun ? "preview" : "cleanup";
  state.summary = null;
  $("plan").replaceChildren();
  $("plan-container").hidden = true;
  $("run-warnings").replaceChildren();
  $("run-title").textContent = dryRun ? "Проверка файлов" : "Уборка файлов";
  $("run-state").textContent = "Выполняется";
  $("run-summary").textContent = "Читаем выбранные папки…";
  $("run-panel").hidden = false;
  notify();
  updateControls();
  try {
    await call("personal_run", dryRun);
  } catch (error) {
    state.action = null;
    $("run-state").textContent = "Ошибка";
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
    row.append(node("td", event.file), node("td", event.destination), node("td", event.reason || "По правилу сортировки"));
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
  updateControls();
  if (action === "review") {
    notify(state.reviewMessage || "Операция завершилась без ответа.", code !== 0);
    refreshReview().catch(showError);
    call("personal_get").then((data) => { state.data = data; renderStatus(); }).catch(showError);
    return;
  }
  if (action === "recovery") {
    notify(state.reviewMessage || "Операция завершилась без ответа.", code !== 0);
    refreshHistory().catch(showError);
    call("personal_get").then((data) => { state.data = data; renderStatus(); }).catch(showError);
    return;
  }
  if (action === "rollback") {
    notify(code === 0 ? "Файлы из запуска возвращены." : "Откат выполнен частично. Изменённые или недоступные файлы оставлены на месте.", code !== 0);
    refreshHistory().catch(showError);
    return;
  }
  if (!action) return;
  const stats = state.summary;
  $("run-state").textContent = stats?.paused ? "Остановлено" : code === 20 ? "Пропущено" : stats?.warnings ? "Есть предупреждения" : code === 0 || code === 10 ? "Готово" : "Есть ошибки";
  if (!stats) {
    $("run-summary").textContent = code === 20 ? "Проверьте паузу и другие запуски Kempt." : "Операция завершилась без отчёта.";
  } else {
    const counts = [
      "Проверено " + number.format(stats.scanned),
      (action === "preview" ? "К перемещению " : "Перемещено ") + number.format(stats.moves),
      "На проверку " + number.format(stats.to_review),
      "Оставлено " + number.format(stats.skipped),
    ];
    if (stats.deferred) counts.push("Отложено " + number.format(stats.deferred));
    if (stats.errors) counts.push("Ошибок " + number.format(stats.errors));
    if (stats.warnings) counts.push("Предупреждений " + number.format(stats.warnings));
    $("run-summary").textContent = counts.join(" · ");
  }
  if (action === "cleanup") $("plan-container").hidden = true;
  call("personal_get").then((data) => { state.data = data; renderStatus(); }).catch(showError);
}

async function refreshReview() {
  const items = await call("personal_review");
  const root = $("review-folders");
  root.replaceChildren();
  if (!items.length) root.append(node("p", "Настройте папку «На проверку» в правилах источника.", "empty"));
  for (const item of items) {
    const card = node("article", undefined, "card review-card");
    const header = node("div", undefined, "card-top");
    const title = node("div");
    title.append(node("h2", item.label), node("p", item.path, "small path"),
      node("p", item.error || "Файлов " + number.format(item.count), "small"));
    const open = button("Открыть в Проводнике", () => call("personal_open_review", item.root).catch(showError));
    open.disabled = Boolean(item.error);
    header.append(title, open);
    card.append(header);
    for (const file of item.files) {
      const row = node("div", undefined, "review-row");
      const text = node("div", undefined, "review-details");
      text.append(node("strong", file.name), node("p", file.reason, "small"));
      if (file.original) {
        const origin = node("p", "Исходное место " + file.original, "small path");
        text.append(origin);
      }
      const actions = node("div", undefined, "actions");
      for (const [action, label, style] of [
        ["confirm", "Подтвердить", "primary"],
        ["return", "Вернуть назад", ""],
        ["trash", "В Корзину", "danger"],
      ]) {
        const control = button(label, () => reviewAction(action, item, file).catch(showError), style);
        control.dataset.reviewAction = action;
        control.dataset.unavailable = String(action === "return" && !file.original);
        if (control.dataset.unavailable === "true") control.title = "Исходный путь отсутствует в журнале.";
        actions.append(control);
      }
      row.append(text, actions);
      card.append(row);
    }
    root.append(card);
  }
  updateControls();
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
    card.append(node("h2", "Требуется проверить файлы"));
    card.append(node("p", "После прерванной операции Kempt не может определить состояние файлов. Уборка остановлена до твоей проверки.", "small"));
    card.append(node("p", "Исходный путь: " + conflict.src_path, "small path"));
    card.append(node("p", "Путь назначения: " + conflict.dst_path, "small path"));
    if (conflict.staging_path) card.append(node("p", "Временный файл: " + conflict.staging_path, "small path"));
    if (conflict.error_msg) card.append(node("p", "Ошибка: " + conflict.error_msg, "small path"));
    card.append(node("p", "Состояние операции: " + conflict.state, "small"));
    card.append(button("Я проверил файлы", async () => {
      if (state.action) return;
      if (!await confirmAction("Отметить проверенным?", "Проверь все указанные пути. Подтверждение закроет запись о проблеме, после этого автоматический откат этой операции будет недоступен. Файлы останутся на своих местах.", "Подтвердить")) return;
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
  if (!items.length) root.append(node("p", "Запусков пока нет.", "empty"));
  for (const item of items) {
    const card = node("article", undefined, "card current-card");
    const content = node("div");
    const time = new Date(item.started_at);
    const date = Number.isFinite(time.getTime()) ? time.toLocaleString("ru") : item.started_at;
    const names = { "review-return": "Возврат с проверки", "restore-old-sorted": "Перенос из прежней папки" };
    content.append(node("h2", names[item.job_name] || (item.mode === "auto" || item.mode === "manual" ? "Уборка" : "Проверка")));
    const status = { completed: "Завершено", aborted: "С ошибками", running: "В процессе", recovered: "Восстановлено" };
    content.append(node("p", date + " · " + (status[item.status] || item.status), "small"));
    if (item.stats?.scanned !== undefined || item.committed) {
      const parts = [];
      if (item.stats?.scanned !== undefined) parts.push("Проверено " + number.format(item.stats.scanned));
      if (item.mode === "auto") parts.push("Перемещено " + number.format(item.stats?.moves ?? item.committed));
      if (item.stats?.to_review) parts.push("На проверку " + number.format(item.stats.to_review));
      if (item.stats?.deferred) parts.push("Отложено " + number.format(item.stats.deferred));
      content.append(node("p", parts.join(" · "), "small"));
    }
    if (item.error_msg) content.append(node("p", item.error_msg, "small path"));
    card.append(content);
    if (item.committed > 0 && item.status !== "running") {
      card.append(button("Вернуть файлы", async () => {
        if (state.action) return;
        if (!await confirmAction("Вернуть файлы?", "Kempt попробует вернуть файлы из этого запуска на исходные места. Занятые места сохранятся.", "Вернуть файлы")) return;
        state.action = "rollback";
        updateControls();
        try {
          await call("personal_rollback", item.run_id);
          notify("Возвращаем файлы…");
        } catch (error) {
          state.action = null;
          updateControls();
          showError(error);
        }
      }));
    }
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
$("windows-startup").addEventListener("change", () => toggleStartup().catch(showError));
$("refresh-history").addEventListener("click", () => refreshHistory().catch(showError));

if (typeof qt === "undefined") {
  notify("Откройте рабочий интерфейс через Kempt.bat.", true);
} else {
  new QWebChannel(qt.webChannelTransport, async (channel) => {
    state.bridge = channel.objects.bridge;
    state.bridge.runner_event.connect(onEvent);
    state.bridge.runner_finished.connect(onFinished);
    try {
      state.data = await call("personal_get");
      state.inboxes = structuredClone(state.data.settings.inboxes);
      $("min-age").value = state.data.settings.min_age_minutes;
      fillSchedule();
      renderInboxes();
      renderStatus();
    } catch (error) { showError(error); }
  });
}
