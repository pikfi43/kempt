"""Locale catalogs: key parity, placeholders, fallback and language selection."""

from __future__ import annotations

import json
import re
import string

import pytest
from click.testing import CliRunner

from kempt.core import i18n
from kempt.core.i18n import LOCALES_DIR, t


def _load(lang: str) -> dict[str, str]:
    return json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.unit
def test_en_and_ru_have_identical_keys() -> None:
    en, ru = _load("en"), _load("ru")
    assert sorted(en) == sorted(ru), {
        "missing_in_ru": sorted(set(en) - set(ru)),
        "missing_in_en": sorted(set(ru) - set(en)),
    }


@pytest.mark.unit
def test_placeholders_match_between_languages() -> None:
    en, ru = _load("en"), _load("ru")
    mismatched = {key: (en[key], ru[key]) for key in en if _fields(en[key]) != _fields(ru.get(key, ""))}
    assert not mismatched


@pytest.mark.unit
def test_english_catalog_has_no_cyrillic() -> None:
    cyrillic = re.compile("[А-Яа-яЁё]")
    assert not {key: text for key, text in _load("en").items() if cyrillic.search(text)}


@pytest.mark.unit
def test_default_is_english_and_unknown_key_falls_back() -> None:
    assert i18n.get_language() == "en"
    assert t("no.such.key") == "no.such.key"


@pytest.mark.unit
def test_explicit_language_beats_configured_language() -> None:
    i18n.set_language("ru")
    i18n.use_configured_language("en")
    assert i18n.get_language() == "ru"
    i18n.reset()
    i18n.use_configured_language("ru")
    assert i18n.get_language() == "ru"


@pytest.mark.unit
def test_cli_lang_flag_sets_language_before_subcommand() -> None:
    from kempt.cli.app import cli

    result = CliRunner().invoke(cli, ["--lang", "ru", "run", "--help"])
    assert result.exit_code == 0
    assert i18n.get_language() == "ru"


@pytest.mark.unit
def test_missing_catalog_falls_back_to_key(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(i18n, "LOCALES_DIR", tmp_path)
    i18n._load.cache_clear()
    try:
        assert t("run.anything") == "run.anything"
    finally:
        i18n._load.cache_clear()


@pytest.mark.unit
def test_cli_uses_language_from_default_config(tmp_path, monkeypatch) -> None:
    from kempt.cli.app import cli
    from kempt.core.personal import PersonalSettings, save_personal

    config = tmp_path / "config"
    save_personal(config, PersonalSettings(language="ru"))
    monkeypatch.setenv("KEMPT_CONFIG_DIR", str(config))
    result = CliRunner().invoke(cli, ["rollback", "--run", "x", "--data-dir", str(tmp_path / "empty")])
    assert result.exit_code == 1
    assert re.search("[А-Яа-яЁё]", result.output), result.output
