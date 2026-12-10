"""Pytest fixtures for Kempt unit and integration tests."""

from __future__ import annotations

from collections.abc import Generator

import pytest

from kempt.platform import set_platform
from kempt.platform.fake import FakePlatform


@pytest.fixture
def fake_platform() -> Generator[FakePlatform, None, None]:
    """Provides a fresh in-memory FakePlatform instance and sets it as active."""
    platform = FakePlatform()
    set_platform(platform)
    yield platform
    set_platform(None)
