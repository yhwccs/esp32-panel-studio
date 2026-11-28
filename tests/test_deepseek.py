from datetime import datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from desktop import deepseek
from desktop.accounts import account_summary
from desktop.display import render, validate_layout
from desktop.metrics import LABELS
from desktop.server import Handler, Studio


def report(available=True):
    return {"is_available": available, "balance_infos": [
        {"currency": "CNY", "total_balance": "110.005600", "granted_balance": "0", "topped_up_balance": "110.0056"},
        {"currency": "USD", "total_balance": "0.02", "granted_balance": "0.010", "topped_up_balance": "0.01"}]}


class DeepSeekTests(unittest.TestCase):
    def test_amounts_are_exact_selectable_and_never_percentages(self):
        readings = deepseek.balance_readings(report())
        account = account_summary("deepseek", readings)
        windows = account["windows"]
        self.assertEqual(account["plan"], "API 可用")
        self.assertEqual([w["detail"] for w in windows], ["¥110.0056", "¥0.00", "¥110.0056", "$0.02", "$0.01", "$0.01"])
        self.assertEqual(len({w["id"] for w in windows}), 6)
        self.assertTrue(all(w["percent"] is None and not w["reset"] for w in windows))
        self.assertEqual(windows[0]["label"], "人民币 · 可用余额")
        one = report(False)
        one["balance_infos"] = [dict(one["balance_infos"][0], total_balance="-0.001")]
        reduced = account_summary("deepseek", deepseek.balance_readings(one))
        self.assertEqual(reduced["plan"], "余额不足")
        self.assertEqual(reduced["windows"][0]["id"], windows[0]["id"])
        self.assertEqual(reduced["windows"][0]["detail"], "¥-0.001")
        layout = validate_layout({"pages": [{"type": "accounts", "name": "余额", "background": "#10181d",
            "providers": ["deepseek"], "overrides": {"deepseek": {"windowRules": [
                {"id": windows[-1]["id"], "style": "number"}, {"id": windows[0]["id"], "visible": False}]}}}]}, LABELS)
        self.assertEqual(render(layout, {}, datetime(2026, 1, 1), accounts={"deepseek": account}).size, (368, 448))

    def test_invalid_and_partial_balances_are_rejected(self):
        bad = [None, {}, {"is_available": True, "balance_infos": []}, {"is_available": "false", "balance_infos": []}]
        for field, value in (("currency", []), ("currency", "invalid"), ("total_balance", "NaN"),
                             ("total_balance", "1e800"), ("granted_balance", None)):
            data = report()
            data["balance_infos"][1][field] = value
            bad.append(data)
        duplicate = report()
        duplicate["balance_infos"][1]["currency"] = "CNY"
        for data in [*bad, duplicate]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                deepseek.balance_readings(data)

    def test_verified_key_is_private_and_failed_replacement_keeps_old_balance(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"DEEPSEEK_API_KEY": ""}), \
                patch("desktop.deepseek.request.build_opener") as opener:
            studio = Studio(Path(folder))
            key = "synthetic-deepseek-existing"
            send = opener.return_value.open
            self.assertEqual(studio.deepseek_connection(), {"saved": False, "source": "none"})
            send.return_value = BytesIO(json.dumps(report()).encode())
            connected = studio.connect_deepseek(key)
            req = send.call_args.args[0]
            self.assertEqual((req.full_url, req.get_method()), (deepseek.BALANCE_URL, "GET"))
            self.assertEqual(req.get_header("Authorization"), "Bearer " + key)
            self.assertEqual(studio.deepseek_connection(), {"saved": True, "source": "saved"})
            self.assertEqual(studio.deepseek_credentials.get(), key)
            self.assertNotIn(key.encode(), studio.deepseek_credentials.path.read_bytes())
            send.side_effect = HTTPError(deepseek.BALANCE_URL, 401, "synthetic-upstream-secret", {}, None)
            with self.assertRaisesRegex(ValueError, "开放平台") as failed:
                studio.connect_deepseek("synthetic-invalid")
            self.assertNotIn("secret", str(failed.exception))
            self.assertEqual(studio.deepseek_credentials.get(), key)
            self.assertEqual(studio.state()["accounts"]["deepseek"], connected["account"])
            self.assertNotIn("synthetic-", json.dumps([connected, studio.state(), studio.deepseek_connection()]))
            total = studio.state()["metrics"]["deepseek_cny_total_balance"]
            self.assertEqual((total["value"], total["percent"], total["detail"]), ("¥110.0056", None, "API 可用"))
            self.assertNotIn(key, studio.settings.read_text("utf-8"))
            with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "synthetic-environment"}):
                self.assertTrue(studio.disconnect_quota_key("deepseek")["ok"])
                self.assertEqual(studio.deepseek_connection(), {"saved": False, "source": "env"})
                balances = deepseek.read_balance(None)
                self.assertIn("密钥", balances["deepseek_cny_total_balance"]["status"])
                self.assertEqual(send.call_args.args[0].get_header("Authorization"), "Bearer synthetic-environment")

    def test_disconnected_key_cannot_publish_late_poll(self):
        entered, release = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as folder:
            studio = Studio(Path(folder))
            stale = deepseek.balance_readings(report())
            def delayed(saved):
                entered.set()
                release.wait(4)
                return stale
            worker = threading.Thread(target=studio._poll_key_quota, args=("deepseek", delayed), daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                studio.disconnect_quota_key("deepseek")
                studio.close()
            finally:
                release.set()
                worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertEqual(studio.state()["accounts"]["deepseek"]["windows"], [])

    def test_editor_connection_routes_for_verify_read_and_disconnect(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"DEEPSEEK_API_KEY": ""}), \
                ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd, \
                patch.object(deepseek, "fetch_balance", return_value=deepseek.balance_readings(report())):
            httpd.studio = Studio(Path(folder))
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                def call(method, route, body=None):
                    connection = HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
                    try:
                        connection.request(method, "/api/" + route, json.dumps(body).encode() if body is not None else None,
                                           {"Content-Type": "application/json", "X-Panel-Client": "editor"})
                        response = connection.getresponse()
                        data = json.loads(response.read())
                        self.assertEqual(response.status, 200, data)
                        self.assertNotIn("local-test-key", json.dumps(data))
                        return data
                    finally:
                        connection.close()
                self.assertEqual(call("GET", "deepseek-connection")["source"], "none")
                self.assertTrue(call("POST", "deepseek-connection", {"key": "local-test-key"})["ok"])
                self.assertTrue(call("GET", "deepseek-connection")["saved"])
                self.assertEqual(len(call("GET", "state")["accounts"]["deepseek"]["windows"]), 6)
                self.assertTrue(call("POST", "deepseek-disconnect", {})["ok"])
                self.assertFalse(call("GET", "deepseek-connection")["saved"])
            finally:
                httpd.shutdown()
                worker.join(3)
