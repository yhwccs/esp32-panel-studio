import os
from pathlib import Path
import sys

from desktop.server import main

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        if os.name != "nt" or sys.stderr is not None:
            raise
        # A windowless EXE needs somewhere visible to report launch failures.
        directory = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PanelStudio"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "startup-error.txt").write_text(str(exc), encoding="utf-8")
        except OSError:
            pass
        if "--background" not in sys.argv and not any(arg.startswith("--claude-") for arg in sys.argv):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "小屏工作台启动失败", 0x10)
        raise SystemExit(1)
