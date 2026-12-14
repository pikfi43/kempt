from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from kempt.core.runner import KemptRunner


class ConditionTests(TestCase):
    def test_enabled_checks_fail_closed(self):
        for method in ("get_power_status", "get_idle_seconds", "is_fullscreen_active"):
            with self.subTest(method=method):
                runner = object.__new__(KemptRunner)
                runner.event_callback = Mock()
                runner._output_failed = False
                runner.platform = Mock()
                getattr(runner.platform, method).side_effect = OSError("status unknown")
                settings = SimpleNamespace(on_ac_only=method == "get_power_status",
                                           idle_minutes=int(method == "get_idle_seconds"),
                                           skip_fullscreen=method == "is_fullscreen_active")
                self.assertFalse(runner.check_system_conditions(settings)[0])
