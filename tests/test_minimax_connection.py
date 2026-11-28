from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from desktop import extra_quota
from desktop.server import Studio


def response(payload):
    return BytesIO(json.dumps(payload).encode())


class MiniMaxConnectionTests(unittest.TestCase):
    def test_validate_then_save_and_reject_replacement(self):
        valid = {"base_resp": {"status_code": 0}, "model_remains": [
            {"model_name": "general", "current_interval_remaining_percent": 0,
             "current_weekly_remaining_percent": 88}]}
        with tempfile.TemporaryDirectory() as directory, patch("desktop.extra_quota.urllib.request.build_opener") as opener:
            studio = Studio(Path(directory))
            request = opener.return_value.open
            request.return_value = response(valid)
            public = studio.connect_minimax("cn", "synthetic-local-only")
            self.assertTrue(public["ok"])
            self.assertEqual([w["percent"] for w in public["account"]["windows"]], [0, 88])
            self.assertEqual(request.call_args.args[0].full_url, extra_quota.MINIMAX_ENDPOINTS["cn"])
            self.assertEqual(studio.minimax_connection(), {"region": "cn", "saved": True, "source": "saved"})
            request.return_value = response({"base_resp": {"status_code": 1004, "status_msg": "sensitive reply"}})
            with self.assertRaisesRegex(ValueError, "套餐密钥"):
                studio.connect_minimax("global", "synthetic-replacement")
            self.assertEqual(studio.minimax_credentials.get(), ("cn", "synthetic-local-only"))
            for safe in (public, studio.state(), studio.minimax_connection()):
                self.assertNotIn("synthetic-", json.dumps(safe))
            self.assertTrue(studio.disconnect_minimax()["ok"])
            self.assertFalse(studio.minimax_connection()["saved"])
            self.assertEqual(studio.state()["accounts"]["minimax"]["windows"], [])

    def test_reject_invalid_input_and_unverified_results_without_saving(self):
        with tempfile.TemporaryDirectory() as directory, patch("desktop.extra_quota.urllib.request.build_opener") as opener:
            studio = Studio(Path(directory))
            for region, key in (("https://example.org", "abc"), ("cn", "one\ntwo"), ("global", None)):
                with self.assertRaises(ValueError):
                    studio.connect_minimax(region, key)
            opener.assert_not_called()
            for payload in ({}, {"model_remains": []}, {"model_remains": [42]}):
                opener.return_value.open.return_value = response(payload)
                with self.assertRaises(ValueError):
                    studio.connect_minimax("global", "synthetic")
            error = HTTPError("some-url", 403, "upstream-secret", {}, None)
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(ValueError, "地区") as rejected:
                studio.connect_minimax("global", "synthetic")
            self.assertNotIn("upstream-secret", str(rejected.exception))
            self.assertIsNone(studio.minimax_credentials.get())
