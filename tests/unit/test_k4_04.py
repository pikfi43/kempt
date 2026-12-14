from unittest.mock import Mock

import pytest

from kempt.gui.app import MainWindow


@pytest.mark.parametrize(("preview", "button"), [(False, "cleanup"), (True, "preview")])
def test_tray_uses_normal_page_action(preview, button):
    window = Mock()
    MainWindow._tray_run(window, preview)
    window.bridge.personal_run.assert_not_called()
    window._restore_from_tray.assert_called_once()
    script = window.view.page.return_value.runJavaScript.call_args.args[0]
    assert f"getElementById('{button}')?.click()" in script
    assert "dialog[open]" in script
