"""Unit and integration tests for all Kempt GUI bridge slots and underlying services."""

from __future__ import annotations

import json
import os

import pytest

# Ensure headless Qt
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from kempt.core.db.connection import open_journal
from kempt.core.db.repository import JournalRepository
from kempt.core.models.records import QuarantineRecord
from kempt.gui.bridge import KemptBridge


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app


@pytest.fixture
def bridge_env(tmp_path):
    config_dir = tmp_path / ".kempt"
    data_dir = config_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "rules").mkdir(parents=True, exist_ok=True)

    # Add quarantine record
    quar_file = tmp_path / "quar_dir" / "test_quar.bin"
    quar_file.parent.mkdir(parents=True, exist_ok=True)
    quar_file.write_bytes(b"HELLO_QUARANTINE_DATA_12345")

    source_file = tmp_path / "original_source" / "test_quar.bin"
    source_file.parent.mkdir(parents=True, exist_ok=True)
    # Source file does not exist initially as it is in quarantine

    dest_file = tmp_path / "dest_copy" / "test_quar.bin"
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    dest_file.write_bytes(b"HELLO_QUARANTINE_DATA_12345")

    rec = QuarantineRecord(
        quarantine_id="q-1",
        op_id=None,
        source_path=str(source_file),
        quarantine_path=str(quar_file),
        target_copy_path=str(dest_file),
        source_root=str(tmp_path / "original_source"),
        file_size=len(b"HELLO_QUARANTINE_DATA_12345"),
        hash_blake3="dummy_hash_12345",
        expires_at="2026-11-20T00:00:00Z",
        status="active",
    )

    with open_journal(data_dir / "journal.db") as conn:
        journal_repo = JournalRepository(conn)
        journal_repo.add_quarantine_item(rec)

    bridge = KemptBridge(config_dir=config_dir, data_dir=data_dir)
    return bridge, config_dir, data_dir


def test_bridge_overview(bridge_env):
    bridge, _, _ = bridge_env
    res_str = bridge.overview()
    data = json.loads(res_str)

    assert "mode" in data
    assert "shadow_day" in data
    assert "shadow_max_days" in data
    assert "review_count" in data
    assert "phase_stats" in data
    assert "days_columns" in data
    assert len(data["days_columns"]) == 7


def test_bridge_review_workflow(bridge_env):
    bridge, _, _ = bridge_env
    # 1. Review list
    res = json.loads(bridge.review_list("all", "", "confidence"))
    assert isinstance(res, list)

    # 2. Bulk accept
    bulk_res = json.loads(bridge.review_bulk_accept(90))
    assert bulk_res["ok"] is False

    # 3. Accept / Skip
    accept_res = json.loads(bridge.review_accept(json.dumps(["item-1"])))
    assert accept_res["ok"] is False

    skip_res = json.loads(bridge.review_skip(json.dumps(["item-1"])))
    assert skip_res["ok"] is False


def test_bridge_rules_workflow(bridge_env):
    bridge, _, _ = bridge_env
    rules = json.loads(bridge.rules_list())
    assert isinstance(rules, list)
    assert len(rules) > 0

    first_rule = rules[0]
    rule_id = first_rule["id"]

    # Preview path
    prev = bridge.rule_preview_path(first_rule.get("template", "{project}"), "sample.bin")
    assert isinstance(prev, str)

    # Test rule
    test_res = json.loads(bridge.rule_test(rule_id))
    assert test_res["ok"] is True

    # Change mode
    set_mode_res = json.loads(bridge.rule_set_mode(rule_id, "review"))
    assert set_mode_res["ok"] is True


def test_bridge_projects_workflow(bridge_env):
    bridge, _, _ = bridge_env
    projs = json.loads(bridge.projects_list())
    assert isinstance(projs, list)
    assert len(projs) > 0
    assert "name" in projs[0]
    assert "path" in projs[0]
    assert "used_percent" in projs[0]


def test_bridge_detectors_workflow(bridge_env):
    bridge, _, _ = bridge_env
    detectors = json.loads(bridge.detectors_list())
    assert isinstance(detectors, list)
    assert len(detectors) >= 7

    # Toggle detector
    det_id = detectors[0]["id"]
    tgl_res = json.loads(bridge.detector_set_enabled(det_id, False))
    assert tgl_res["ok"] is True


def test_bridge_schedule_workflow(bridge_env):
    bridge, _, _ = bridge_env
    sched = json.loads(bridge.schedule_get())
    assert "start_time" in sched

    scns = json.loads(bridge.scenarios_list())
    assert isinstance(scns, list)

    srcs = json.loads(bridge.sources_list())
    assert isinstance(srcs, list)

    # Verify schedule job
    v_res = json.loads(bridge.schedule_verify("daily-evening"))
    assert v_res["ok"] is True


def test_bridge_quarantine_workflow(bridge_env):
    bridge, _, _ = bridge_env
    stats = json.loads(bridge.quarantine_stats())
    assert "used_gb" in stats
    assert "limit_gb" in stats

    q_list = json.loads(bridge.quarantine_list())
    assert isinstance(q_list, list)
    assert len(q_list) >= 1
    assert q_list[0]["id"] == "q-1"

    # Restore item
    restore_res = json.loads(bridge.quarantine_restore("q-1"))
    assert restore_res["ok"] is True

    # Purge expired
    purge_res = json.loads(bridge.quarantine_purge_expired())
    assert purge_res["ok"] is True


def test_bridge_history_workflow(bridge_env):
    bridge, _, _ = bridge_env
    runs = json.loads(bridge.history_runs(10))
    assert isinstance(runs, list)


def test_bridge_quality_workflow(bridge_env):
    bridge, _, _ = bridge_env
    q = json.loads(bridge.quality_overview())
    assert "gates" in q
    assert "rules_quality" in q


def test_bridge_settings_and_pause(bridge_env):
    bridge, config_dir, _ = bridge_env
    # 1. Invariants list
    invs = json.loads(bridge.invariants_list())
    assert len(invs) == 14

    # 2. Settings get & save
    settings = json.loads(bridge.settings_get())
    assert "min_file_age" in settings
    save_res = json.loads(bridge.settings_save(json.dumps({"min_file_age": "25 мин"})))
    assert save_res["ok"] is True

    # 3. Emergency Pause toggle
    assert bridge.pause_get() is False
    bridge.pause_set(True)
    assert bridge.pause_get() is True
    assert (config_dir / "PAUSE").exists()

    bridge.pause_set(False)
    assert bridge.pause_get() is False
    assert not (config_dir / "PAUSE").exists()
