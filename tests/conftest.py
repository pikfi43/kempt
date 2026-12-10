"""Pytest fixtures for Kempt unit and integration tests."""

from __future__ import annotations

from collections.abc import Generator

import pytest

from kempt.core import i18n
from kempt.platform import set_platform
from kempt.platform.fake import FakePlatform


@pytest.fixture
def fake_platform() -> Generator[FakePlatform, None, None]:
    """Provides a fresh in-memory FakePlatform instance and sets it as active."""
    platform = FakePlatform()
    set_platform(platform)
    yield platform
    set_platform(None)


@pytest.fixture(autouse=True)
def _default_language(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """Every test starts in English and never reads the real %APPDATA%\\Kempt settings."""
    isolated = tmp_path_factory.mktemp("kempt-home")
    monkeypatch.setenv("KEMPT_CONFIG_DIR", str(isolated / "config"))
    monkeypatch.setenv("KEMPT_DATA_DIR", str(isolated / "data"))
    monkeypatch.delenv("KEMPT_LANG", raising=False)
    i18n.reset()
    yield
    i18n.reset()
