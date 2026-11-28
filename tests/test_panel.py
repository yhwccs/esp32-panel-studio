from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
import struct
import threading
import unittest
from unittest.mock import patch

from PIL import Image

from desktop.display import DEFAULT_LAYOUT, SIZE, encode_frame, render, validate_layout
from desktop.metrics import LABELS, metric
from desktop.transport import PanelLink, validate_connection


def decode(data):
    """Independent peer decoder. Return host-readable RGB565 numbers."""
    out, i = [], 0
    while i < len(data):
        marker = data[i]
        count = 1 + (marker & 127)
        i += 1
        if marker & 128:
            out.extend([int.from_bytes(data[i:i+2], "big")] * count)
            i += 2
        else:
            out.extend(struct.unpack_from(f">{count}H", data, i))
            i += count * 2
    return out


class StubUsb:
    def __init__(self, port=None, **options):
        self.port = port
        self.answer = b""
        self.frame_size = 0
        self.accepted = False
        self.received = bytearray()
        self.writes = []

    def open(self): pass
    def close(self): pass
    def reset_input_buffer(self): self.answer = b""

    def write(self, packet):
        if packet == b"PANEL?\n":
            self.answer = b"PANEL/1 192.168.1.12\n"
        elif packet.startswith(b"FRAME "):
            self.frame_size = int(packet.split()[1])
        else:
            self.writes.append(len(packet))
            self.received.extend(packet)
            if len(self.received) == self.frame_size:
                self.accepted = True
                self.answer = b"OK\n"

    def read_until(self, term, maximum):
        result, self.answer = self.answer, b""
        return result


class TestPanel(unittest.TestCase):
    def test_rgb565_byte_order_runs_and_literals(self):
        colors = [(255, 0, 0)] * 129 + [(0, 255, 0), (0, 0, 255)] * 100 + [(255, 255, 255)] * 2
        img = Image.new("RGB", (len(colors), 1))
        img.putdata(colors)
        self.assertEqual(decode(encode_frame(img)), [0xf800] * 129 + [0x07e0, 0x001f] * 100 + [0xffff] * 2)

    def test_pack_all_565_colors_ignores_alpha_and_low_source_bits(self):
        rgb = bytes(channel for p in range(65536) for channel in
                    (((p >> 8) & 248) | 7, ((p >> 3) & 252) | 3, ((p << 3) & 248) | 7))
        image = Image.frombytes("RGB", (256, 256), rgb)
        image.putalpha(13)
        self.assertEqual(decode(encode_frame(image)), list(range(65536)))

    def test_paging_and_exact_pixel_count(self):
        layout = validate_layout(DEFAULT_LAYOUT, LABELS)
        metrics = {k: metric(k, "25%", 25, "模拟数据") for k in LABELS}
        stamp = datetime(2026, 1, 1)
        first, second = [render(layout, metrics, stamp, p) for p in range(2)]
        self.assertEqual(first.size, SIZE)
        self.assertNotEqual(first.tobytes(), second.tobytes())
        self.assertEqual(render(layout, metrics, stamp, len(layout["pages"])).tobytes(), first.tobytes())
        self.assertEqual(len(decode(encode_frame(first))), SIZE[0] * SIZE[1])

    def test_usb_identity_and_ack(self):
        with patch("desktop.transport.serial.Serial", StubUsb):
            link = PanelLink()
            data = bytes(range(256)) * 24 + b"abc"
            self.assertEqual(link.send({"mode": "usb", "port": "COM5"}, data, "key"), "192.168.1.12")
            self.assertTrue(link.serial.accepted)
            self.assertEqual(link.serial.writes, [1024] * 6 + [3])
            self.assertEqual(link.serial.received, data)
            link.close()

    def test_http_frame_and_ack(self):
        recorded = []

        class Board(BaseHTTPRequestHandler):
            def do_POST(self):
                recorded.append((self.path, self.headers["X-Panel-Key"], self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK\n")

            def log_message(self, *_): pass

        with HTTPServer(("127.0.0.1", 0), Board) as board:
            worker = threading.Thread(target=board.handle_request)
            worker.start()
            host = f"127.0.0.1:{board.server_port}"
            self.assertEqual(PanelLink().send({"mode": "wifi", "host": host}, b"panel", "test-pairing"), host)
            worker.join(3)
            self.assertEqual(recorded, [("/frame", "test-pairing", b"panel")])
        with self.assertRaises(ValueError):
            validate_connection({"mode": "wifi", "host": "8.8.8.8"})


if __name__ == "__main__":
    unittest.main()
