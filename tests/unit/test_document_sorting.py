"""Unit tests for document sorting: Office body XML, cp1251, Zone.Identifier, and persistent L2."""

from __future__ import annotations

import os
import time
import zipfile
from pathlib import Path

import pytest

from kempt.core.document_meta import extract_office_metadata
from kempt.core.document_sort import decode_text_bytes, topic_from_document
from kempt.core.ml.l2_knn import L2KNNClassifier
from kempt.core.personal import Inbox, PersonalSettings, ProjectRoute, build_personal_plan
from kempt.core.planner.policy import PolicyGuard
from kempt.platform.base import ZoneIdentifier
from kempt.platform.fake import FakePlatform


def _make_docx(path: Path, body_text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{body_text}</w:t></w:r></w:p></w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))


@pytest.mark.unit
def test_office_docx_body_extraction_without_core_title(tmp_path: Path) -> None:
    doc = tmp_path / "scan_001.docx"
    _make_docx(doc, "Договор оказания услуг № 42 от 10.11.2026 между ООО Альфа и заказчиком.")
    meta = extract_office_metadata(doc)
    assert meta is not None
    assert meta.title is None
    assert meta.text_preview and "Договор оказания услуг" in meta.text_preview
    assert topic_from_document(doc, doc.stat().st_size) == "contracts"


@pytest.mark.unit
def test_cp1251_text_decoding_and_topic(tmp_path: Path) -> None:
    raw = "Счёт на оплату № 105\nИтого к оплате 15000 руб.\nКвитанция подтверждена.".encode("cp1251")
    decoded = decode_text_bytes(raw)
    assert "Счёт на оплату" in decoded

    f = tmp_path / "file_99.txt"
    f.write_bytes(raw)
    assert topic_from_document(f, len(raw)) == "finance"


@pytest.mark.unit
def test_project_domain_and_content_matching_and_new_categories(tmp_path: Path) -> None:
    inbox_dir = tmp_path / "Downloads"
    inbox_dir.mkdir()
    old = time.time() - 7200

    # 1. Document matched by content keyword (not filename!)
    doc = inbox_dir / "notes_123.docx"
    _make_docx(doc, "Архитектурный план для проекта Orion Core и миграции базы данных.")
    os.utime(doc, (old, old))

    # 2. Code & Design categories
    script = inbox_dir / "helper.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    os.utime(script, (old, old))

    mockup = inbox_dir / "landing.fig"
    mockup.write_bytes(b"figma")
    os.utime(mockup, (old, old))

    # 3. Domain-matched document via Zone.Identifier
    jira_doc = inbox_dir / "attachment.txt"
    jira_doc.write_text("Без ключевых слов в тексте", encoding="utf-8")
    os.utime(jira_doc, (old, old))

    platform = FakePlatform()
    platform.add_file(jira_doc, jira_doc.read_bytes())
    platform.write_zone_identifier(
        jira_doc,
        ZoneIdentifier(zone_id=3, host_url="https://jira.orion.local/browse/OR-1", referrer_url=""),
    )

    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[
            Inbox(
                name="Downloads",
                path=str(inbox_dir),
                routes={
                    "documents": "Documents",
                    "code": "Code",
                    "design": "Design",
                    "review": "_Review",
                },
                document_folders={"projects": "Проекты"},
                projects=[
                    ProjectRoute(name="ORION", keywords=["orion"], domains=["orion.local"])
                ],
            )
        ],
    )
    plan, scanned, _ = build_personal_plan(
        settings, platform, PolicyGuard(platform), "run_smart", tmp_path / "PAUSE"
    )
    assert scanned == 4
    by_name = {m.src.name: m for m in plan.planned_moves}
    assert by_name["notes_123.docx"].dst.parent == inbox_dir / "Documents" / "Проекты" / "ORION"
    assert by_name["attachment.txt"].dst.parent == inbox_dir / "Documents" / "Проекты" / "ORION"
    assert by_name["helper.py"].dst.parent == inbox_dir / "Code"
    assert by_name["landing.fig"].dst.parent == inbox_dir / "Design"


@pytest.mark.unit
def test_l2_persistence_and_personal_plan_integration(tmp_path: Path) -> None:
    inbox_dir = tmp_path / "Downloads"
    inbox_dir.mkdir()
    target_dir = inbox_dir / "Documents" / "Проекты" / "Atlas"
    old = time.time() - 7200

    clf = L2KNNClassifier()
    clf.register_project(
        "Documents/Проекты/Atlas",
        str(target_dir),
        source_root=str(inbox_dir),
        label="Documents/Проекты/Atlas",
    )
    for i in range(5):
        clf.add_training_sample(
            "Documents/Проекты/Atlas",
            str(inbox_dir / f"atlas_spec_{i}.txt"),
            content_sample="atlas telemetry satellite orbit protocol",
            size_bytes=500,
            source_domain="atlas.io",
        )
    # Warm Wilson lower bound >= 0.98 (200 positive / 200 total -> p_lb ~ 0.981)
    for _ in range(200):
        clf.record_feedback("Documents/Проекты/Atlas", accepted=True)

    model_path = tmp_path / "l2_profiles.json"
    clf.save(model_path)
    loaded = L2KNNClassifier.load(model_path)
    assert "Documents/Проекты/Atlas" in loaded.projects

    candidate = inbox_dir / "unknown_file.txt"
    candidate.write_text("atlas telemetry satellite orbit protocol notes", encoding="utf-8")
    os.utime(candidate, (old, old))

    platform = FakePlatform()
    platform.add_file(candidate, candidate.read_bytes())
    platform.write_zone_identifier(
        candidate,
        ZoneIdentifier(zone_id=3, host_url="https://atlas.io/docs/spec", referrer_url=""),
    )

    settings = PersonalSettings(
        min_age_minutes=0,
        inboxes=[
            Inbox(
                name="Downloads",
                path=str(inbox_dir),
                routes={"documents": "Documents", "review": "_Review"},
                document_folders={"projects": "Проекты"},
            )
        ],
    )
    plan, _, _ = build_personal_plan(
        settings, platform, PolicyGuard(platform), "run_l2", tmp_path / "PAUSE", l2_classifier=loaded
    )
    assert len(plan.planned_moves) == 1
    # The profile is named as a hint; the file still follows the ordinary rules.
    assert plan.planned_moves[0].dst.parent == inbox_dir / "Documents"
    assert "Atlas" in plan.planned_moves[0].explanation


def test_office_xml_with_entity_expansion_is_ignored(tmp_path: Path) -> None:
    """A .docx from Downloads must not be able to expand entities while Kempt reads it."""
    import zipfile

    bomb = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>"
    )
    path = tmp_path / "bomb.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", bomb)
        zf.writestr("docProps/core.xml", bomb.replace("w:document", "cp:coreProperties"))
    meta = extract_office_metadata(path)
    assert meta is None or not meta.text_preview


@pytest.mark.parametrize(
    "name",
    ["Bill Gates interview.txt", "payment-gateway-api.txt", "mission statement.txt", "Assignment operators in C.txt", "how to cook.txt"],
)
def test_generic_english_words_do_not_pick_a_topic(name: str) -> None:
    from kempt.core.document_sort import matching_topics

    assert not matching_topics(name)


@pytest.mark.parametrize(
    ("name", "topic"),
    [("invoice-2026-04.pdf", "finance"), ("bank statement march.pdf", "finance"), ("payment receipt.pdf", "finance")],
)
def test_specific_finance_words_still_match(name: str, topic: str) -> None:
    from kempt.core.document_sort import matching_topics

    assert matching_topics(name) == {topic}
