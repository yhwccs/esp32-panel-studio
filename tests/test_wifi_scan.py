import itertools
import unittest
from unittest.mock import patch

from desktop.transport import PanelLink


def access_point(name, rssi, secure):
    return f"AP {name.encode().hex()} {rssi} {int(secure)}\n".encode("ascii")


class ScanPanel:
    def __init__(self, replies, retry_replies=None):
        self.port = None
        self.replies = replies
        self.retry_replies = retry_replies
        self.pending = []
        self.commands = []
        self.closed = False
        self.frame = False
        self.write_timeout = 5

    def open(self):
        self.closed = False

    def close(self):
        self.closed = True

    def reset_input_buffer(self):
        self.pending.clear()

    def write(self, data):
        self.commands.append(data)
        if self.frame:
            self.frame = False
            self.pending.append(b"OK\n")
        elif data == b"PANEL?\n":
            self.pending.append(b"PANEL/1 -\n")
        elif data == b"SCAN?\n":
            self.pending.extend(self.replies)
            if self.retry_replies is not None:
                self.replies = self.retry_replies
        elif data.startswith(b"FRAME "):
            self.frame = True

    def read_until(self, *args):
        return self.pending.pop(0) if self.pending else b""

    @property
    def in_waiting(self):
        return len(self.pending[0]) if self.pending else 0

    def read(self, size):
        if not self.pending:
            return b""
        packet = self.pending.pop(0)
        if len(packet) > size:
            self.pending.insert(0, packet[size:])
        return packet[:size]


class TestWifiScan(unittest.TestCase):
    def setUp(self):
        # COM names in these serial fixtures must not inspect devices plugged
        # into the machine running the tests.
        inventory = patch("desktop.transport.list_ports.comports", return_value=[])
        inventory.start()
        self.addCleanup(inventory.stop)

    def test_unicode_dedup_strongest_and_usable_names_only(self):
        strongest = "中文测试 网络"
        long_name = "x"*32
        rows = [access_point(strongest, -67, False), access_point("test B", -49, False),
                access_point(strongest, -33, True), access_point(long_name, -80, True),
                access_point(" ", -28, True), access_point("", -29, True),
                access_point("a\x00b", -30, True), access_point("x"*33, -32, True),
                b"AP ff -31 1\n", b"AP 1g -30 0\n"]
        panel = ScanPanel([f"SCAN {len(rows)}\n".encode(), *rows])
        link = PanelLink()
        with patch("desktop.transport.serial.Serial", return_value=panel):
            result = link.scan_wifi("com8")
        self.assertEqual(result, [
            {"ssid": strongest, "rssi": -33, "secure": True},
            {"ssid": "test B", "rssi": -49, "secure": False},
            {"ssid": long_name, "rssi": -80, "secure": True}])
        self.assertEqual(panel.commands[:2], [b"PANEL?\n", b"SCAN?\n"])
        self.assertEqual(panel.port, "COM8")
        self.assertTrue(panel.closed)
        self.assertIsNone(link.serial)

    def test_keeps_streaming_on_same_port_and_other_port(self):
        active, other = ScanPanel([b"SCAN 0\n"]), ScanPanel([b"SCAN 0\n"])
        conn = {"mode": "usb", "port": "COM8"}
        with patch("desktop.transport.serial.Serial", side_effect=[active, other]):
            link = PanelLink()
            link.send(conn, b"first", "unused")
            self.assertEqual(link.scan_wifi("COM8"), [])
            self.assertEqual(link.scan_wifi("COM9"), [])
            link.send(conn, b"second", "unused")
        self.assertEqual(active.commands.count(b"SCAN?\n"), 1)
        self.assertIs(link.serial, active)
        self.assertFalse(active.closed)
        self.assertTrue(other.closed)
        self.assertEqual(active.commands[-1], b"second")

    def test_old_firmware_and_malformed_data_recover_same_port(self):
        for rows, expected in (([b"ERR COMMAND\n"], "更新固件"),
                               ([b"SCAN 33\n"], "扫描数量"),
                               ([b"SCAN bad\n"], "扫描数量"),
                               ([b"SCAN 1\n", b"AP 1234 -40 9\n"], "扫描数据")):
            old, new = ScanPanel(rows), ScanPanel([])
            conn = {"mode": "usb", "port": "COM8"}
            with self.subTest(expected=expected), patch("desktop.transport.serial.Serial", side_effect=[old, new]):
                link = PanelLink()
                link.send(conn, b"before", "unused")
                with self.assertRaisesRegex(OSError, expected):
                    link.scan_wifi("COM8")
                self.assertTrue(old.closed)
                self.assertIsNone(link.serial)
                link.send(conn, b"after", "unused")
                self.assertEqual(new.commands[-1], b"after")

    def test_incomplete_results_use_one_deadline_and_close(self):
        board = ScanPanel([b"SCAN 2\n", access_point("test only", -50, True)])
        with patch("desktop.transport.serial.Serial", return_value=board), \
             patch("desktop.transport.time.monotonic", side_effect=itertools.count(0, .25)):
            with self.assertRaisesRegex(TimeoutError, "未收完整") as caught:
                PanelLink().scan_wifi("COM4")
        self.assertNotIn("test only", str(caught.exception))
        self.assertEqual(board.commands.count(b"SCAN?\n"), 2)
        self.assertTrue(board.closed)

    def test_split_utf8_hex_and_multiple_rows_in_single_burst(self):
        ap = access_point("扫描测试", -33, True)
        diagnostic = b"STATUS private-device-data "+b"X"*121+b"\r\n"
        chunks = [diagnostic[:100], diagnostic[100:] + b"SC", b"AN 2\r\n" + ap[:6],
                  ap[6:] + access_point("test-open", -50, False)]
        panel = ScanPanel(chunks)
        with patch("desktop.transport.serial.Serial", return_value=panel):
            result = PanelLink().scan_wifi("COM4")
        self.assertEqual(result, [{"ssid": "扫描测试", "rssi": -33, "secure": True},
                                  {"ssid": "test-open", "rssi": -50, "secure": False}])
        self.assertEqual(panel.commands.count(b"SCAN?\n"), 1)

    def test_short_result_rescans_once_and_discards_old_partial_candidates(self):
        partial = [b"SCAN 2\n"+access_point("stale-test", -25, True)+b"AP 123"]
        retry = [b"AP 4142 -20 1\n", b"SCAN 1\n"+access_point("fresh-test", -47, False)]
        board = ScanPanel(partial, retry)
        with patch("desktop.transport.serial.Serial", return_value=board), \
             patch("desktop.transport.time.monotonic", side_effect=itertools.count(0, .05)):
            result = PanelLink().scan_wifi("COM9")
        self.assertEqual(result, [{"ssid": "fresh-test", "rssi": -47, "secure": False}])
        self.assertEqual(board.commands, [b"PANEL?\n", b"SCAN?\n"]*2)

    def test_no_header_and_firmware_scan_error_bounded_to_one_retry(self):
        for replies in ([], [b"ERR SCAN\n"]):
            board = ScanPanel(replies)
            clock = itertools.count(0, .1)
            with self.subTest(replies=replies), patch("desktop.transport.serial.Serial", return_value=board), \
                 patch("desktop.transport.time.monotonic", side_effect=clock):
                with self.assertRaisesRegex(TimeoutError, "重试"):
                    PanelLink().scan_wifi("COM9")
            self.assertLess(next(clock), 26)
            self.assertEqual(board.commands.count(b"SCAN?\n"), 2)

    def test_invalid_port_not_opened(self):
        with patch("desktop.transport.serial.Serial") as serial:
            with self.assertRaises(ValueError):
                PanelLink().scan_wifi("invalid")
            serial.assert_not_called()


if __name__ == "__main__":
    unittest.main()
