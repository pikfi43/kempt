from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from kempt.platform.doctor import CheckStatus, DoctorSuite


class JournalProbeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        (self.data / "journal.db").write_bytes(b"incomplete sqlite file")
        self.suite = DoctorSuite(Mock())

    def test_data_takes_priority_over_legacy_store(self):
        (self.root / "store").mkdir()
        (self.root / "store" / "journal.db").touch()
        result, = self.suite.check_database_integrity(self.root)
        self.assertEqual(result.status, CheckStatus.FAIL)

    def test_default_uses_configured_data_directory(self):
        with patch("kempt.core.config.loader.get_default_data_dir", return_value=self.data), patch.dict(
            "os.environ", {"APPDATA": str(self.root)}
        ):
            result, = self.suite.check_database_integrity()
        self.assertEqual(result.status, CheckStatus.FAIL)
