from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
from unittest.mock import patch

from desktop.server import page_versions
from desktop.transport import PanelLink, UnknownCommand, parse_sync, parse_display_status


class SimulatedPanel(PanelLink):
    def __init__(self, modern=True):
        super().__init__()
        self.modern = modern
        self.generation = self.count = self.page = self.rx = self.paints = 0
        self.visible_frame = self.visible_generation = self.visible_page = 0
        self.rotation = 90
        self.ready = [0, 0]
        self.writes, self.rendered, self.stored = [], [], {}
        self.surface = self.view = "waiting"
        self.values = list(range(8))
        self.conn = {"mode":"wifi", "host":"192.168.1.7"}

    def _http(self, conn, key, method, path, body=None, headers=None):
        if path == "/sync":
            if not self.modern:
                raise UnknownCommand()
            return f"SYNC/1 {self.generation} {self.count} {self.ready[0]} {self.ready[1]} 70 0 {self.page} {self.rotation}"
        if path == "/caps3":
            return "CAPS/3 PAGES 8"
        if path == "/settings":
            return f"SETTINGS 70 0 {self.page} {self.rotation}"
        if path == "/status":
            return (f"STATUS FRAMES={self.rx} VIEW={self.view} DISPLAY={self.surface} PAINTS={self.paints} "
                    f"SHOWGEN={self.visible_generation} SHOWPAGE={self.visible_page} SHOWFRAME={self.visible_frame}")
        assert path == "/frame"
        generation = int(headers["X-Panel-Generation"])
        index = int(headers["X-Panel-Page"])
        orientation = int(headers["X-Panel-Orientation"] == "L")
        count = int(headers["X-Panel-Pages"])
        if generation != self.generation or count != self.count:
            assert index == 0, "new generations must be anchored at page zero"
            self.generation, self.count, self.page = generation, count, 0
            self.ready = [0,0]
        self.rx += 1
        self.ready[orientation] |= 1 << index
        self.stored[(index, orientation)] = self.rx
        self.writes.append((index, orientation, body))
        return "OK"

    def paint(self):
        self.surface = self.view = "data"
        self.visible_generation, self.visible_page = self.generation, self.page
        self.visible_frame = self.stored[(self.page, self.rotation // 90 % 2)]
        self.paints += 1

    def step(self, generation=31, count=8, versions=None):
        def frame(page, rotation):
            self.rendered.append((page, rotation))
            return f"pixels/{page}/{rotation}/{self.values[page]}".encode()
        self.send_pages(self.conn, "paired", generation, count, 0, frame,
                        versions=self.values.copy() if versions is None else versions)


class PageSyncTests(unittest.TestCase):
    def test_direction_is_read_from_the_board_and_only_written_when_supported(self):
        class ScrollPanel(SimulatedPanel):
            direction = "1"
            applies_write = True

            def _http(self, conn, key, method, path, body=None, headers=None):
                if method == "POST" and path == "/settings":
                    self.edits.append(body)
                    fields = body.split()
                    if self.applies_write and len(fields) == 7:
                        self.direction = fields[6].decode()
                    return "OK"
                line = super()._http(conn, key, method, path, body, headers)
                if path == "/status" and self.direction is not None:
                    return f"{line} SCROLLREV={self.direction}"
                return line

        board = ScrollPanel()
        board.edits = []
        def read_settings():
            return board.send_pages(board.conn, "paired", 31, 1, 0, lambda *_: b"frame", versions=[1])[1]

        self.assertIs(read_settings()["scrollReversed"], True)
        self.assertIs(board.delivery.telemetry()["display"]["scrollReversed"], True)
        self.assertIs(board.set_display(board.conn, "paired", {"scrollReversed": False})["scrollReversed"], False)
        self.assertEqual(board.edits, [b"SETTINGS - - - - - 0\n"])
        board.close()
        self.assertIs(read_settings()["scrollReversed"], False)
        same = board.set_display(board.conn, "paired", {"interval": 0})
        self.assertIs(same["scrollReversed"], False)
        self.assertEqual(board.edits[-1], b"SETTINGS - 0 -\n")
        board.applies_write = False
        with self.assertRaisesRegex(OSError, "回读"):
            board.set_display(board.conn, "paired", {"scrollReversed": True})
        read_settings()
        board.direction = None
        with self.assertRaisesRegex(ValueError, "更新小屏固件"):
            board.set_display(board.conn, "paired", {"interval": 60, "scrollReversed": True})
        self.assertEqual(len(board.edits), 3)
        self.assertNotIn("scrollReversed", read_settings())
        self.assertNotIn("scrollReversed", board.delivery.telemetry()["display"])

    def test_usb_control_priority_defers_background_but_sends_missing_requested_page(self):
        board = SimulatedPanel()
        wifi = board.conn
        board.conn = {"mode":"usb", "port":"TEST"}
        board._begin = lambda conn: ""
        board._identify = lambda port: ""
        board._sync = lambda conn,key: parse_sync(board._http(conn,key,"GET","/sync"))
        board._display_proof = lambda conn,key: parse_display_status(board._http(conn,key,"GET","/status"))
        board._frame = lambda conn,key,payload,info: PanelLink._frame(board,wifi,key,payload,info)
        with patch("desktop.transport.time.monotonic", return_value=100.) as clock:
            board.prefer_usb_interaction(board.conn, 31)
            board.step()
            self.assertEqual([w[0] for w in board.writes], [0])
            self.assertTrue(board.defer_usb_pages(board.conn, 31))
            board.step()
            self.assertEqual(len(board.rendered), 1)
            board.delivery.requested_page = 4
            self.assertFalse(board.defer_usb_pages(board.conn, 31))
            board.step()
            self.assertEqual([w[0] for w in board.writes], [0,4])
            for elapsed in (.7, 1.4, 1.75, 1.81):
                clock.return_value = 100 + elapsed
                board.prefer_usb_interaction(board.conn, 31)
            self.assertFalse(board.defer_usb_pages(board.conn, 31))
            board.step()
            self.assertEqual(len(board.writes), 3)
            clock.return_value = 102.3
            board.prefer_usb_interaction(board.conn, 31)
            self.assertTrue(board.defer_usb_pages(board.conn, 31))
            self.assertFalse(board.defer_usb_pages(wifi, 31))
            self.assertFalse(board.defer_usb_pages(board.conn, 32))
            self.assertFalse(board.defer_usb_pages({"mode":"usb","port":"OTHER"}, 31))
            clock.return_value = 103.3
            def wake_during_render(page, rotation):
                board.prefer_usb_interaction(board.conn, 31)
                return b"new page data"
            before = board.writes.copy()
            board.send_pages(board.conn, "paired", 31, 8, 0, wake_during_render, versions=board.values)
            self.assertEqual(board.writes, before)
            clock.return_value = 104.3
            board.step()
            self.assertEqual(len(board.writes), len(before)+1)

    def test_theme_switch_requires_actual_paint_without_resending_cached_page(self):
        board = SimulatedPanel()
        for _ in range(16):
            board.step()
        board.paint()
        old_requests = len(board.writes)
        original = board._http
        physical = "dark"

        def with_theme(conn, key, method, path, *args, **kwargs):
            data = original(conn, key, method, path, *args, **kwargs)
            return data + f" THEME=light SHOWTHEME={physical}" if path == "/status" else data

        with patch.object(board, "_http", with_theme):
            _, settings = board.send_pages(board.conn, "paired", 31, 8, 0, None, versions=board.values.copy())
            self.assertEqual(settings["theme"], "light")
            self.assertFalse(board.delivery.display["current"])
            physical = "light"
            board.paint()
            board.step()
            self.assertTrue(board.delivery.display["current"])
            self.assertEqual(len(board.writes), old_requests)

    def test_one_frame_budget_visible_priority_background_fairness_and_identical_pixels(self):
        board = SimulatedPanel()
        for _ in range(16):
            board.step()
        self.assertEqual([(p,a) for p,a,_ in board.writes[:8]], [(p,1) for p in range(8)])
        self.assertEqual(board.ready, [255,255])
        self.assertEqual(len(board.rendered), 16)
        for _ in range(5):
            board.step()
        self.assertEqual((len(board.writes),len(board.rendered)), (16,16))
        board.page = 6
        for i in range(16):
            board.values[6] += 1
            if i == 0:
                board.values[3] += 1
            old = len(board.writes)
            board.step()
            self.assertLessEqual(len(board.writes)-old, 1)
        self.assertEqual(board.writes[16][:2], (6,1))
        self.assertIn((3,0), [msg[:2] for msg in board.writes[17:]])
        self.assertIn((3,1), [msg[:2] for msg in board.writes[17:]])
        versions = board.values.copy()
        versions[2] = -1
        before = len(board.writes)
        for _ in range(3):
            board.step(versions=versions)
        self.assertFalse(any(page == 2 for page,_,_ in board.writes[before:]))
        self.assertIn((2,90), board.rendered[16:])

    def test_firmware_restart_missing_slots_and_old_firmware_refresh(self):
        for modern in (True, False):
            board = SimulatedPanel(modern=modern)
            for _ in range(4):
                board.step(count=2)
            board.generation, board.count, board.ready = 0, 0, [0,0]
            if not modern:
                board.delivery.legacy_refresh -= 31
            for _ in range(4):
                board.step(count=2)
            self.assertEqual(board.ready, [3,3])
            self.assertEqual(board.writes[4][:2], (0,1))
            if modern:
                board.ready[1] &= ~2
                before = len(board.rendered)
                board.step(count=2)
                self.assertEqual(board.writes[-1][:2], (1,1))
                self.assertEqual(len(board.rendered), before)
            board.step(generation=32, count=2)
            self.assertEqual(board.writes[-1][:2], (0,1))

    def test_repeated_page_swipes_cannot_starve_cold_slots(self):
        board = SimulatedPanel()
        board.step()
        board.step()
        for n in range(60):
            board.page = n % 2
            board.values[board.page] += 1
            board.step()
        self.assertEqual(board.ready, [255,255])

    def test_ack_and_probe_do_not_claim_a_physical_paint(self):
        board = SimulatedPanel()
        board.step(count=1)
        self.assertIsNotNone(board.delivery.last_ack)
        self.assertIsNone(board.delivery.last_paint)
        self.assertFalse(board.delivery.display["current"])
        board.paint()
        board.step(count=1)
        self.assertTrue(board.delivery.display["current"])
        paint, ack = board.delivery.last_paint, board.delivery.last_ack
        board.step(count=1)
        self.assertEqual((board.delivery.last_paint,board.delivery.last_ack), (paint,ack))
        self.assertGreaterEqual(board.delivery.last_probe, ack)
        board.surface = board.view = "settings"
        board.step(count=1)
        self.assertFalse(board.delivery.display["current"])
        self.assertEqual(board.delivery.last_paint, paint)
        board.surface = board.view = "data"
        board.values[0] += 1
        board.step(count=1)
        self.assertFalse(board.delivery.display["current"])
        board.paint()
        board.step(count=1)
        self.assertTrue(board.delivery.display["current"])

    def test_stalled_data_paint_is_repaired_without_repainting_static_pages_or_drawers(self):
        board = SimulatedPanel()
        clock = [100.0]
        with patch("desktop.transport.time.monotonic", side_effect=lambda: clock[0]):
            def tick():
                clock[0] += 1
                board.step(count=1)
            tick()
            board.paint()
            for _ in range(10):
                tick()
            self.assertEqual(len(board.writes), 2)
            board.values[0] += 1
            tick()
            tick()
            pending = len(board.writes)
            for _ in range(5):
                tick()
            self.assertEqual(len(board.writes), pending+1)
            self.assertEqual(board.writes[-1][:2], (0,1))
            for _ in range(4):
                tick()
            self.assertEqual(len(board.writes), pending+1)
            board.paint()
            for _ in range(12):
                tick()
            self.assertTrue(board.delivery.display["current"])
            self.assertEqual(len(board.writes), pending+1)
            board.view = "settings"
            board.surface = "transition"
            board.values[0] += 1
            tick()
            tick()
            pending = len(board.writes)
            for _ in range(12):
                tick()
            self.assertEqual(len(board.writes), pending)

    def test_same_axis_half_turn_needs_a_real_new_paint(self):
        for supplies_angle in (True, False):
            board = SimulatedPanel()
            board.rotation = drawn = 0
            original = board._http
            def http(conn, key, method, path, *rest):
                result = original(conn, key, method, path, *rest)
                if path == "/status" and supplies_angle:
                    return result+f" SHOWROT={drawn} ROT={board.rotation} PAGE=1/1"
                return result
            board._http = http
            board.step(count=1)
            board.paint()
            board.step(count=1)
            self.assertTrue(board.delivery.display["current"])
            board.rotation = 180
            board.step(count=1)
            self.assertFalse(board.delivery.display["current"])
            if supplies_angle:
                board.paint()  # A completed redraw at the old angle still does not qualify.
                board.step(count=1)
                self.assertFalse(board.delivery.display["current"])
            drawn = board.rotation
            board.paint()
            board.step(count=1)
            self.assertTrue(board.delivery.display["current"])

    def test_versions_track_only_visible_sources_including_network_and_window_pagination(self):
        layout = {"pages":[{"type":"mixed","items":[{"metric":"network"},{"provider":"codex"}]},
                           {"type":"accounts","providers":["claude"]}]}
        metrics = {"net_up":{"value":"12"}, "net_down":{"value":"24"}}
        accounts = {"codex":{"windows":[{},{}]}, "claude":{"windows":[{},{}]}}
        now = datetime(2026, 11, 28, 12, 0)
        first = page_versions(layout,metrics,accounts,now)
        self.assertEqual(first, page_versions(layout,{**metrics,"cpu":"changed"},accounts,now))
        later = page_versions(layout,metrics,accounts,now+timedelta(seconds=8))
        self.assertNotEqual(first[0], later[0])
        self.assertEqual(first[1], later[1])
        for direction in ("net_up","net_down"):
            self.assertNotEqual(first[0], page_versions(layout,{**metrics, direction:{"value":"78"}},accounts,now)[0])

    def test_rejects_invalid_flags_or_display_proof(self):
        for line in ("SYNC/1 1 1 2 1 70 0 0 0", "SYNC/1 1 2 3 1 70 0 2 0", "SYNC/1 1 2"):
            with self.assertRaises(OSError):
                parse_sync(line)
        for line in ("STATUS FRAMES=1 PAINTS=1", "STATUS VIEW=data DISPLAY=unknown"):
            with self.assertRaises(OSError):
                parse_display_status(line)

    def test_usb_status_address_changes_without_reconnecting_or_clearing_frames(self):
        class Usb:
            port = "COM41"
            address = "-"
            count = 0
            ready = [0, 0]
            rx = 0
            def reset_input_buffer(self): pass
            def write(self, data):
                if data == b"PANEL?\n":
                    self.reply = b"PANEL/1 -\n"
                elif data == b"SYNC?\n":
                    self.reply = f"SYNC/1 42 {self.count} {self.ready[0]} {self.ready[1]} 70 0 0 0\n".encode()
                elif data == b"STATUS?\n":
                    self.reply = (b"STATUS " + b"EXTRA=x "*20 + f"FRAMES={self.rx} VIEW=data DISPLAY=data PAINTS=1 "
                                  f"SHOWGEN=42 SHOWPAGE=0 SHOWFRAME=1 IP={self.address}\n".encode())
                elif data.startswith(b"PAGE "):
                    self.orientation = int(data.split()[-1] == b"L")
                else:
                    self.rx += 1
                    self.count = self.ready[self.orientation] = 1
                    self.reply = b"OK\n"
            def read_until(self, separator, limit): return self.reply[:limit]
        board = Usb()
        link = PanelLink()
        link.serial = board
        for addr in ("-", "192.168.1.3", "192.168.1.7", "-"):
            board.address = addr
            seen, _ = link.send_pages({"mode":"usb","port":board.port}, "paired", 42, 1, 0,
                                      lambda p,r:b"frame", versions=[0])
            self.assertEqual(seen, "" if addr == "-" else addr)
        self.assertEqual(board.rx, 2)

    def test_wifi_status_over_160_bytes_reuses_authenticated_http_connection(self):
        ports = []
        class Board(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def do_GET(self):
                ports.append(self.client_address[1])
                data = (b"STATUS " + b"FILLER=x "*20 + b"FRAMES=2 VIEW=data DISPLAY=data "
                        b"PAINTS=1 SHOWGEN=31 SHOWPAGE=0 SHOWFRAME=1\n")
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def log_message(self, *_): pass
        with ThreadingHTTPServer(("127.0.0.1", 0), Board) as httpd:
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            link = PanelLink()
            conn = {"mode":"wifi", "host":f"127.0.0.1:{httpd.server_port}"}
            try:
                for key in ("paired","paired","replacement"):
                    self.assertEqual(link._display_proof(conn,key)["frame"], 1)
                self.assertEqual(ports[0], ports[1])
                self.assertNotEqual(ports[1], ports[2])
            finally:
                link.close()
                httpd.shutdown()
                worker.join()

    def test_probe_timeout_switches_on_reuse_and_only_eof_retries_immediately(self):
        requests = []
        release = threading.Event()
        drop = threading.Event()

        class Board(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def do_GET(self):
                requests.append((self.path, self.client_address[1]))
                if self.path == "/sync":
                    release.wait(6)
                    self.close_connection = True
                    return
                if drop.is_set():
                    drop.clear()
                    self.close_connection = True
                    return
                self.reply()
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.path, self.client_address[1]))
                self.reply()
            def reply(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"OK")
            def log_message(self, *_): pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Board) as httpd:
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            link = PanelLink()
            conn = {"mode":"wifi", "host":f"127.0.0.1:{httpd.server_port}"}
            try:
                for method, path, body, timeout in (("POST","/frame",b"frame",5), ("GET","/status",None,2),
                                                    ("POST","/frame",b"frame",5)):
                    self.assertEqual(link._http(conn,"paired",method,path,body), "OK")
                    self.assertEqual(link.http_client.sock.gettimeout(), timeout)
                    self.assertEqual(link.http_client.timeout, timeout)
                self.assertEqual(len({port for _,port in requests}), 1)
                drop.set()
                self.assertEqual(link._http(conn,"paired","GET","/status"), "OK")
                self.assertEqual([p for p,_ in requests[-2:]], ["/status","/status"])
                self.assertNotEqual(requests[-2][1], requests[-1][1])
                start = time.monotonic()
                with self.assertRaises(TimeoutError):
                    link._http(conn,"paired","GET","/sync")
                self.assertLess(time.monotonic()-start, 3.75)
                self.assertEqual(sum(path == "/sync" for path,_ in requests), 1)
                self.assertIsNone(link.http_client)
            finally:
                release.set()
                link.close()
                httpd.shutdown()
                worker.join()
