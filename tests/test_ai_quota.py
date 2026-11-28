import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from desktop import ai_quota as quota
from desktop import extra_quota as extra
from desktop.accounts import account_summary


class QuotaTests(unittest.TestCase):
    def test_actual_window_duration_and_missing_secondary(self):
        main = {"primary": {"usedPercent": 21, "windowDurationMins": 10080, "resetsAt": 500}}
        data = quota._codex_windows({"rateLimitsByLimitId": {"codex": main},
                                    "rateLimits": {"primary": {"usedPercent": 99}}}, 100)
        self.assertEqual((data["codex_primary"]["remaining"], data["codex_primary"]["window_minutes"]),
                         (79, 10080))
        self.assertIsNone(data["codex_secondary"]["remaining"])

    def test_zero_percent_and_invalid_types(self):
        for used, expected in ((0, 100), (100, 0), (False, None), ("0", None), (float("nan"), None)):
            with self.subTest(used=used):
                data = quota._codex_windows({"rateLimits": {"primary": {"usedPercent": used}}}, 100)
                self.assertEqual(data["codex_primary"]["remaining"], expected)

    def test_claude_cache_minimizes_input_and_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "quota.json"
            payload = {"session_id": "sample-session-identifier",
                       "rate_limits": {"five_hour": {"used_percentage": 12.5, "resets_at": 5000},
                                       "seven_day": {"used_percentage": 100, "resets_at": 1100}}}
            quota._capture_claude(payload, path, 1000)
            snapshot = json.loads(path.read_text())
            self.assertNotIn("session_id", snapshot)
            self.assertNotIn("sample-session", path.read_text())
            data = quota._claude_windows(snapshot, 1050)
            self.assertEqual(data["claude_primary"]["remaining"], 87.5)
            self.assertEqual(data["claude_secondary"]["remaining"], 0)
            self.assertIsNone(quota._claude_windows(snapshot, 1100)["claude_secondary"]["remaining"])
            self.assertIsNone(quota._claude_windows(snapshot, 1301)["claude_primary"]["remaining"])
            quota._capture_claude({}, path, 1250)
            self.assertEqual(json.loads(path.read_text())["windows"], {})

    def test_antigravity_groups_keep_distinct_windows(self):
        buckets = [{"id": "gemini-5h", "remaining_fraction": 0, "reset_time": "1970-01-01T00:00:00Z"},
                   {"id": "gemini-weekly", "remaining_fraction": 0.9829},
                   {"id": "gemini-argon-wtu-weekly", "remaining_fraction": 0.12},
                   {"id": "3p-5h", "remaining_fraction": 1},
                   {"id": "3p-weekly", "remaining_fraction": 1, "disabled": True}]
        report = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [{"buckets": buckets}]}}}
        data = extra._agy_windows(report, 100)
        self.assertEqual([data[k]["remaining"] for k, _ in extra.AG_BUCKETS.values()], [0, 98.29, 100, None])
        self.assertIsNone(data["ag_gemini_5h"]["resets_at"])
        report["status"] = "ERROR"
        self.assertTrue(all(v["remaining"] is None for v in extra._agy_windows(report, 100).values()))

    def test_old_agy_must_never_treat_slash_command_as_prompt(self):
        with patch.object(extra, "_agy_path", return_value="agy"), patch.object(extra, "_cli") as cli:
            cli.return_value.stdout = b"1.1.10"
            cli.return_value.returncode = 0
            self.assertIsNone(extra.read_antigravity()["ag_gemini_5h"]["remaining"])
            self.assertEqual(cli.call_count, 1)
            self.assertEqual(cli.call_args.args[0], ["agy", "--version"])

    def test_bucket_id_stays_with_its_group_when_order_and_quota_change(self):
        bucket = {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.4}
        groups = [{"id": "alpha", "name": "First", "buckets": [bucket]},
                  {"id": "beta", "name": "Second", "buckets": [dict(bucket, remaining_fraction=0.77)]}]
        report = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}
        def ids():
            return [w["id"] for w in account_summary("antigravity", extra._agy_windows(report, 10))["windows"]]
        original = ids()
        self.assertEqual(len(set(original)), 2)
        groups.reverse()
        groups[0]["name"] = "Renamed"
        groups[1]["buckets"][0]["remaining_fraction"] = 0
        self.assertEqual(ids(), list(reversed(original)))

    def test_antigravity_preserves_extra_model_buckets_and_actual_period(self):
        weekly = {"id": "gemini-weekly", "window": "weekly", "name": "Weekly Limit Remaining",
                  "remaining_fraction": 0}
        extra_week = dict(weekly, id="gemini-argon-wtu-weekly", remaining_fraction=0.31)
        custom = {"id": "new-limit", "window": "monthly", "remaining_fraction": 0.72}
        groups = [{"name": "Gemini Models", "buckets": [weekly, extra_week, extra_week, custom]},
                  {"name": "Claude and GPT models", "buckets": [
                      {"id": "3p-5h", "window": "24h", "remaining_fraction": 0.95},
                      dict(custom, disabled=True)]},
                  {"name": "Hidden group", "disabled": True, "buckets": [custom]}]
        report = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}
        data = extra._agy_windows(report, 100)
        self.assertEqual(data["ag_claude_5h"]["window_minutes"], 1440)
        self.assertEqual(data["ag_gemini_week"]["group"], "Gemini Models")
        summary = account_summary("antigravity", data)
        labels = {row["percent"]: row["label"] for row in summary["windows"]}
        self.assertEqual(len(summary["windows"]), 4)
        self.assertNotEqual(labels[0], labels[31])
        self.assertIn("argon", labels[31])
        self.assertIn("monthly", labels[72])
        self.assertIn("Claude and GPT models", labels[95])

    def test_minimax_uses_explicit_percent_and_weekly_boost(self):
        row = {"model_name": "general", "current_interval_remaining_percent": 0,
               "remains_time": 4000, "current_weekly_remaining_percent": 80,
               "current_interval_usage_count": 98765, "weekly_boost_permille": 1500}
        data = extra._minimax_windows({"model_remains": [row]}, 1000)
        self.assertEqual(data["minimax_5h"]["remaining"], 0)
        self.assertEqual(data["minimax_5h"]["resets_at"], 1004)
        self.assertEqual(data["minimax_week"]["remaining"], 120)
        del row["current_interval_remaining_percent"]
        row["current_weekly_status"] = 3
        data = extra._minimax_windows({"model_remains": [row]}, 1000)
        self.assertIsNone(data["minimax_5h"]["remaining"])
        self.assertEqual(data["minimax_week"]["status"], "该窗口不限量")

    def test_minimax_multiple_pools_actual_duration_and_unlimited(self):
        start = 3_600_000
        general = {"model_name": "general", "start_time": start, "end_time": start + 86_400_000,
                   "current_interval_remaining_percent": 0, "current_weekly_status": 3}
        video = {"model_name": "video", "current_interval_remaining_percent": 45,
                 "remains_time": 7000}
        excluded = {"model_name": "unavailable", "current_interval_status": 3, "current_weekly_status": 3,
                    "current_interval_total_count": 0, "current_weekly_total_count": 0}
        data = extra._minimax_windows({"model_remains": [general, excluded, video]}, 1000)
        self.assertEqual(data["minimax_5h"]["window_minutes"], 1440)
        self.assertIsNone(data["minimax_week"]["remaining"])
        summary = account_summary("minimax", data)
        self.assertEqual(len(summary["windows"]), 3)
        self.assertEqual({(r["label"], r["percent"], r["detail"]) for r in summary["windows"]},
                         {("通用 · 1 天", 0, ""), ("通用 · 周额度", None, "不限量"),
                          ("视频 · 当前窗口", 45, "")})
        old = dict(general, model_name="MiniMax-M*")
        self.assertEqual(extra._minimax_windows({"model_remains": [video, old]}, 1000)
                         ["minimax_5h"]["remaining"], 0)
        missing = extra._minimax_windows({"model_remains": [dict(excluded, model_name="general")]}, 1000)
        self.assertEqual(account_summary("minimax", missing)["status"], "当前套餐未包含此额度")
        only_excluded = extra._minimax_windows({"model_remains": [excluded]}, 1000)
        self.assertEqual(account_summary("minimax", only_excluded)["status"], "当前套餐未包含此额度")
        same_period = dict(general, end_time=start + 7 * 86_400_000)
        rows = account_summary("minimax", extra._minimax_windows({"model_remains": [same_period]}, 1000))["windows"]
        self.assertNotEqual(rows[0]["label"], rows[1]["label"])


if __name__ == "__main__":
    unittest.main()
