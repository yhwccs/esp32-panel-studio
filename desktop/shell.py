"""One workbench window and its Windows notification-area icon."""

from pathlib import Path
import threading


class NativeShell:
    def __init__(self, url, directory, background, stop_service, tray_status=None):
        from .native_webview import WebViewHost

        self.icon_path = Path(__file__).parent / "static" / "panel.ico"
        self.window = WebViewHost(url, directory, background, self.icon_path)
        self.stop_service = stop_service
        self.tray_status = tray_status
        self.exiting = threading.Event()

    def show(self):
        if not self.exiting.is_set():
            self.window.show()

    def close(self):
        self.exiting.set()
        self.window.close()

    def _tray(self):
        import pystray
        from PIL import Image

        with Image.open(self.icon_path) as file:
            image = file.convert("RGBA")
        menu = pystray.Menu(
            pystray.MenuItem("打开小屏工作台", self.show, default=True),
            pystray.MenuItem("退出工作台", self.close),
        )
        return pystray.Icon("PanelStudio", image, "小屏工作台", menu)

    def _follow_connection(self, icon):
        from PIL import ImageDraw

        online = icon.icon
        offline = online.copy()
        size = min(offline.size)
        draw = ImageDraw.Draw(offline)

        def scaled(points):
            return tuple(round(n * (size - 1)) for n in points)

        draw.ellipse(scaled((.43, .43, 1, 1)), fill="#a82631", outline="white", width=max(1, round(size * .035)))
        width = max(1, round(size * .058))
        draw.line(scaled((.61, .61, .83, .83)), fill="white", width=width)
        draw.line(scaled((.83, .61, .61, .83)), fill="white", width=width)
        while not self.exiting.is_set():
            title, disconnected = self.tray_status()
            image = offline if disconnected else online
            if icon.icon is not image:
                icon.icon = image
            if icon.title != title:
                icon.title = title
            self.exiting.wait(1)

    def run(self):
        tray = None
        tray_thread = None
        try:
            if self.exiting.is_set():
                return
            tray = self._tray()

            def tray_ready(icon):
                if self.exiting.is_set():
                    icon.stop()
                else:
                    icon.visible = True
                    # pystray runs setup on a worker, independent of its Win32
                    # message loop and of the WebView2 owner thread.
                    if self.tray_status:
                        self._follow_connection(icon)

            # Windows gives the tray its own message loop. The WebView2 STA stays
            # on the main thread, including during calls from the tray or HTTP.
            tray_thread = threading.Thread(target=tray.run, args=(tray_ready,), name="panel-tray", daemon=True)
            tray_thread.start()
            self.window.run()
        finally:
            self.exiting.set()
            try:
                if tray is not None:
                    tray.stop()
                if tray_thread is not None and tray_thread.is_alive():
                    tray_thread.join(timeout=3)
            finally:
                self.stop_service()
