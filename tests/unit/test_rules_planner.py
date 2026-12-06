"""Unit tests for Phase Ф3: Rules engine, AST evaluator, templater, Policy Guard, and Planner."""

from __future__ import annotations

from pathlib import Path

import pytest

from kempt.core.models.config import ActionConfig, RuleConfig
from kempt.core.models.metadata import FileMetadata
from kempt.core.planner import EmergencyFuse, EmergencyFuseTripped, Planner, PolicyGuard
from kempt.core.rules import (
    RulesEngine,
    parse_condition_dict,
    render_path_template,
    sanitize_filename_component,
)


@pytest.mark.unit
def test_ast_evaluation_and_predicates() -> None:
    meta = FileMetadata(
        path=Path("C:/test/Screenshot_20261110.png"),
        name="Screenshot_20261110.png",
        extension=".png",
        size_bytes=2 * 1024 * 1024,  # 2MB
        mtime=1000.0,
        ctime=1000.0,
    )
    meta.add_tag("screenshot", 0.95, "Pattern match", "sys:scr")

    # Condition: ext in ['png', 'jpg'] AND tag == 'screenshot' AND size > 1MB
    cond_dict = {
        "all": [
            {"ext_in": ["png", "jpg"]},
            {"tag": "screenshot"},
            {"size_gt": "1MB"},
        ]
    }

    ast_root = parse_condition_dict(cond_dict)
    assert ast_root.evaluate(meta) is True

    # Test failure on size
    fail_cond = {"size_gt": "5MB"}
    fail_ast = parse_condition_dict(fail_cond)
    assert fail_ast.evaluate(meta) is False


@pytest.mark.unit
def test_path_sanitization_and_templating() -> None:
    # 1. Reserved Win32 names
    assert sanitize_filename_component("CON.txt").lower() == "_con.txt"
    assert sanitize_filename_component("nul.log").lower() == "_nul.log"
    assert sanitize_filename_component("aux").lower() == "_aux"

    # 2. Trailing dots and spaces
    assert sanitize_filename_component("my_folder. ") == "my_folder"

    # 3. Path templating
    meta = FileMetadata(
        path=Path("C:/downloads/invoice.pdf"),
        name="invoice.pdf",
        extension=".pdf",
        size_bytes=50000,
        mtime=1762732800.0,  # Nov 2025
        ctime=1762732800.0,
    )
    rendered = render_path_template(
        template="{ext}/{year}/{name}",
        meta=meta,
        destination_root="D:/Organized",
    )
    # Output should start with D:/Organized/pdf/
    rendered_str = str(rendered).replace("\\", "/")
    assert "D:/Organized/pdf/" in rendered_str
    assert rendered_str.endswith("/invoice.pdf")


@pytest.mark.unit
def test_policy_guard_blocks_system_paths() -> None:
    guard = PolicyGuard()

    # Blocked system destinations (Invariant I4)
    allowed, violation = guard.check_operation(
        src=Path("C:/Users/user/Downloads/file.txt"),
        dst=Path("C:/Windows/System32/file.txt"),
        action="move",
    )
    assert allowed is False
    assert "Invariant I4" in str(violation)

    # Blocked deletion without review approval (Invariant I1)
    allowed_del, violation_del = guard.check_operation(
        src=Path("C:/Users/user/Downloads/junk.tmp"),
        dst=None,
        action="delete",
        is_review_approved=False,
    )
    assert allowed_del is False
    assert "Invariant I1" in str(violation_del)


@pytest.mark.unit
def test_emergency_fuse_tripping() -> None:
    fuse = EmergencyFuse(max_moves=2, max_bytes=1000)

    fuse.record_move(file_size=100)
    fuse.record_move(file_size=200)

    # 3rd move exceeds max_moves=2
    with pytest.raises(EmergencyFuseTripped) as exc_info:
        fuse.record_move(file_size=50)

    assert "max_moves" in str(exc_info.value)


@pytest.mark.unit
def test_planner_build_plan_with_rules_and_junk(tmp_path: Path) -> None:
    rules = [
        RuleConfig(
            id="rule_images",
            priority=100,
            when={"ext_in": ["png", "jpg"]},
            then=ActionConfig(action="move", to="Images/{name}"),
        )
    ]
    engine = RulesEngine(rules)
    dest_root = tmp_path / "Organized"
    planner = Planner(rules_engine=engine, destination_root=dest_root)

    # 1. Normal image file
    meta_img = FileMetadata(
        path=tmp_path / "photo.png",
        name="photo.png",
        extension=".png",
        size_bytes=1000,
        mtime=1000.0,
        ctime=1000.0,
    )

    # 2. Junk file
    meta_junk = FileMetadata(
        path=tmp_path / "empty.tmp",
        name="empty.tmp",
        extension=".tmp",
        size_bytes=0,
        mtime=1000.0,
        ctime=1000.0,
    )
    meta_junk.add_tag("junk", 1.0, "Empty file", "sys:junk")

    # 3. Unmatched file
    meta_other = FileMetadata(
        path=tmp_path / "unknown.xyz",
        name="unknown.xyz",
        extension=".xyz",
        size_bytes=500,
        mtime=1000.0,
        ctime=1000.0,
    )

    plan = planner.build_plan([meta_img, meta_junk, meta_other])

    assert len(plan.planned_moves) == 1
    assert plan.planned_moves[0].src == meta_img.path
    assert "Images" in str(plan.planned_moves[0].dst)

    # Junk staged to ReviewQueue (Invariant I1)
    assert len(plan.review_items) == 1
    assert plan.review_items[0].src_path == str(meta_junk.path)
    assert plan.review_items[0].tier == "DELETION"

    assert plan.skipped_count == 1
