from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from PIL import Image

from desktop.server import Handler, Studio


class LayoutApiTests(unittest.TestCase):
    def test_eighth_page_mixed_order_preview_and_persistence(self):
        net = {"metric": "network", "label": "实时上下行", "color": "#fff824"}
        rules = [{"id": "codex:main:10080m", "style": "number", "label": "周额度"},
                 {"id": "codex:main:300m", "visible": False}]
        account = {"provider": "codex", "label": "我的 GPT", "color": "#0f9dec", "style": "ring", "windowRules": rules}
        week = {"metric": "ag_gemini_week", "label": "周额度", "color": "#b6b3ff", "style": "number"}
        cpu = {"metric": "cpu", "label": "CPU", "color": "#009dff"}
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.studio = Studio(Path(directory))
            layout = server.studio.state()["layout"]
            pages = list(layout["pages"])
            pages[1] = {**pages[1], "overrides": {"codex": {"style": "number", "windowRules": rules[::-1]}}}
            while len(pages) < 8:
                pages.append({"name": f"混合 {len(pages)+1}", "type": "mixed",
                              "background": "#161616", "items": [net, account, cpu]})
            pages[-1]["items"] = [account, cpu, net, week]
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            def post(path, body):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    conn.request("POST", path, json.dumps(body).encode(),
                                 {"X-Panel-Client": "editor", "Content-Type": "application/json"})
                    response = conn.getresponse()
                    return response.status, response.read()
                finally:
                    conn.close()
            try:
                self.assertEqual(post("/api/layout", {"pages": pages})[0], 200)
                for degree, size in ((0, (368, 448)), (90, (448, 368))):
                    status, png = post(f"/api/preview?page=7&rotation={degree}", {"pages": pages})
                    self.assertEqual(status, 200)
                    with Image.open(BytesIO(png)) as preview:
                        self.assertEqual(preview.size, size)
                self.assertEqual(post("/api/preview?page=8", {"pages": pages})[0], 400)
                self.assertEqual(post("/api/layout", {"pages": pages+[pages[-1]]})[0], 400)
                for bad in ([rules[0], rules[0]], [{}], [{"id":"weekly", "visible":"false"}],
                            [{"id":"weekly", "style":"invalid"}]):
                    invalid = {**pages[1], "overrides": {"codex": {"windowRules": bad}}}
                    self.assertEqual(post("/api/layout", {"pages": [invalid]})[0], 400)
                self.assertEqual(Studio(Path(directory)).state()["layout"], {"pages": pages})
            finally:
                server.shutdown()
                worker.join(3)
