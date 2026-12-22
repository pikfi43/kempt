"""Tests for the GUI bridge: exposed slots and the pause marker."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from kempt.gui.bridge import KemptBridge

FRONTEND = Path(__file__).parents[2] / "src" / "kempt" / "gui" / "frontend" / "static" / "js" / "app.js"


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def bridge(qapp, tmp_path):
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    return KemptBridge(config_dir=config_dir, data_dir=data_dir)


def test_pause_marker_toggles(bridge, tmp_path):
    assert json.loads(bridge.pause_set(True)) == {"ok": True, "paused": True}
    assert (tmp_path / "PAUSE").exists()
    assert json.loads(bridge.personal_get())["paused"] is True

    assert json.loads(bridge.pause_set(False)) == {"ok": True, "paused": False}
    assert not (tmp_path / "PAUSE").exists()


CALL = r'call\("([a-z0-9_]+)"'


def test_every_frontend_call_has_a_bridge_slot(bridge):
    called = set(re.findall(CALL, FRONTEND.read_text(encoding="utf-8")))
    assert called, "app.js no longer uses call(...)"
    assert all(callable(getattr(bridge, name, None)) for name in called), called


def test_bridge_exposes_no_unused_legacy_slots(bridge):
    source = FRONTEND.read_text(encoding="utf-8")
    called = set(re.findall(CALL, source))
    slots = {
        bridge.metaObject().method(i).name().data().decode()
        for i in range(bridge.metaObject().methodOffset(), bridge.metaObject().methodCount())
    }
    signals = {"runner_event", "runner_finished", "language_changed", "reply", "settings_saved", "_completed"}
    internal = {"request", "_deliver"}
    assert slots - signals - internal == called


def test_background_methods_match_the_frontend(bridge):
    source = FRONTEND.read_text(encoding="utf-8")
    listed = set(re.findall(r'"([a-z_]+)"', re.search(r"const BACKGROUND = new Set\(\[(.*?)\]\)", source, re.S)[1]))
    assert listed == set(bridge.BACKGROUND)


def test_background_request_replies_on_the_ui_thread(bridge, qapp):
    import threading

    received = []
    bridge.reply.connect(lambda request_id, body: received.append((request_id, body, threading.get_ident())))
    bridge.request(7, "personal_history", json.dumps([""]))
    bridge.request(8, "shutdown_everything", "[]")
    for _ in range(200):
        if len(received) == 2:
            break
        QThread.msleep(10)
        qapp.processEvents()
    by_id = {request_id: (json.loads(body), thread) for request_id, body, thread in received}
    assert by_id[7][0] == {"items": [], "next_cursor": None}
    assert by_id[8][0]["ok"] is False
    assert {thread for _, thread in by_id.values()} == {threading.get_ident()}
