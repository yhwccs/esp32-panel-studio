"""Windows login startup for the current user's Panel Studio."""

from pathlib import Path
import subprocess
import sys

try:
    import winreg
except ImportError:
    winreg = None


RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVAL = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "PanelStudio"


def launch_command(port, directory, default_directory):
    executable = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        args = [str(executable)]
    else:
        pythonw = executable.with_name("pythonw.exe")
        if not pythonw.is_file():
            return None
        args = [str(pythonw), str(Path(__file__).resolve().parents[1] / "panel_studio.py")]
    args.append("--background")
    if port != 8741:
        args.extend(["--port", str(port)])
    if directory.resolve() != default_directory.resolve():
        args.extend(["--data-dir", str(directory.resolve())])
    return subprocess.list2cmdline(args)


def _read_value(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, VALUE_NAME)[0]
    except FileNotFoundError:
        return None


def status(command):
    result = {"available": False, "enabled": False, "blockedByWindows": False, "message": ""}
    if winreg is None or not command:
        result["message"] = "请在 Windows 中运行小屏工作台以设置登录自启。"
        return result
    try:
        registered = _read_value(RUN)
        approval = _read_value(APPROVAL)
    except OSError:
        result["message"] = "Windows 未允许读取当前用户的启动项。"
        return result
    result["available"] = True
    if registered and isinstance(approval, bytes) and len(approval) >= 4 and int.from_bytes(approval[:4], "little") in (3, 7):
        result["blockedByWindows"] = True
        result["message"] = "请在 Windows「设置 → 应用 → 启动」中开启 PanelStudio。"
    elif registered == command:
        result["enabled"] = True
    elif registered:
        result["message"] = "启动项指向另一个工作台位置。启用后会改用当前程序。"
    return result


def configure(command, enabled):
    if type(enabled) is not bool:
        raise ValueError("请选择开启或关闭登录自启。")
    if winreg is None or not command:
        raise ValueError("当前工作台无法设置 Windows 登录自启。")
    if enabled:
        if len(command.encode("utf-16-le")) // 2 > 260:
            raise ValueError("Windows 启动命令过长，请将程序放在较短的路径后重试。")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
    return status(command)
