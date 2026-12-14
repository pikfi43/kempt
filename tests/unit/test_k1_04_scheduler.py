from pathlib import Path
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from kempt.platform import scheduler as mod


class SchedulerTests(TestCase):
    def setUp(self):
        self.service = Mock()
        self.service.GetFolder.side_effect = OSError("scheduler unavailable")
        self.enterContext(patch.object(mod, "get_task_scheduler_service", return_value=self.service))
        self.enterContext(patch.object(mod, "personal_task_name", return_value="test"))
        self.enterContext(patch.object(mod.subprocess, "run", side_effect=TimeoutExpired("mock", 15)))
        self.args = SimpleNamespace(enabled=False), Path("."), Path(".")

    def test_real_com_error_for_missing_task_is_absent(self):
        class ComError(Exception):
            hresult = -2147352567  # DISP_E_EXCEPTION, what pywin32 really reports
            excepinfo = (0, None, None, None, 0, -2147024894)  # 0x80070002

        self.service.GetFolder.side_effect = ComError()
        mod.apply_personal_task(*self.args)
        self.assertTrue(mod.personal_task_status(*self.args)["matches_config"])

    def test_unknown_is_not_disabled(self):
        result = mod.personal_task_status(*self.args)
        self.assertFalse(result["matches_config"])

    def test_disable_requires_authoritative_result(self):
        with self.assertRaises(RuntimeError):
            mod.apply_personal_task(*self.args)
        self.service.GetFolder.side_effect = FileNotFoundError()
        mod.apply_personal_task(*self.args)
        self.assertTrue(mod.personal_task_status(*self.args)["matches_config"])
