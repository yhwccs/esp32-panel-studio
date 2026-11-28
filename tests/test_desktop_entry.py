from contextlib import closing
from http.client import HTTPConnection
import threading
import unittest
from unittest.mock import Mock, patch

from desktop.server import Handler, WorkbenchServer, activate_existing


class DesktopEntryTests(unittest.TestCase):
    def setUp(self):
        self.server = WorkbenchServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.server.shell = Mock()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def test_login_is_silent_and_double_click_reopens_only_the_resident_window(self):
        with self.assertRaises(OSError):
            with WorkbenchServer(("127.0.0.1", self.port), Handler):
                self.fail("A second instance must not own the workbench port")
        with patch("desktop.server.webbrowser.open") as browser:
            self.assertTrue(activate_existing(self.port, False))
            self.server.shell.show.assert_not_called()
            self.assertTrue(activate_existing(self.port, True))
            self.server.shell.show.assert_called_once()
            browser.assert_not_called()

    def test_open_window_obeys_editor_origin_and_headless_service_is_compatible(self):
        with closing(HTTPConnection("127.0.0.1", self.port)) as client:
            client.request("POST", "/api/open-window", "{}", {
                "Content-Type": "application/json", "X-Panel-Client": "editor", "Origin":"http://example.org"})
            response = client.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
        self.server.shell.show.assert_not_called()
        self.server.shell = None
        with patch("desktop.server.webbrowser.open") as browser:
            self.assertTrue(activate_existing(self.port, True))
            browser.assert_called_once_with(f"http://127.0.0.1:{self.port}/")
