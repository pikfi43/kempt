"""Unit tests for configuration models, atomic IO, history, and linter."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from kempt.cli.app import cli
from kempt.core.config.linter import ConfigLinter
from kempt.core.config.loader import ConfigIO
from kempt.core.models.config import (
    ActionConfig,
    DestinationConfig,
    DestinationsConfig,
    KemptConfig,
    GlobalConfig,
    JobConfig,
    JobsConfig,
    RuleConfig,
    ScheduleConfig,
    SourceConfig,
    SourcesConfig,
    UISettings,
    normalize_win_path,
    parse_duration_seconds,
)
from kempt.core.tx.purge import PurgeManager, PurgeSecurityViolation
from kempt.platform.fake import FakePlatform


@pytest.mark.unit
def test_parse_duration_seconds() -> None:
    assert parse_duration_seconds(120) == 120
    assert parse_duration_seconds("45") == 45
    assert parse_duration_seconds("30s") == 30
    assert parse_duration_seconds("15m") == 900
    assert parse_duration_seconds("2h") == 7200
    assert parse_duration_seconds("3d") == 259200
    assert parse_duration_seconds("1w") == 604800

    with pytest.raises(ValueError, match="Invalid duration format"):
        parse_duration_seconds("invalid")
    with pytest.raises(ValueError, match="Duration cannot be negative"):
        parse_duration_seconds(-10)


@pytest.mark.unit
def test_normalize_win_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TEST_FM_DIR", str(tmp_path))
    p = normalize_win_path("%TEST_FM_DIR%/subfolder")
    assert p == (tmp_path / "subfolder").resolve()


@pytest.mark.unit
def test_ui_settings_accent_validation() -> None:
    # 1. Warm amber / terracotta / gold accents are strictly permitted (§11.1)
    valid_accents = ["#D97706", "#F59E0B", "#B45309", "#92400E", "#78350F"]
    for color in valid_accents:
        ui = UISettings(accent=color)
        assert ui.accent == color

    # 2. Delicate neutral tones (saturation <= 0.15) are permitted
    neutral_accents = ["#808080", "#404040", "#E5E7EB"]
    for color in neutral_accents:
        ui = UISettings(accent=color)
        assert ui.accent == color

    # 3. Comprehensive negative tests verifying rejection of forbidden blue, purple, magenta, neon hues
    forbidden_colors = [
        ("#00FF00", "high saturation/brightness neon hue"),
        ("#FFFF00", "high saturation/brightness neon hue"),
        ("#0000FF", "blue shades"),
        ("#000080", "blue shades"),
        ("#800080", "purple/violet/magenta/indigo shades"),
        ("#8A2BE2", "purple/violet/magenta/indigo shades"),
        ("#FF00FF", "purple/violet/magenta/indigo shades"),
        ("#4B0082", "purple/violet/magenta/indigo shades"),
        ("#00FFFF", "blue shades"),
    ]
    for color, match_msg in forbidden_colors:
        with pytest.raises(ValidationError, match=match_msg):
            UISettings(accent=color)

    # 4. Invalid hex formats
    for invalid in ["not-a-color", "#12345", "#GGGGGG", "#1234567"]:
        with pytest.raises(ValidationError, match="Invalid hex color format"):
            UISettings(accent=invalid)


@pytest.mark.unit
def test_extra_fields_forbidden() -> None:
    # BaseConfigModel must reject unknown fields
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(
            {"id": "src1", "path": "C:\\test", "unknown_extra_field": "error"}
        )


@pytest.mark.unit
def test_extension_normalization() -> None:
    dest = DestinationConfig(
        id="dest1",
        root="C:\\test_dest",
        allowed_ext=["pdf", ".DOCX", " png "],
        denied_ext=["exe"],
    )
    assert dest.allowed_ext == [".pdf", ".docx", ".png"]
    assert dest.denied_ext == [".exe"]


@pytest.mark.unit
def test_schedule_config_time_validation() -> None:
    s = ScheduleConfig(at="08:15")
    assert s.at == "08:15"

    with pytest.raises(ValidationError, match=r"Invalid time format|Time out of range"):
        ScheduleConfig(at="25:99")


@pytest.mark.unit
def test_config_io_atomic_save_and_load(tmp_config_dir: Path) -> None:
    io = ConfigIO(config_dir=tmp_config_dir)

    cfg = KemptConfig(
        global_cfg=GlobalConfig(),
        sources_cfg=SourcesConfig(
            sources=[SourceConfig(id="s1", path=str(tmp_config_dir / "src"))]
        ),
        destinations_cfg=DestinationsConfig(
            destinations=[DestinationConfig(id="d1", root=str(tmp_config_dir / "dst"))]
        ),
        rules=[
            RuleConfig(
                id="r1",
                when={"all": [{"op": "eq", "field": "ext", "value": ".txt"}]},
                then=ActionConfig(action="move", to="TextDocs"),
            )
        ],
    )

    io.save_all(cfg, create_snapshot=False)

    # Verify TOML files exist on disk
    assert (tmp_config_dir / "global.toml").exists()
    assert (tmp_config_dir / "sources.toml").exists()
    assert (tmp_config_dir / "destinations.toml").exists()
    assert (tmp_config_dir / "rules" / "r1.toml").exists()

    # Reload from disk
    loaded = io.load_all()
    assert len(loaded.sources_cfg.sources) == 1
    assert loaded.sources_cfg.sources[0].id == "s1"
    assert len(loaded.destinations_cfg.destinations) == 1
    assert loaded.destinations_cfg.destinations[0].id == "d1"
    assert len(loaded.rules) == 1
    assert loaded.rules[0].id == "r1"


@pytest.mark.unit
def test_config_history_manager_rolling_snapshots(tmp_config_dir: Path) -> None:
    io = ConfigIO(config_dir=tmp_config_dir)
    history = io.history_manager

    # Write initial config
    cfg = KemptConfig(
        sources_cfg=SourcesConfig(sources=[SourceConfig(id="s0", path=str(tmp_config_dir / "src"))])
    )
    io.save_all(cfg, create_snapshot=False)

    # Create 25 snapshots (exceeding MAX_HISTORY = 20)
    for i in range(1, 26):
        cfg.sources_cfg.sources[0].id = f"s{i}"
        io.save_all(cfg, create_snapshot=True, snapshot_reason=f"Step {i}")

    snapshots = history.list_history()
    assert len(snapshots) == 20
    # The oldest 5 should have been pruned
    assert snapshots[-1].reason == "Step 25"
    assert snapshots[0].version == 6

    # Test rollback to version 20 (which captured state prior to Step 20, i.e. s19)
    history.rollback(version=20)
    reloaded = io.load_all()
    assert reloaded.sources_cfg.sources[0].id == "s19"


@pytest.mark.unit
def test_config_linter_safety_and_loops(tmp_config_dir: Path) -> None:
    src_dir = tmp_config_dir / "SourceRoot"
    src_dir.mkdir(parents=True, exist_ok=True)

    # 1. Test Loop Detection: Destination is child of recursive source
    bad_cfg = KemptConfig(
        sources_cfg=SourcesConfig(
            sources=[SourceConfig(id="src_rec", path=str(src_dir), recursive=True)]
        ),
        destinations_cfg=DestinationsConfig(
            destinations=[DestinationConfig(id="dst_child", root=str(src_dir / "NestedOutput"))]
        ),
    )
    linter = ConfigLinter(bad_cfg)
    result = linter.lint_all(check_filesystem=False)
    assert not result.is_valid
    assert any(i.code == "LOOP_DEST_INSIDE_RECURSIVE_SOURCE" for i in result.errors)

    # 2. Test Protected Path: Source points inside C:\Windows
    sys_cfg = KemptConfig(
        sources_cfg=SourcesConfig(sources=[SourceConfig(id="sys_src", path=r"C:\Windows\System32")])
    )
    linter_sys = ConfigLinter(sys_cfg)
    res_sys = linter_sys.lint_all(check_filesystem=False)
    assert not res_sys.is_valid
    assert any(i.code == "SAFETY_PROTECTED_SYSTEM_PATH" for i in res_sys.errors)

    # 3. Test Undefined Source in Job
    job_cfg = KemptConfig(
        jobs_cfg=JobsConfig(jobs=[JobConfig(id="job1", sources=["non_existent_source"])])
    )
    linter_job = ConfigLinter(job_cfg)
    res_job = linter_job.lint_all(check_filesystem=False)
    assert not res_job.is_valid
    assert any(i.code == "JOB_UNDEFINED_SOURCE_REF" for i in res_job.errors)

    # 4. Test Extension Conflict
    ext_cfg = KemptConfig(
        destinations_cfg=DestinationsConfig(
            destinations=[
                DestinationConfig(
                    id="dst_ext",
                    root=str(tmp_config_dir / "dst"),
                    allowed_ext=[".pdf", ".docx"],
                    denied_ext=[".pdf"],
                )
            ]
        )
    )
    linter_ext = ConfigLinter(ext_cfg)
    res_ext = linter_ext.lint_all(check_filesystem=False)
    assert not res_ext.is_valid
    assert any(i.code == "DEST_EXTENSION_CONFLICT" for i in res_ext.errors)

    # 5. Multi-drive system protected paths ($Recycle.Bin, System Volume Information)
    for multi_drive_path in [r"D:\$Recycle.Bin", r"E:\System Volume Information"]:
        md_cfg = KemptConfig(
            sources_cfg=SourcesConfig(sources=[SourceConfig(id="md_src", path=multi_drive_path)])
        )
        linter_md = ConfigLinter(md_cfg)
        res_md = linter_md.lint_all(check_filesystem=False)
        assert not res_md.is_valid
        assert any(i.code == "SAFETY_PROTECTED_SYSTEM_PATH" for i in res_md.errors)

    # 6. Relative paths warning (WARNING_RELATIVE_PATH)
    rel_cfg = KemptConfig(
        sources_cfg=SourcesConfig(sources=[SourceConfig(id="rel_src", path="relative_source_dir")]),
        destinations_cfg=DestinationsConfig(
            destinations=[DestinationConfig(id="rel_dst", root="./relative_dest_dir")]
        ),
    )
    linter_rel = ConfigLinter(rel_cfg)
    res_rel = linter_rel.lint_all(check_filesystem=False)
    assert any(i.code == "WARNING_RELATIVE_PATH" for i in res_rel.warnings)


@pytest.mark.unit
def test_purge_manager_safety_isolation(fake_platform: FakePlatform, tmp_path: Path) -> None:
    p = PurgeManager(platform_inst=fake_platform)
    fake_file = Path("C:\\quarantine\\file.tmp")
    fake_platform.add_file(fake_file, content=b"data")

    # Invariant I1: unconfirmed deletion must fail (False, None, non-True)
    with pytest.raises(PurgeSecurityViolation):
        p.purge_file(fake_file, confirmed=False)
    with pytest.raises(PurgeSecurityViolation):
        p.purge_file(fake_file, confirmed="true")  # type: ignore

    # Confirmed deletion succeeds
    p.purge_file(fake_file, confirmed=True)
    assert fake_platform._normalize_key(fake_file) not in fake_platform.nodes


@pytest.mark.unit
def test_purge_quarantine_confinement_and_execution(tmp_path: Path) -> None:
    p = PurgeManager()

    # 1. Unconfirmed quarantine purge fails
    with pytest.raises(PurgeSecurityViolation):
        p.purge_quarantine(tmp_path / "quarantine", confirmed=False)
    with pytest.raises(PurgeSecurityViolation):
        p.purge_quarantine(tmp_path / "quarantine", confirmed=1)  # type: ignore

    # 2. Confinement violations: root or protected system folders
    with pytest.raises(PurgeSecurityViolation, match="cannot be empty"):
        p.purge_quarantine("", confirmed=True)

    with pytest.raises(PurgeSecurityViolation, match="cannot be a filesystem root"):
        p.purge_quarantine("C:\\", confirmed=True)

    with pytest.raises(PurgeSecurityViolation, match="cannot be a filesystem root"):
        p.purge_quarantine("/", confirmed=True)

    with pytest.raises(PurgeSecurityViolation, match="protected volume artifact"):
        p.purge_quarantine("D:\\$Recycle.Bin", confirmed=True)

    with pytest.raises(PurgeSecurityViolation, match="protected system folder"):
        p.purge_quarantine(r"C:\Windows\System32", confirmed=True)

    # 3. Non-existent quarantine directory returns 0
    non_existent = tmp_path / "does_not_exist_quarantine"
    assert p.purge_quarantine(non_existent, confirmed=True) == 0

    # 4. Target path is a file, not a directory
    file_target = tmp_path / "not_a_dir.txt"
    file_target.write_text("dummy")
    assert p.purge_quarantine(file_target, confirmed=True) == 0

    # 5. Quarantine retention execution: purge files older than threshold
    q_dir = tmp_path / "valid_quarantine"
    q_dir.mkdir(parents=True, exist_ok=True)

    old_file = q_dir / "expired.dat"
    old_file.write_text("expired content")
    # Set modification time to 10 days ago
    ten_days_ago = time.time() - (10 * 86400)
    os.utime(old_file, (ten_days_ago, ten_days_ago))

    recent_file = q_dir / "recent.dat"
    recent_file.write_text("fresh content")
    now_ts = time.time()
    os.utime(recent_file, (now_ts, now_ts))

    purged = p.purge_quarantine(q_dir, older_than_days=3, confirmed=True)
    assert purged == 1
    assert not old_file.exists()
    assert recent_file.exists()

    # 6. Test exception resilience when deletion fails
    class FaultyPlatform:
        def delete_file(self, path: Path) -> None:
            raise PermissionError("Access denied simulated")

    faulty_p = PurgeManager(platform_inst=FaultyPlatform())  # type: ignore
    unremovable = q_dir / "unremovable.dat"
    unremovable.write_text("locked")
    os.utime(unremovable, (ten_days_ago, ten_days_ago))

    purged_faulty = faulty_p.purge_quarantine(q_dir, older_than_days=3, confirmed=True)
    assert purged_faulty == 0
    assert unremovable.exists()


@pytest.mark.unit
def test_cli_config_commands(tmp_config_dir: Path, sample_valid_config: KemptConfig) -> None:
    runner = CliRunner()

    # Test config check
    res_check = runner.invoke(cli, ["config", "check", "--config-dir", str(tmp_config_dir)])
    assert res_check.exit_code == 0
    assert "Configuration Valid" in res_check.output

    # Test config check --json
    res_json = runner.invoke(
        cli, ["config", "check", "--config-dir", str(tmp_config_dir), "--json"]
    )
    assert res_json.exit_code == 0
    assert '"is_valid": true' in res_json.output

    # Test config show
    res_show = runner.invoke(cli, ["config", "show", "--config-dir", str(tmp_config_dir)])
    assert res_show.exit_code == 0
    assert "Kempt Configuration" in res_show.output

    # Test config history
    res_hist = runner.invoke(cli, ["config", "history", "--config-dir", str(tmp_config_dir)])
    assert res_hist.exit_code == 0


@pytest.mark.unit
def test_cli_config_check_non_existent_directory(tmp_path: Path) -> None:
    runner = CliRunner()
    non_existent = tmp_path / "does_not_exist_cfg_12345"
    assert not non_existent.exists()

    # 1. Plain check must fail with exit code 20 and NOT create directory
    res = runner.invoke(cli, ["config", "check", "--config-dir", str(non_existent)])
    assert res.exit_code == 20
    assert not non_existent.exists()
    assert "Configuration directory does not exist" in res.output

    # 2. JSON check must output JSON with code 20 and NOT create directory
    res_json = runner.invoke(cli, ["config", "check", "--config-dir", str(non_existent), "--json"])
    assert res_json.exit_code == 20
    assert not non_existent.exists()
    assert '"CONFIG_DIR_NOT_FOUND"' in res_json.output

    # 3. With --fix flag, directory is initialized
    res_fix = runner.invoke(cli, ["config", "check", "--config-dir", str(non_existent), "--fix"])
    assert res_fix.exit_code == 0
    assert non_existent.exists()


@pytest.mark.unit
def test_config_io_load_all_does_not_create_directories(tmp_path: Path) -> None:
    non_existent = tmp_path / "non_existent_io_dir"
    assert not non_existent.exists()

    io = ConfigIO(config_dir=non_existent)
    # load_all must NOT create directories on disk
    config = io.load_all()
    assert config is not None
    assert not non_existent.exists()

