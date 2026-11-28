"""Rate-limit windows reported by Codex and the optional Claude Code status line."""

import argparse
import base64
import json
import os
from pathlib import Path
import queue
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time

if __package__:
    from .accounts import window_id
else:  # The installed Claude status line invokes this file directly.
    from accounts import window_id


NO_WINDOW = "账号未提供此窗口"
CLAUDE_WAIT = "等待 Claude 状态栏"
CLAUDE_MAX_AGE = 300
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _entry(status, remaining=None, minutes=None, reset=None, sampled=None):
    return dict(remaining=remaining, window_minutes=minutes, resets_at=reset,
                sampled_at=sampled, status=status)


def _positive_int(value):
    return value if type(value) is int and value > 0 else None


def _window(used, minutes, reset, sampled, status):
    if type(used) not in (int, float) or not 0 <= used <= 100:
        return _entry(NO_WINDOW)
    return _entry(status, round(100 - used, 2), _positive_int(minutes),
                  _positive_int(reset), sampled)


def _empty(provider, message):
    return {f"{provider}_{slot}": _entry(message) for slot in ("primary", "secondary")}


def _codex_windows(result, sampled):
    by_id = result.get("rateLimitsByLimitId")
    bucket = by_id.get("codex") if isinstance(by_id, dict) else None
    if not isinstance(bucket, dict):
        bucket = result.get("rateLimits")
    if not isinstance(bucket, dict):
        return _empty("codex", NO_WINDOW)
    data = {}

    def add_pool(pool, prefix, group, identity):
        windows = {}
        for slot in ("primary", "secondary"):
            window = pool.get(slot)
            window = window if isinstance(window, dict) else {}
            row = _window(window.get("usedPercent"), window.get("windowDurationMins"),
                          window.get("resetsAt"), sampled, "实时额度")
            row["group"] = group
            windows[slot] = row
        durations = [row["window_minutes"] for row in windows.values()]
        for slot, row in windows.items():
            minutes = row["window_minutes"]
            # The same weekly limit can move between primary and secondary after a plan change.
            period = f"{minutes}m" if minutes and durations.count(minutes) == 1 else slot
            row["window_id"] = window_id("codex", *identity, period)
            data[f"{prefix}_{slot}"] = row

    add_pool(bucket, "codex", "", ("main",))
    plan = bucket.get("planType")
    if not plan and isinstance(result.get("rateLimits"), dict):
        plan = result["rateLimits"].get("planType")
    if isinstance(plan, str) and plan.isascii() and plan.replace("_", "").isalnum() and len(plan) <= 32:
        data["codex_primary"]["plan"] = {"plus": "Plus", "pro": "Pro", "free": "Free"}.get(plan, plan)
    if isinstance(by_id, dict):
        for pool_id, pool in by_id.items():
            if not isinstance(pool, dict) or pool_id in ("codex", bucket.get("limitId")) or pool == bucket:
                continue
            add_pool(pool, f"codex_pool_{pool_id}", str(pool.get("limitName") or pool_id)[:48], ("pool", pool_id))
    return data


def _codex_executable():
    override = os.environ.get("DESKPANEL_CODEX")
    if override:
        return override if Path(override).is_file() else None
    if os.name != "nt":
        return shutil.which("codex")
    binary = shutil.which("codex.exe")
    if binary:
        return binary
    # npm shims forward through cmd and Node. Launch the actual CLI when present.
    shim = shutil.which("codex.cmd")
    if shim:
        package = Path(shim).parent / "node_modules" / "@openai" / "codex"
        for arch in ("x86_64", "aarch64"):
            relative = f"vendor/{arch}-pc-windows-msvc/codex/codex.exe"
            tag = "x64" if arch == "x86_64" else "arm64"
            for candidate in (package / relative, package / "node_modules" / "@openai"
                              / f"codex-win32-{tag}" / relative):
                if candidate.is_file():
                    return str(candidate)
    # A normal desktop launch may not inherit the Codex app's own PATH.
    command = ("(Get-AppxPackage -Name OpenAI.Codex | "
               "Select-Object -First 1 -ExpandProperty InstallLocation)")
    try:
        found = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
            "-Command", "[Console]::OutputEncoding=[Text.UTF8Encoding]::new();" + command],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
            creationflags=HIDDEN, check=False)
        location = found.stdout.decode("utf-8-sig").strip()
        if location:
            candidate = Path(location) / "app" / "resources" / "codex.exe"
            if candidate.is_file():
                return str(candidate)
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass
    return None


class _RpcFailure(Exception):
    pass


def _failure_message(error):
    # RPC errors may contain account identifiers, URLs or response bodies.
    msg = str(error.get("message", "")).lower() if isinstance(error, dict) else ""
    if any(word in msg for word in ("unauthorized", "not authenticated", "not logged",
                                     "401", "authentication required", "requires chatgpt")):
        return "请使用 ChatGPT 账号登录 Codex"
    if "method not found" in msg:
        return "请更新 Codex 客户端"
    if "403" in msg:
        return "额度服务拒绝访问"
    return "Codex 额度暂不可用"


def _rpc_rate_limits(executable):
    process = subprocess.Popen([executable, "-s", "read-only", "-a", "never", "app-server"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        encoding="utf-8", errors="replace", creationflags=HIDDEN, cwd=Path.home())
    incoming = queue.Queue()

    def read_replies():
        try:
            for line in process.stdout:
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if isinstance(reply, dict) and "id" in reply:
                    incoming.put(reply)
        finally:
            incoming.put(None)

    def send(message):
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()

    deadline = time.monotonic() + 20

    def wait_for(request_id):
        while True:
            try:
                reply = incoming.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise _RpcFailure("Codex 额度读取超时") from None
            if reply is None:
                raise _RpcFailure("Codex 额度服务已关闭")
            if reply.get("id") == request_id and "method" not in reply:
                result = reply.get("result")
                if not isinstance(result, dict):
                    raise _RpcFailure(_failure_message(reply.get("error")))
                return result

    reader = threading.Thread(target=read_replies, daemon=True)
    reader.start()
    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {
            "name": "desktop_panel", "title": "Desktop Panel", "version": "1.0"}}})
        wait_for(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "account/rateLimits/read"})
        return wait_for(2)
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        reader.join(timeout=1)
        process.stdout.close()


def _read_codex():
    executable = _codex_executable()
    if not executable:
        return _empty("codex", "未找到 Codex 客户端")
    try:
        result = _rpc_rate_limits(executable)
        return _codex_windows(result, int(time.time()))
    except _RpcFailure as error:
        return _empty("codex", str(error))
    except (OSError, subprocess.SubprocessError):
        return _empty("codex", "Codex 客户端启动或通信失败")


def _claude_cache():
    root = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    return (Path(root) if root else Path.home() / ".cache") / "DeskPanel" / "claude-quota.json"


def _capture_claude(payload, path, sampled):
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    limits = limits if isinstance(limits, dict) else {}
    snapshot = {"sampled_at": sampled, "windows": {}}
    for name in ("five_hour", "seven_day"):
        window = limits.get(name)
        if isinstance(window, dict):
            used = window.get("used_percentage")
            if type(used) in (int, float) and 0 <= used <= 100:
                snapshot["windows"][name] = {
                    "used_percentage": used, "resets_at": _positive_int(window.get("resets_at"))}
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix="quota-", suffix=".tmp", delete=False) as temporary:
            scratch = Path(temporary.name)
            json.dump(snapshot, temporary, allow_nan=False)
        os.replace(scratch, path)
    finally:
        if scratch:
            scratch.unlink(missing_ok=True)
    return snapshot


def _claude_windows(snapshot, now):
    sampled = _positive_int(snapshot.get("sampled_at"))
    windows = snapshot.get("windows")
    if not sampled or not isinstance(windows, dict):
        return _empty("claude", CLAUDE_WAIT)
    if not 0 <= now - sampled <= CLAUDE_MAX_AGE:
        return _empty("claude", "等待 Claude 更新额度")
    data = {}
    for slot, name, mins in (("primary", "five_hour", 300), ("secondary", "seven_day", 10080)):
        window = windows.get(name)
        window = window if isinstance(window, dict) else {}
        reset = _positive_int(window.get("resets_at"))
        if reset and reset <= now:
            entry = _entry("等待 Claude 刷新窗口")
        else:
            entry = _window(window.get("used_percentage"), mins, reset, sampled, "Claude 状态栏")
        data[f"claude_{slot}"] = entry
    return data


def _read_claude():
    try:
        with _claude_cache().open(encoding="utf-8") as stream:
            snapshot = json.loads(stream.read(16384))
        if isinstance(snapshot, dict):
            return _claude_windows(snapshot, int(time.time()))
    except (OSError, ValueError):
        pass
    return _empty("claude", CLAUDE_WAIT)


def read_quotas():
    """Call on a worker thread every 1–3 minutes. Missing metrics have remaining=None."""
    return {**_read_codex(), **_read_claude()}


def _pipe(stream_name):
    stream = getattr(sys, stream_name)
    if stream is not None:
        return stream.buffer
    # A windowed Windows executable can still receive redirected handles from Claude.
    if os.name != "nt":
        raise OSError("Missing standard stream")
    import ctypes
    import msvcrt
    get_handle = ctypes.windll.kernel32.GetStdHandle
    get_handle.argtypes = [ctypes.c_ulong]
    get_handle.restype = ctypes.c_void_p
    reading = stream_name == "stdin"
    handle = get_handle(-10 if reading else -11)
    if handle in (None, 0, ctypes.c_void_p(-1).value):
        raise OSError("Missing redirected standard handle")
    flags = os.O_BINARY | (os.O_RDONLY if reading else os.O_WRONLY)
    return os.fdopen(msvcrt.open_osfhandle(handle, flags), "rb" if reading else "wb")


def _statusline(tap):
    raw = _pipe("stdin").read()
    windows = {}
    try:
        now = int(time.time())
        snapshot = _capture_claude(json.loads(raw), _claude_cache(), now)
        windows = _claude_windows(snapshot, now)
    except (OSError, ValueError):
        pass
    if not tap:
        parts = [f"{label} {w['remaining']:g}%" for key, label in
                 (("claude_primary", "5h"), ("claude_secondary", "7d"))
                 if (w := windows.get(key)) and w["remaining"] is not None]
        raw = ("Claude " + (" / ".join(parts) + " left" if parts else "Code") + "\n").encode()
    out = _pipe("stdout")
    out.write(raw)
    out.flush()


def claude_command(action="claude-statusline"):
    if action not in ("claude-tap", "claude-statusline"):
        raise ValueError("Unsupported status line action")
    exe = Path(sys.executable).as_posix()
    if getattr(sys, "frozen", False):
        arguments = [exe, "--" + action]
    else:
        arguments = [exe, Path(__file__).resolve().as_posix(), action]
    if os.name == "nt":
        # Both Git Bash and PowerShell accept this fixed outer launcher. Keep paths
        # with characters expanded by those two shells out of the quoted command.
        def literal(value):
            if any(char in value for char in ('$', '`', '"', '\n', '\r', '!')):
                data = base64.b64encode(value.encode()).decode()
                return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{data}')))"
            return "'" + value.replace("'", "''") + "'"
        args = " ".join(map(literal, arguments))
        return f'powershell.exe -NoProfile -NonInteractive -Command "& {args}"'
    return shlex.join(arguments)


def claude_cli(action):
    if action == "claude-settings":
        example = {"statusLine": {"type": "command", "command": claude_command()}}
        out = _pipe("stdout")
        out.write((json.dumps(example, ensure_ascii=False, indent=2) + "\n").encode())
        out.flush()
    elif action in ("claude-statusline", "claude-tap"):
        _statusline(tap=action == "claude-tap")
    else:
        raise ValueError("Unsupported Claude action")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("read", "claude-statusline", "claude-tap",
                                           "claude-settings"))
    args = parser.parse_args()
    if args.action == "read":
        print(json.dumps(read_quotas(), ensure_ascii=False, indent=2))
    else:
        claude_cli(args.action)
