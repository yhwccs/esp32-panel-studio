import unittest

from desktop.accounts import account_summary
from desktop.ai_quota import _codex_windows


class AccountPageTests(unittest.TestCase):
    def test_plus_uses_reported_durations_in_either_slot_order(self):
        five = {"windowDurationMins": 300, "usedPercent": 100}
        week = {"windowDurationMins": 10080, "usedPercent": 9, "resetsAt": 1795996800}
        for primary, secondary in ((five, week), (week, five)):
            result = {"rateLimits": {"planType": "plus", "primary": primary, "secondary": secondary}}
            account = account_summary("codex", _codex_windows(result, 100))
            self.assertEqual(account["plan"], "Plus")
            self.assertEqual([(w["label"], w["percent"]) for w in account["windows"]],
                             [("5 小时", 0), ("周额度", 91)])
            self.assertEqual([w["id"] for w in account["windows"]], ["codex:main:300m", "codex:main:10080m"])
            self.assertTrue(account["windows"][1]["reset"])

    def test_single_week_and_separate_named_pool(self):
        base = {"limitId": "codex", "planType": "promax",
                "primary": {"windowDurationMins": 10080, "usedPercent": 18}, "secondary": None}
        report = {"rateLimits": base, "rateLimitsByLimitId": {"codex": base}}
        account = account_summary("codex", _codex_windows(report, 100))
        self.assertEqual(account["plan"], "promax")
        self.assertEqual([w["label"] for w in account["windows"]], ["周额度"])
        report["rateLimitsByLimitId"]["extra"] = {
            "limitName": "Extra", "primary": {"windowDurationMins": 1440, "usedPercent": 0}}
        account = account_summary("codex", _codex_windows(report, 100))
        self.assertEqual([w["label"] for w in account["windows"]], ["周额度", "Extra · 1 天"])
        self.assertEqual([w["id"] for w in account["windows"]], ["codex:main:10080m", "codex:pool:extra:1440m"])

    def test_unconnected_account_and_explicit_unlimited(self):
        disconnected = account_summary("claude", {"claude_primary": {"status": "等待 Claude 状态栏"}})
        self.assertEqual(disconnected["windows"], [])
        self.assertEqual(disconnected["status"], "等待 Claude 状态栏")
        rows = {"minimax_week": {"window_minutes": 10080, "display_text": "不限量"}}
        self.assertEqual(account_summary("minimax", rows)["windows"],
                         [{"id": "minimax_week", "label": "周额度", "detail": "不限量", "percent": None, "reset": ""}])
