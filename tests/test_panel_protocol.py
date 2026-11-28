import http.client
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from desktop.transport import PanelLink, parse_settings, validate_display_changes


class UsbPanel:
    def __init__(self, port=None, **kwargs):
        self.port = port
        self.reply = b""
        self.commands = []
        self.frames = []
        self.awaiting_frame = False
        self.legacy = False
        self.eight_pages = False
        self.display = [50, 10, 0]

    def open(self): pass
    def close(self): pass
    def reset_input_buffer(self): self.reply = b""

    def write(self, message):
        if self.awaiting_frame:
            self.frames.append(message)
            self.reply = b"OK\n"
            self.awaiting_frame = False
            return
        self.commands.append(message)
        if message == b"PANEL?\n":
            self.reply = b"PANEL/1 -\n"
        elif message == b"CAPS? 3\n":
            self.reply = b"CAPS/3 PAGES 8\n" if self.eight_pages else b"ERR COMMAND\n"
        elif message == b"CAPS?\n":
            self.reply = b"ERR COMMAND\n" if self.legacy else b"CAPS/2 PAGES\n"
        elif message.startswith((b"FRAME ", b"PAGE ")):
            self.awaiting_frame = True
        elif message == b"SETTINGS?\n":
            b, i, r = self.display
            self.reply = f"SETTINGS {b} {i} 1 {r}\n".encode()
        elif message.startswith(b"SETTINGS "):
            for n, v in enumerate(message.split()[1:]):
                if v != b"-":
                    self.display[n] = int(v)
            self.reply = b"OK\n"

    def read_until(self, *_):
        value, self.reply = self.reply, b""
        return value


def make_frame(index, rotation):
    return f"{index}/{rotation}".encode()


class ProtocolTests(unittest.TestCase):
    def test_native_mouse_cdc_opens_with_dtr_and_confirms_serial_identity(self):
        from types import SimpleNamespace
        class NativePanel(UsbPanel):
            def open(self):
                self.open_lines = self.dtr, self.rts

            def write(self, message):
                if message == b"STATUS?\n":
                    self.reply = (f"STATUS ID={self.board_id} FRAMES=0 PAINTS=0 SHOWGEN=0 SHOWPAGE=0 "
                                  "SHOWFRAME=0 VIEW=waiting DISPLAY=waiting\n").encode()
                else:
                    super().write(message)

        panel = NativePanel()
        panel.board_id = "02000000d00d"
        info = SimpleNamespace(device="COM9", vid=0x303a, pid=2, serial_number="PANEL"+panel.board_id.upper())
        with patch("desktop.transport.list_ports.comports", return_value=[info]), \
                patch("desktop.transport.serial.Serial", return_value=panel):
            link = PanelLink()
            self.assertEqual(link.probe_panel("COM9")["deviceId"], panel.board_id)
            self.assertEqual(panel.open_lines, (True, False))
            info.serial_number = "PANEL0123456789AB"
            with self.assertRaises(OSError):
                link.probe_panel("COM9")
            info.pid = 0x1001
            self.assertEqual(link.probe_panel("COM9")["deviceId"], panel.board_id)
            self.assertEqual(panel.open_lines, (False, False))

    def test_touch_trace_reports_complete_contacts_only(self):
        class TouchPanel(UsbPanel):
            def write(self, message):
                if message == b"TOUCH?\n":
                    self.lines = [b"TOUCH/1 1 34 0 0\n", b"T 2 62 90 1 2 184 4 185 25 0 1 0 21 6 4 5 0 1 0 80 3 0 4 1\n"]
                elif message == b"KEYS?\n":
                    self.lines = [self.key_reply]
                else:
                    super().write(message)

            def read_until(self, *args):
                if getattr(self, "lines", []):
                    return self.lines.pop(0)
                return super().read_until(*args)

        panel = TouchPanel()
        with patch("desktop.transport.serial.Serial", return_value=panel):
            trace = PanelLink().touch_trace("COM8")
            self.assertNotIn("keys", trace)
            panel.key_reply = b"KEYS PWR=0 CANCEL=2 PAGE=1\n"
            self.assertEqual(PanelLink().touch_trace("COM8", True)["keys"], {"PWR": 0, "CANCEL": 2, "PAGE": 1})
            panel.key_reply = b"ERR COMMAND\n"
            self.assertNotIn("keys", PanelLink().touch_trace("COM8", True))
            self.assertEqual(trace["interrupts"], 34)
            self.assertEqual(trace["contacts"][0]["maxDy"], 21)
            self.assertEqual(trace["contacts"][0]["flick"], 1)

    def test_incomplete_usb_frame_is_reidentified_and_resent_once(self):
        class DroppedFrame(UsbPanel):
            def write(self, message):
                payload = self.awaiting_frame
                super().write(message)
                if payload and len(self.frames) == 1:
                    self.reply = b"ERR TIMEOUT\n"

        board = DroppedFrame()
        with patch("desktop.transport.serial.Serial", return_value=board):
            PanelLink().send({"mode": "usb", "port": "COM8"}, b"image", "")
        self.assertEqual(board.frames, [b"image", b"image"])
        self.assertEqual(board.commands.count(b"PANEL?\n"), 2)

    def test_usb_pages_settings_and_legacy(self):
        conn = {"mode":"usb", "port":"COM8"}
        board = UsbPanel()
        with patch("desktop.transport.serial.Serial", return_value=board):
            link = PanelLink()
            ip, settings = link.send_pages(conn, "key", 42, 2, 1, make_frame)
            self.assertEqual(ip, "")
            self.assertEqual(settings, dict(brightness=50, interval=10, page=1, rotation=0))
            self.assertEqual(board.frames, [b"0/0", b"0/90", b"1/0", b"1/90"])
            self.assertEqual([s for s in board.commands if s.startswith(b"PAGE ")],
                             [b"PAGE 42 0 2 3 P\n", b"PAGE 42 0 2 4 L\n",
                              b"PAGE 42 1 2 3 P\n", b"PAGE 42 1 2 4 L\n"])
            self.assertEqual(link.set_display(conn, "key", {"interval":0, "rotation":270}),
                             dict(brightness=50, interval=0, page=1, rotation=270))
            self.assertIn(b"SETTINGS - 0 270\n", board.commands)
            with self.assertRaisesRegex(ValueError, "最多支持 3 页"):
                link.send_pages(conn, "key", 43, 8, 0, make_frame)
            board.eight_pages = True
            link.send_pages(conn, "key", 43, 8, 0, make_frame)
            self.assertEqual(board.frames[-2:], [b"7/0", b"7/90"])
            board.eight_pages = False
            board.legacy = True
            self.assertEqual(link.send_pages(conn, "key", 43, 2, 3, make_frame), ("", None))
            self.assertEqual(board.frames[-1], b"1/0")
            self.assertIn(b"FRAME 3\n", board.commands)
            with self.assertRaises(ValueError):
                link.set_display(conn, "key", {"rotation":90})

    def test_scroll_direction_confirmed_on_the_selected_usb_panel(self):
        class ScrollPanel(UsbPanel):
            direction = 1
            speed = 3

            def write(self, message):
                if message == b"STATUS?\n":
                    self.reply = (f"STATUS ID=001122aabb01 FRAMES=0 PAINTS=0 SHOWGEN=0 SHOWPAGE=0 "
                                  f"SHOWFRAME=0 VIEW=mouse DISPLAY=mouse SCROLLREV={self.direction} "
                                  f"MOUSESPEED={self.speed}\n").encode()
                elif message.startswith(b"SETTINGS "):
                    self.commands.append(message)
                    _, _, _, _, _, speed, direction = message.split()
                    if speed != b"-":
                        self.speed = int(speed)
                    self.direction = int(direction)
                    self.reply = b"OK\n"
                else:
                    super().write(message)

        board = ScrollPanel()
        conn = {"mode": "usb", "port": "COM41", "deviceId": "001122aabb01"}
        with patch("desktop.transport.list_ports.comports", return_value=[]), \
                patch("desktop.transport.serial.Serial", return_value=board):
            link = PanelLink()
            first = link.set_display(conn, "key", {"scrollReversed": False})
            self.assertEqual(first, dict(brightness=50, interval=10, rotation=0, page=1,
                                         mouseSpeed=3, scrollReversed=False))
            second = link.set_display(conn, "key", {"mouseSpeed": 5, "scrollReversed": True})
            self.assertIs(second["scrollReversed"], True)
            self.assertEqual(second["mouseSpeed"], 5)
            with self.assertRaisesRegex(OSError, "另一块小屏"):
                link.set_display({**conn, "deviceId": "001122aabb02"}, "key", {"scrollReversed": False})
        writes = [cmd for cmd in board.commands if cmd.startswith(b"SETTINGS ")]
        self.assertEqual(writes, [b"SETTINGS - - - - - 0\n", b"SETTINGS - - - - 5 1\n"])

    def test_settings_validation(self):
        for request in ({}, {"rotation": 45}, {"interval": True}, {"interval":61}, {"interval":-1}, {"brightness": 9}, {"rotation":"90"}, {"page":0}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                validate_display_changes(request)
        self.assertEqual(parse_settings("SETTINGS 50 10 7 90")["page"], 7)
        for seconds in range(61):
            self.assertEqual(parse_settings(f"SETTINGS 50 {seconds} 7 90")["interval"], seconds)
        for line in ("SETTINGS 50 10 1", "SETTINGS 4 10 0 0", "SETTINGS 50 10 8 0", "SETTINGS 50 10 0 45"):
            with self.subTest(line=line), self.assertRaises((ValueError, OSError)):
                parse_settings(line)

    def test_wifi_portrait_landscape_and_partial_write(self):
        frames, edits = [], []

        class Board(BaseHTTPRequestHandler):
            def respond(self, text):
                self.send_response(200 if self.headers.get("X-Panel-Key") == "paired" else 403)
                self.end_headers()
                self.wfile.write(text)

            def do_GET(self):
                if self.path == "/caps3":
                    if self.server.supports_v3:
                        self.respond(b"CAPS/3 PAGES 8\n")
                    else:
                        self.send_error(404)
                elif self.path == "/caps":
                    self.respond(b"CAPS/2 PAGES\n")
                else:
                    self.respond(b"SETTINGS 90 10 0 0\n" if edits else b"SETTINGS 50 10 0 0\n")

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/frame":
                    frames.append((self.headers["X-Panel-Generation"],self.headers["X-Panel-Page"],
                                   self.headers["X-Panel-Pages"],self.headers["X-Panel-Orientation"],body))
                elif self.path == "/settings":
                    edits.append(body)
                self.respond(b"OK\n")

            def log_message(self, *_): pass

        with HTTPServer(("127.0.0.1", 0), Board) as httpd:
            httpd.supports_v3 = False
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                conn = dict(mode="wifi", host=f"127.0.0.1:{httpd.server_port}")
                link = PanelLink()
                self.assertEqual(link.send_pages(conn, "paired", 120, 1, 0, make_frame)[1]["rotation"], 0)
                self.assertEqual(frames, [("120","0","1","P",b"0/0"), ("120","0","1","L",b"0/90")])
                self.assertEqual(link.set_display(conn, "paired", {"brightness":90})["brightness"], 90)
                self.assertEqual(edits, [b"SETTINGS 90 - -\n"])
                httpd.supports_v3 = True
                link.send_pages(conn, "paired", 121, 8, 0, make_frame)
                self.assertEqual(frames[-1], ("121","7","8","L",b"7/90"))
                with self.assertRaises(OSError):
                    link.set_display(conn, "wrong", {"interval":0})
            finally:
                httpd.shutdown()
                worker.join()
