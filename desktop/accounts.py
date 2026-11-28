"""Account summaries shared by the editor and the board renderer."""

from datetime import datetime
from hashlib import sha256
from urllib.parse import quote

PROVIDERS = {"codex": "ChatGPT / Codex", "claude": "Claude Code",
             "antigravity": "Antigravity", "minimax": "MiniMax Token Plan", "deepseek": "DeepSeek"}
PREFIXES = {"codex": "codex_", "claude": "claude_", "antigravity": "ag_", "minimax": "minimax_",
            "deepseek": "deepseek_"}


def window_id(provider, *parts):
    """Keep rule identities independent of presentation order, usage and reset times."""
    identity = ":".join([provider, *(quote(str(part), safe="") for part in parts)])
    if len(identity) <= 256:
        return identity
    return provider + ":" + sha256(identity.encode("ascii")).hexdigest()


def period_label(minutes):
    if minutes == 10080:
        return "周额度"
    if minutes and minutes > 0:
        if minutes % 1440 == 0:
            return f"{minutes // 1440} 天"
        if minutes % 60 == 0:
            return f"{minutes // 60} 小时"
        return f"{minutes} 分钟"
    return ""


def account_summary(provider, readings, fallback="正在读取"):
    source = [(key, row) for key, row in readings.items() if key.startswith(PREFIXES[provider])]
    plan = next((row["plan"] for _, row in source if row.get("plan")), "")
    groups = {}
    for key, row in source:
        remaining = row.get("remaining")
        detail = row.get("display_text", "")
        if remaining is None and not detail:
            continue
        group = row.get("group", "")
        minutes = row.get("window_minutes")
        period = row.get("window_label") or period_label(minutes)
        if not period:
            period = "次窗口" if key.endswith("secondary") else "额度窗口"
        label = f"{group} · {period}" if group else period
        reset = ""
        if row.get("resets_at"):
            try:
                reset = datetime.fromtimestamp(row["resets_at"]).strftime("%m-%d %H:%M")
            except (ValueError, OverflowError, OSError):
                pass
        order = minutes or (0 if period == "当前窗口" else float("inf"))
        groups.setdefault(group, []).append((order, {
            "id": row.get("window_id", key), "label": label, "percent": remaining, "reset": reset, "detail": detail}))
    windows = [window for rows in groups.values() for _, window in sorted(rows, key=lambda item: item[0])]
    reasons = [row["status"] for _, row in source if row.get("status")]
    reason = next((s for s in reasons if s != "账号未提供此窗口"), reasons[0] if reasons else fallback)
    return {"label": PROVIDERS[provider], "plan": plan, "windows": windows,
            "status": "已读取" if windows else reason}
