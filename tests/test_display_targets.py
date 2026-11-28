from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop.server import Studio


class DisplayTargetTests(unittest.TestCase):
    def test_queued_settings_must_match_the_current_physical_target(self):
        with TemporaryDirectory() as directory:
            studio = Studio(Path(directory))
            changes = {"rotation": 90, "scrollReversed": False}
            usb = {"mode": "usb", "port": "COM41"}
            wifi = {"mode": "wifi", "host": "192.168.15.2"}
            settings = {"brightness": 50, "interval": 0, "page": 0, "rotation": 90, "scrollReversed": False}
            with patch.object(studio.link, "set_display", return_value=settings) as send:
                for target, outdated in (
                    (usb, {**usb, "port": "COM42"}),
                    (wifi, {**wifi, "host": "192.168.15.3"}),
                    (wifi, usb),
                ):
                    studio.update("connection", target)
                    with self.assertRaisesRegex(OSError, "连接已切换"):
                        studio.set_display({"target": outdated, "changes": changes})
                    send.assert_not_called()
                    self.assertEqual(studio.set_display({"target": target, "changes": changes}), settings)
                    send.assert_called_once_with(studio.connection, studio.key, changes)
                    send.reset_mock()
                for invalid in ({"changes": changes}, {"target": None, "changes": changes},
                                {"target": {"mode": "preview"}, "changes": changes}):
                    with self.assertRaises(ValueError):
                        studio.set_display(invalid)
                    send.assert_not_called()
                self.assertEqual(studio.set_display(changes), settings)
                send.assert_called_once_with(studio.connection, studio.key, changes)
