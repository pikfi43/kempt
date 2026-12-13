"""Regression tests for L2 classifier audit findings."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from kempt.cli.app import cli
from kempt.core.ml.l2_knn import (
    L2KNNClassifier,
    extract_features,
    scoped_profile_id,
    wilson_lower_bound,
)
from kempt.core.personal import Inbox, PersonalSettings, personal_file_key, save_personal

# --- 1. Wilson input validation -------------------------------------------------

@pytest.mark.unit
@pytest.mark.parametrize("positive,total", [(1, 0), (-1, 5), (6, 5), (0, -1)])
def test_wilson_rejects_invalid_counts(positive: int, total: int) -> None:
    with pytest.raises(ValueError):
        wilson_lower_bound(positive, total)


@pytest.mark.unit
def test_wilson_accepts_boundaries() -> None:
    assert wilson_lower_bound(0, 0) == 0.0
    assert 0.0 <= wilson_lower_bound(0, 5) < wilson_lower_bound(5, 5) <= 1.0


@pytest.mark.unit
def test_load_sanitizes_inconsistent_saved_counts(tmp_path: Path) -> None:
    import json

    path = tmp_path / "l2.json"
    path.write_text(json.dumps({"projects": {"p": {
        "project_id": "p", "target_dir": "x", "total_decisions": 3, "successful_decisions": 9,
    }}}), encoding="utf-8")
    prof = L2KNNClassifier.load(path).projects["p"]
    assert prof.successful_decisions <= prof.total_decisions
    wilson_lower_bound(prof.successful_decisions, prof.total_decisions)


# --- 2. Feature extraction -------------------------------------------------------

@pytest.mark.unit
def test_dotted_parent_folder_does_not_create_fake_extension() -> None:
    feats = extract_features("C:/Work/v1.2/README")
    assert not any(k.startswith("ext:") for k in feats)
    feats = extract_features("C:/Work/proj.v2/report.pdf")
    assert "ext:pdf" in feats
    assert "ext:v2/report.pdf" not in feats
    assert [k for k in feats if k.startswith("ext:")] == ["ext:pdf"]


@pytest.mark.unit
def test_compound_extension_from_name() -> None:
    feats = extract_features("C:/dl/archive.tar.gz")
    assert "ext:gz" in feats
    assert "ext:tar.gz" in feats


@pytest.mark.unit
def test_parent_tokens_are_separated_and_weaker() -> None:
    feats = extract_features("C:/Projects/orion/budget.xlsx")
    assert "token:budget" in feats
    assert "dir:orion" in feats
    assert "token:orion" not in feats
    assert feats["dir:orion"] < feats["token:budget"]


@pytest.mark.unit
def test_same_folder_different_names_not_dominated_by_folder() -> None:
    a = extract_features("D:/Inbox/Orion/alpha_report.xyz")
    b = extract_features("D:/Inbox/Orion/zzz_invoice.xyz")
    c = extract_features("D:/Inbox/Other/alpha_report.xyz")
    from kempt.core.ml.l2_knn import cosine_similarity

    assert cosine_similarity(a, c) > cosine_similarity(a, b)


@pytest.mark.unit
def test_docstring_does_not_claim_char_ngrams() -> None:
    assert "4gram" not in (extract_features.__doc__ or "")


@pytest.mark.unit
def test_old_saved_exemplars_still_load_and_predict(tmp_path: Path) -> None:
    import json

    path = tmp_path / "l2.json"
    old_vec = {"token:orion": 0.8, "token:spec": 0.5, "ext:xyz": 0.33}
    path.write_text(json.dumps({"projects": {"p": {
        "project_id": "p", "target_dir": "x", "centroid": old_vec, "exemplars": [old_vec],
    }}}), encoding="utf-8")
    clf = L2KNNClassifier.load(path)
    pred = clf.predict("orion_spec.xyz")
    assert pred.project_id == "p"


# --- 3. Review "confirm" must not credit the suggested project -------------------

def _setup(tmp_path: Path):
    cfg, data = tmp_path / "config", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    inbox = tmp_path / "Downloads"
    target = inbox / "Documents" / "ORION"
    review = inbox / "_Review"
    target.mkdir(parents=True)
    review.mkdir()
    save_personal(cfg, PersonalSettings(min_age_minutes=0, inboxes=[
        Inbox(name="Downloads", path=str(inbox), routes={"documents": "Documents", "review": "_Review"})
    ]))
    pid = scoped_profile_id(inbox, "Documents/ORION")
    l2 = L2KNNClassifier()
    l2.register_project(pid, str(target), source_root=str(inbox), label="Documents/ORION")
    l2.add_training_sample(pid, str(inbox / "orion_spec.xyz"), "orion spec", 100)
    f = review / "orion_guess.xyz"
    f.write_bytes(b"orion guess")
    key = personal_file_key(f, f.lstat())
    l2.track_prediction(key, pid)
    l2.save(data / "l2_profiles.json")
    return cfg, data, inbox, f, key, pid


def _act(action, cfg, data, inbox, f, key, *extra):
    return CliRunner().invoke(cli, [
        "review", "personal-action", action, "--source-root", str(inbox), "--file", str(f),
        "--key", key, "--config-dir", str(cfg), "--data-dir", str(data), *extra,
    ])


@pytest.mark.unit
def test_confirm_in_review_folder_gives_no_credit(tmp_path: Path) -> None:
    cfg, data, inbox, f, key, pid = _setup(tmp_path)
    res = _act("confirm", cfg, data, inbox, f, key)
    assert res.exit_code == 0, res.output
    prof = L2KNNClassifier.load(data / "l2_profiles.json").projects[pid]
    assert prof.total_decisions == 0
    assert prof.successful_decisions == 0
    assert f.is_file()


@pytest.mark.unit
def test_move_into_suggested_project_counts_success(tmp_path: Path) -> None:
    cfg, data, inbox, f, key, pid = _setup(tmp_path)
    res = _act("move", cfg, data, inbox, f, key, "--target-folder", "Documents/ORION")
    assert res.exit_code == 0, res.output
    prof = L2KNNClassifier.load(data / "l2_profiles.json").projects[pid]
    assert (prof.total_decisions, prof.successful_decisions) == (1, 1)


@pytest.mark.unit
def test_move_elsewhere_counts_rejection(tmp_path: Path) -> None:
    cfg, data, inbox, f, key, pid = _setup(tmp_path)
    res = _act("move", cfg, data, inbox, f, key, "--target-folder", "Documents/Other")
    assert res.exit_code == 0, res.output
    prof = L2KNNClassifier.load(data / "l2_profiles.json").projects[pid]
    assert (prof.total_decisions, prof.successful_decisions) == (1, 0)


@pytest.mark.unit
def test_return_counts_rejection(tmp_path: Path) -> None:
    cfg, data, inbox, f, key, pid = _setup(tmp_path)
    res = _act("return", cfg, data, inbox, f, key)
    # Return needs a journaled original; when it is unavailable nothing may be credited.
    prof = L2KNNClassifier.load(data / "l2_profiles.json").projects[pid]
    assert prof.successful_decisions == 0
    if res.exit_code == 0:
        assert prof.total_decisions == 1
