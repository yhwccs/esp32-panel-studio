from datetime import datetime
import os
import time

import psutil


LABELS = {
    "cpu": "处理器", "ram": "内存", "disk": "系统盘", "network": "上下行网速",
    "net_down": "下载速度", "net_up": "上传速度", "clock": "时钟",
    "codex_primary": "Codex 主窗口", "codex_secondary": "Codex 次窗口",
    "claude_primary": "Claude Code · 5 小时", "claude_secondary": "Claude Code · 7 天",
    "ag_gemini_5h": "Antigravity Gemini · 5 小时", "ag_gemini_week": "Antigravity Gemini · 7 天",
    "ag_claude_5h": "Antigravity Claude/GPT · 5 小时", "ag_claude_week": "Antigravity Claude/GPT · 7 天",
    "minimax_5h": "MiniMax · 当前窗口", "minimax_week": "MiniMax · 周窗口",
    "deepseek_cny_total_balance": "DeepSeek · 人民币余额", "deepseek_usd_total_balance": "DeepSeek · 美元余额",
}


def metric(key, value="—", percent=None, detail="正在读取"):
    return {"label": LABELS[key], "value": value, "percent": percent, "detail": detail}


def speed(n):
    for suffix in ("B/s", "KB/s", "MB/s", "GB/s"):
        if n < 1024 or suffix == "GB/s":
            return f"{n:.0f} {suffix}" if n >= 100 or suffix == "B/s" else f"{n:.1f} {suffix}"
        n /= 1024


class Machine:
    def __init__(self):
        self.net = None
        self.time = time.monotonic()
        psutil.cpu_percent()

    def sample(self):
        cpu = psutil.cpu_percent()
        ram = psutil.virtual_memory()
        disk_root = os.environ.get("SystemDrive", "C:") + "/" if os.name == "nt" else "/"
        disk = psutil.disk_usage(disk_root)
        now = datetime.now()
        metrics = {
            "cpu": metric("cpu", f"{cpu:.0f}%", cpu, f"{psutil.cpu_count()} 个逻辑处理器 · 总占用"),
            "ram": metric("ram", f"{ram.percent:.0f}%", ram.percent, f"可用 {ram.available/2**30:.1f} / 总计 {ram.total/2**30:.1f} GiB"),
            "disk": metric("disk", f"{disk.percent:.0f}%", disk.percent, f"{disk_root} 可用 {disk.free/2**30:.0f} / 总计 {disk.total/2**30:.0f} GiB"),
            "clock": metric("clock", now.strftime("%H:%M:%S"), None, now.strftime("%Y 年 %m 月 %d 日")),
        }
        current = psutil.net_io_counters()
        instant = time.monotonic()
        for key, attr in (("net_down", "bytes_recv"), ("net_up", "bytes_sent")):
            if self.net and current:
                rate = max(0, getattr(current, attr) - getattr(self.net, attr)) / max(0.01, instant - self.time)
                metrics[key] = metric(key, speed(rate), None, "本机网络接口合计")
            else:
                metrics[key] = metric(key, detail="等待第二次网络采样")
        metrics["network"] = metric("network", f"↑ {metrics['net_up']['value']}  ↓ {metrics['net_down']['value']}",
                                    detail=metrics["net_down"]["detail"])
        self.time, self.net = instant, current
        return metrics


def quota_metric(key, reading):
    pct = reading.get("remaining")
    if pct is None:
        return metric(key, value=reading.get("display_text") or "—", detail=reading.get("status") or "暂无窗口数据")
    window = reading.get("window_minutes")
    parts = ["剩余"]
    if window:
        span = f"{window // 1440} 天" if window % 1440 == 0 else (f"{window // 60} 小时" if window % 60 == 0 else f"{window} 分钟")
        parts[0] = f"{span}窗口剩余"
    if reading.get("resets_at"):
        try:
            reset = datetime.fromtimestamp(reading["resets_at"])
            parts.append(reset.strftime("%m-%d %H:%M 重置"))
        except (ValueError, OSError, OverflowError):
            pass
    return metric(key, f"{pct:g}%", pct, " · ".join(parts))
