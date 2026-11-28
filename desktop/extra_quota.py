"""Read the official Antigravity usage command and MiniMax Token Plan quota."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from .ai_quota import HIDDEN, NO_WINDOW, _entry
from .accounts import period_label, window_id


AG_BUCKETS = {
    "gemini-5h": ("ag_gemini_5h", 300), "gemini-weekly": ("ag_gemini_week", 10080),
    "3p-5h": ("ag_claude_5h", 300), "3p-weekly": ("ag_claude_week", 10080),
}
MINIMAX_ENDPOINTS = {"cn": "https://www.minimax.cn/v1/token_plan/remains",
                     "global": "https://www.minimax.io/v1/token_plan/remains"}


def _empty_ag(reason):
    return {key: _entry(reason) for key, _ in AG_BUCKETS.values()}


def _empty_mm(reason):
    return {key: _entry(reason) for key in ("minimax_5h", "minimax_week")}


def _fraction(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def _agy_path():
    filename = "agy.exe" if os.name == "nt" else "agy"
    root = Path(__file__).resolve().parents[1]
    candidates = [root / "tools" / "antigravity" / filename]
    if getattr(sys, "frozen", False):
        program = Path(sys.executable).resolve().parent
        candidates = [program / "tools" / "antigravity" / filename,
                      program.parent / "tools" / "antigravity" / filename] + candidates
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "agy" / "bin" / filename)
    return next((str(p) for p in candidates if p.is_file()), None) or shutil.which(filename)


def _cli(args, cwd, timeout, env=None):
    return subprocess.run(args, cwd=cwd, env=env, timeout=timeout, check=False,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=HIDDEN)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _ag_period(window, bucket_id):
    if not window:
        return AG_BUCKETS.get(bucket_id, (None, None))[1]
    unit = window.lower()
    if unit in ("daily", "weekly"):
        return 1440 if unit == "daily" else 10080
    match = re.fullmatch(r"([1-9]\d{0,4})\s*(m|h|d|w)", unit)
    if match:
        return int(match[1]) * {"m": 1, "h": 60, "d": 1440, "w": 10080}[match[2]]
    return None


def _agy_windows(report, sampled):
    windows = _empty_ag(NO_WINDOW)
    command = report.get("command")
    if (report.get("status") != "SUCCESS" or not isinstance(command, dict)
            or command.get("name") != "usage" or not isinstance(command.get("data"), dict)):
        return _empty_ag("Antigravity 未返回额度报告")
    groups = command["data"].get("groups")
    periods = {}
    seen = set()
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict) or group.get("disabled") or not isinstance(group.get("buckets"), list):
            continue
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict) or bucket.get("disabled"):
                continue
            name = _text(bucket.get("name"))
            window = _text(bucket.get("window"))
            bucket_id = _text(bucket.get("id")) or name or window
            fraction = bucket.get("remaining_fraction")
            if not bucket_id or not _fraction(fraction, 1):
                continue
            group_name = _text(group.get("name"))
            if not group_name:
                if bucket_id.startswith("gemini-"):
                    group_name = "Gemini"
                elif bucket_id.startswith("3p-"):
                    group_name = "Claude/GPT"
            minutes = _ag_period(window, bucket_id)
            group_id = _text(group.get("id")) or group_name
            identity = window_id("antigravity", group_id, bucket_id, minutes or window)
            if identity in seen:
                continue
            seen.add(identity)
            key = AG_BUCKETS.get(bucket_id, (None, None))[0]
            if not key or windows[key]["remaining"] is not None:
                key = f"ag_bucket:{identity}"
            reset = None
            timestamp = bucket.get("reset_time")
            if isinstance(timestamp, str):
                try:
                    dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                    if dt.tzinfo and dt.timestamp() > 0:
                        reset = int(dt.timestamp())
                except (ValueError, OSError, OverflowError):
                    pass
            period = period_label(minutes) or window or name or bucket_id
            windows[key] = dict(_entry("Antigravity 实时额度", round(fraction * 100, 2),
                                       minutes, reset, sampled), group=group_name, window_label=period,
                                window_id=identity)
            periods.setdefault((group_name, period), []).append((key, bucket_id, name))
    # One model group can contain several independent weekly buckets. Include
    # the bucket name (or unique ID) only where the period alone is ambiguous.
    for (_, period), siblings in periods.items():
        if len(siblings) < 2:
            continue
        names = [name for _, _, name in siblings]
        for key, bucket_id, name in siblings:
            qualifier = name if name and names.count(name) == 1 else bucket_id
            windows[key]["window_label"] = f"{period} · {qualifier}"
    return windows


def read_antigravity():
    executable = _agy_path()
    if not executable:
        return _empty_ag("未安装 Antigravity CLI")
    env = {**os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}
    try:
        with tempfile.TemporaryDirectory(prefix="deskpanel-ag-") as directory:
            version = _cli([executable, "--version"], directory, 8, env)
            match = re.fullmatch(rb"(\d+)\.(\d+)\.(\d+)", version.stdout.strip())
            if not match or version.returncode or tuple(map(int, match.groups())) < (1, 1, 11):
                return _empty_ag("需要 agy 1.1.11 或更新版本")
            reply = _cli([executable, "-p", "/usage", "--output-format", "json",
                          "--print-timeout", "25s"], directory, 30, env)
            if reply.returncode:
                message = (reply.stderr + reply.stdout).lower()
                if any(word in message for word in (b"authenticat", b"not logged",
                                                     b"sign in", b"log in", b"login")):
                    return _empty_ag("请先登录 Antigravity")
                return _empty_ag("Antigravity 额度读取失败")
            report = json.loads(reply.stdout)
            if isinstance(report, dict):
                return _agy_windows(report, int(time.time()))
    except subprocess.TimeoutExpired:
        return _empty_ag("Antigravity 额度读取超时")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return _empty_ag("Antigravity 额度读取失败")


def _minimax_windows(result, sampled):
    response = result.get("base_resp")
    if isinstance(response, dict) and response.get("status_code", 0) != 0:
        return _empty_mm("MiniMax 拒绝额度请求")
    models = result.get("model_remains")
    if not isinstance(models, list):
        return _empty_mm("未返回 Token Plan 额度")
    named = {_text(row.get("model_name")): row for row in models
             if isinstance(row, dict) and _text(row.get("model_name"))}
    # Retain the original IDs for layouts that selected the shared pool.
    shared = "general" if "general" in named else "MiniMax-M*"
    windows = _empty_mm("套餐未返回通用额度")
    for name, row in named.items():
        excluded = all(row.get(f"current_{slot}_status") == 3 and row.get(f"current_{slot}_total_count") == 0
                       for slot in ("interval", "weekly"))
        group_windows = []
        for slot, legacy in (("interval", "minimax_5h"), ("weekly", "minimax_week")):
            key = legacy if name == shared else f"minimax_model:{name}:{slot}"
            record = _entry("当前套餐未包含此额度") if excluded else _minimax_window(row, slot, sampled)
            windows[key] = dict(record, group={"general": "通用", "video": "视频"}.get(name, name),
                                window_id=window_id("minimax", name, slot))
            if record.get("window_label"):
                group_windows.append(windows[key])
        if len(group_windows) == 2 and group_windows[0]["window_label"] == group_windows[1]["window_label"]:
            group_windows[0]["window_label"] += " · 当前窗口"
            group_windows[1]["window_label"] += " · 周窗口"
    if named and shared not in named and all(
        row["status"] == "当前套餐未包含此额度" for key, row in windows.items() if key.startswith("minimax_model:")
    ):
        windows.update(_empty_mm("当前套餐未包含此额度"))
    return windows


def _minimax_window(row, slot, sampled):
    prefix = "weekly_" if slot == "weekly" else ""
    minutes = 10080 if slot == "weekly" else None
    start, end = row.get(prefix + "start_time"), row.get(prefix + "end_time")
    reset = None
    if type(end) is int and end > 0:
        reset = end // 1000
        if type(start) is int and 0 < start < end:
            minutes = max(1, round((end-start) / 60_000))
    else:
        duration = row.get(prefix + "remains_time")
        if type(duration) is int and duration >= 0:
            reset = sampled + duration // 1000
    label = period_label(minutes) or "当前窗口"
    if row.get(f"current_{slot}_status") == 3:
        return dict(_entry("该窗口不限量", minutes=minutes, reset=reset, sampled=sampled),
                    window_label=label, display_text="不限量")
    remaining = row.get(f"current_{slot}_remaining_percent")
    if not _fraction(remaining, 100):
        return _entry(NO_WINDOW)
    boost = row.get("weekly_boost_permille")
    if slot == "weekly" and type(boost) is int and boost >= 0:
        remaining *= boost / 1000
    return dict(_entry("MiniMax 实时额度", round(remaining, 2), minutes, reset, sampled),
                window_label=label)


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _mmx_command():
    if os.name != "nt":
        binary = shutil.which("mmx")
        return [binary] if binary else None
    binary = shutil.which("mmx.exe")
    if binary:
        return [binary]
    shim = shutil.which("mmx.cmd")
    if not shim and os.environ.get("APPDATA"):
        candidate = Path(os.environ["APPDATA"]) / "npm" / "mmx.cmd"
        shim = str(candidate) if candidate.is_file() else None
    node = shutil.which("node.exe")
    if node and shim:
        script = Path(shim).parent / "node_modules" / "mmx-cli" / "dist" / "mmx.mjs"
        if script.is_file():
            return [node, str(script)]
    return None


def fetch_minimax(region, key):
    if not isinstance(region, str) or region not in MINIMAX_ENDPOINTS:
        raise ValueError("请选择订阅所在的地区")
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key):
        raise ValueError("请填写完整的套餐密钥，检查是否含有空格或换行")
    request = urllib.request.Request(MINIMAX_ENDPOINTS[region],
        headers={"Authorization": "Bearer " + key, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(_RefuseRedirect()).open(request, timeout=10) as stream:
            result = json.loads(stream.read(1_048_576))
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise ValueError("MiniMax 拒绝了此密钥，请核对订阅地区与套餐密钥") from None
        raise OSError("MiniMax 额度服务暂时无法访问，请稍后重试") from None
    except (OSError, ValueError):
        raise OSError("未能读取 MiniMax 额度，请检查网络后重试") from None
    if not isinstance(result, dict):
        raise OSError("MiniMax 返回的额度数据格式异常")
    base = result.get("base_resp")
    if isinstance(base, dict) and base.get("status_code", 0) != 0:
        raise ValueError("MiniMax 未接受额度查询，请核对套餐密钥、地区及订阅状态")
    models = result.get("model_remains")
    if not isinstance(models, list) or not any(isinstance(m, dict) and m.get("model_name") for m in models):
        raise ValueError("该账号没有返回套餐额度，请在所选地区的官方套餐页确认订阅")
    return _minimax_windows(result, int(time.time()))


def read_minimax(saved=None):
    try:
        if saved:
            return fetch_minimax(*saved)
        key = os.environ.get("MINIMAX_TOKEN_PLAN_KEY", "").strip()
        if key:
            return fetch_minimax(os.environ.get("MINIMAX_TOKEN_PLAN_REGION", "cn").lower(), key)
    except (OSError, ValueError) as error:
        return _empty_mm(str(error))
    cmd = _mmx_command()
    if not cmd:
        return _empty_mm("未连接 MiniMax Token Plan")
    try:
        reply = _cli([*cmd, "quota", "show", "--non-interactive", "--output", "json"], Path.home(), 15)
        if reply.returncode:
            return _empty_mm("请检查 mmx 登录和网络")
        result = json.loads(reply.stdout)
        if isinstance(result, dict):
            return _minimax_windows(result, int(time.time()))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return _empty_mm("MiniMax 额度读取失败")
