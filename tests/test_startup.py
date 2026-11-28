from contextlib import nullcontext
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from desktop import startup
from desktop.server import Handler


class StartupTests(unittest.TestCase):
    def test_login_command_preserves_packaged_program_and_custom_profile(self):
        with TemporaryDirectory() as root:
            app = Path(root).resolve() / "小屏 工作台.exe"
            directory = Path(root).resolve() / "配置 文件"
            with patch.object(startup.sys, "frozen", True, create=True), patch.object(startup.sys, "executable", str(app)):
                self.assertEqual(startup.launch_command(8741, directory, directory), f'"{app}" --background')
                self.assertEqual(startup.launch_command(9123, directory, Path(root)),
                                 f'"{app}" --background --port 9123 --data-dir "{directory}"')

    def test_source_uses_windowless_python_from_same_environment(self):
        with TemporaryDirectory() as root, patch.object(startup.sys, "executable", str(Path(root) / "python.exe")):
            folder = Path(root).resolve()
            self.assertIsNone(startup.launch_command(8741, folder, folder))
            (folder / "pythonw.exe").touch()
            command = startup.launch_command(8741, folder, folder)
            self.assertIn(str(folder / "pythonw.exe"), command)
            self.assertIn(str(Path(startup.__file__).resolve().parents[1] / "panel_studio.py"), command)
            self.assertTrue(command.endswith(" --background"))

    def test_settings_api_uses_derived_command_and_honours_windows_disable(self):
        # All writes land in this mapping, including when the test runs on a real Windows desktop.
        values = {(startup.RUN, "OtherApp"): "keep"}
        registry = Mock()
        registry.OpenKey.side_effect = lambda hive, path, *args: nullcontext(path)
        registry.CreateKeyEx.side_effect = registry.OpenKey.side_effect

        def read(path, name):
            if (path, name) not in values:
                raise FileNotFoundError()
            return values[path, name], registry.REG_SZ

        def delete(path, name):
            if (path, name) not in values:
                raise FileNotFoundError()
            del values[path, name]

        registry.QueryValueEx.side_effect = read
        registry.DeleteValue.side_effect = delete
        registry.SetValueEx.side_effect = lambda path, name, reserved, kind, text: values.update({(path, name): text})
        command = r'"C:\小屏 工具\PanelStudio.exe" --background'
        with (patch.object(startup, "winreg", registry), patch.object(startup, "launch_command", return_value=command),
              ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server):
            server.studio = SimpleNamespace(settings=Path("settings.json"))
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                def get(body=None, editor=True):
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    headers = {"Content-Type":"application/json"}
                    if editor:
                        headers["X-Panel-Client"] = "editor"
                    conn.request("GET" if body is None else "POST", "/api/startup",
                                 json.dumps(body) if body is not None else None, headers)
                    try:
                        reply = conn.getresponse()
                        return reply.status, json.loads(reply.read())
                    finally:
                        conn.close()

                self.assertFalse(get()[1]["enabled"])
                self.assertEqual(get({"enabled": True}, editor=False)[0], 403)
                self.assertEqual(get({"enabled": "true"})[0], 400)
                self.assertTrue(get({"enabled": True, "command": "example.exe"})[1]["enabled"])
                self.assertEqual(values[startup.RUN, startup.VALUE_NAME], command)
                values[startup.APPROVAL, startup.VALUE_NAME] = (3).to_bytes(4, "little") + bytes(8)
                self.assertTrue(get()[1]["blockedByWindows"])
                self.assertFalse(get({"enabled": True})[1]["enabled"])
                self.assertFalse(get({"enabled": False})[1]["enabled"])
                self.assertEqual(get({"enabled": False})[0], 200)
                self.assertNotIn((startup.RUN, startup.VALUE_NAME), values)
                self.assertIn((startup.APPROVAL, startup.VALUE_NAME), values)
                self.assertEqual(values[startup.RUN, "OtherApp"], "keep")
            finally:
                server.shutdown()
                worker.join()
