from unittest.mock import MagicMock, Mock

from kempt.core.scan.scanner import FileScanner
from kempt.platform.fake import FakePlatform


def test_flagged_root_is_rejected_before_directory_enumeration(tmp_path, monkeypatch):
    platform = FakePlatform()
    platform.add_file(tmp_path, is_reparse=True)
    scanner = FileScanner(platform)
    monkeypatch.setattr(scanner, "is_system_path", lambda _: False)
    scandir = MagicMock()
    with monkeypatch.context() as local:
        local.setattr("kempt.core.scan.scanner.os.scandir", scandir)
        list(scanner.scan_path(tmp_path, recursive=False))
    scandir.assert_not_called()


def test_cloud_flag_prevents_identity_open(tmp_path, monkeypatch):
    path = tmp_path / "example.txt"
    path.write_text("ordinary data", encoding="utf-8")
    platform = FakePlatform()
    platform.add_file(path.resolve(), is_cloud=True)
    probe = Mock(wraps=platform.get_file_id)
    monkeypatch.setattr(platform, "get_file_id", probe)
    scanner = FileScanner(platform, min_age_seconds=0)
    monkeypatch.setattr(scanner, "is_system_path", lambda _: False)
    files = list(scanner.scan_path(tmp_path, recursive=False))
    assert len(files) == 1 and files[0].is_cloud_placeholder
    probe.assert_not_called()
