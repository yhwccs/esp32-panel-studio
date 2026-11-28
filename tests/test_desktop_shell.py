from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from desktop.shell import NativeShell
from desktop.server import Studio


class DesktopShellTests(unittest.TestCase):
    def make_shell(self, background=True):
        stop = Mock()
        host = Mock()
        with patch.dict("sys.modules", {"desktop.native_webview": SimpleNamespace(WebViewHost=host)}):
            shell = NativeShell("http://127.0.0.1:9001/", Path("测试资料"), background, stop)
        host.assert_called_once_with("http://127.0.0.1:9001/", Path("测试资料"), background, shell.icon_path)
        return shell, stop

    def test_early_activation_and_exit_share_one_window(self):
        shell, stop = self.make_shell()
        shell.show()
        shell.window.show.assert_called_once()
        shell.close()
        shell.show()
        with patch.object(shell, "_tray") as tray:
            shell.run()
        tray.assert_not_called()
        shell.window.show.assert_called_once()
        shell.window.close.assert_called_once()
        shell.window.run.assert_not_called()
        stop.assert_called_once()

    def test_close_from_tray_releases_service_after_main_loop(self):
        shell, stop = self.make_shell()
        tray = Mock()
        finished = threading.Event()
        tray_gone = threading.Event()

        def tray_loop(ready):
            ready(tray)
            shell.show()
            shell.close()
            tray_gone.wait(2)

        tray.run.side_effect = tray_loop
        tray.stop.side_effect = tray_gone.set
        shell.window.close.side_effect = finished.set
        shell.window.run.side_effect = lambda: self.assertTrue(finished.wait(2))
        with patch.object(shell, "_tray", return_value=tray):
            shell.run()
        self.assertTrue(tray.visible)
        shell.window.show.assert_called_once()
        self.assertTrue(tray_gone.is_set())
        stop.assert_called_once()

    def test_native_initialization_failure_still_ends_tray_and_service(self):
        shell, stop = self.make_shell(False)
        tray = Mock()
        shell.window.run.side_effect = OSError("Failed to create WebView2")
        with patch.object(shell, "_tray", return_value=tray), self.assertRaisesRegex(OSError, "WebView2"):
            shell.run()
        tray.stop.assert_called()
        stop.assert_called_once()

    def test_tooltip_follows_active_board_and_marks_stale_reports(self):
        studio = Studio.__new__(Studio)
        studio.lock = threading.RLock()
        studio.selected_device_id = "0102030405ab"
        studio.connection = {"mode": "usb", "port": "COM4", "host": ""}
        studio.status = {"connectionState": "connected", "connected": True, "lastProbeAt": 99, "staleAfterSeconds": 5}
        with patch("desktop.server.time.time", return_value=100):
            self.assertEqual(studio.tray_status(), ("小屏工作台 · 小屏 0405AB · 已连接 USB · COM4", False))
            studio.connection.update(mode="wifi", host="192.0.2.15")
            self.assertIn("Wi-Fi · 192.0.2.15", studio.tray_status()[0])
            studio.status["lastProbeAt"] = 94
            self.assertEqual(studio.tray_status(), ("小屏工作台 · 小屏 0405AB · 设备回报超时", True))
            studio.status.update(connected=False, connectionState="disconnected")
            self.assertIn("已断开", studio.tray_status()[0])
            self.assertTrue(studio.tray_status()[1])
            studio.status.update(connectionState="searching")
            self.assertIn("查找 USB", studio.tray_status()[0])
            studio.status.update(connectionState="preview")
            self.assertEqual(studio.tray_status(), ("小屏工作台 · 仅在电脑预览", False))

    def test_tray_badge_changes_once_per_transition_and_clears_on_reconnect(self):
        from PIL import Image

        shell, _ = self.make_shell()
        original = Image.new("RGBA", (64, 64), "black")
        writes = []

        class Icon:
            def __setattr__(self, name, value):
                writes.append((name, value))
                super().__setattr__(name, value)

        tray = Icon()
        tray.icon, tray.title = original, "小屏工作台"
        writes.clear()
        reports = [("已连接 USB", False), ("断开", True), ("断开", True), ("已连接 Wi-Fi", False)]
        shell.tray_status = Mock(side_effect=reports)
        shell.exiting = Mock()
        shell.exiting.is_set.side_effect = [False] * len(reports) + [True]
        shell._follow_connection(tray)

        images = [value for kind, value in writes if kind == "icon"]
        self.assertEqual(len(images), 2)
        self.assertEqual(images[0].getpixel((46, 46)), (255, 255, 255, 255))
        self.assertEqual(images[0].getpixel((46, 37)), (168, 38, 49, 255))
        self.assertIs(images[1], original)
        self.assertEqual([value for kind, value in writes if kind == "title"], ["已连接 USB", "断开", "已连接 Wi-Fi"])
