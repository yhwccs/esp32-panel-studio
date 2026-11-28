from binascii import crc32
from io import BytesIO
import struct
import unittest

from PIL import Image

from desktop.display import encode_frame, encode_themed_frame
from desktop.replica import (HEIGHT, WIDTH, capture_layer, compose_drawer, compose_slide,
                             layer_png, page_layer, physical_crc)


def rgb565(r, g, b):
    return (r >> 3) << 11 | (g >> 2) << 5 | b >> 3


def word_bytes(words):
    return b"".join(struct.pack("<H", word) for word in words)


class ReplicaTests(unittest.TestCase):
    def test_small_palette_and_equal_dark_colors_remain_distinct_in_light_theme(self):
        dark = Image.new("RGB", (WIDTH, HEIGHT), "black")
        light = Image.new("RGB", (WIDTH, HEIGHT), "white")
        light.putpixel((11, 12), (255, 0, 0))
        payload = encode_themed_frame(dark, light)
        self.assertEqual(int.from_bytes(payload[4:6], "big"), 2)
        self.assertEqual(page_layer(payload, 0, 0, "dark").getpixel((11, 12)), 0)
        result = page_layer(payload, 0, 0, "light")
        self.assertEqual((result.getpixel((0, 0)), result.getpixel((11, 12))), (0xffff, 0xf800))

    def test_themed_and_calibrated_pages_match_physical_order_and_both_palettes(self):
        src = Image.new("RGB", (WIDTH, HEIGHT))
        src.putdata([((x//7*17) % 256, (y//13*19) % 256, ((x//7 + y//13)*7) % 256)
                     for y in range(HEIGHT) for x in range(WIDTH)])
        for rotation in (0, 90, 180, 270):
            logical = src.rotate(rotation, expand=True)
            alternate = logical.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            payload = encode_themed_frame(logical, alternate)
            self.assertGreater(int.from_bytes(payload[4:6], "big"), 256)
            for theme, ref in (("dark", logical), ("light", alternate)):
                replica = page_layer(payload, rotation//90 % 2, rotation, theme)
                expected = word_bytes(rgb565(*px) for px in ref.get_flattened_data())
                self.assertEqual(replica.tobytes(), expected)
                self.assertIs(replica, page_layer(payload, rotation//90 % 2, rotation, theme))
                physical = ref.rotate(-rotation, expand=True)
                calibration = capture_layer(encode_frame(physical), rotation)
                self.assertEqual(calibration.tobytes(), expected)
                self.assertEqual(physical_crc(replica, rotation),
                                 crc32(word_bytes(rgb565(*px) for px in physical.get_flattened_data())))
                with Image.open(BytesIO(layer_png(replica))) as rendered:
                    self.assertEqual(rendered.size, ref.size)
                    self.assertEqual(rendered.getpixel((0, 0)), tuple(c & m | c >> shift
                                     for c, m, shift in zip(ref.getpixel((0, 0)), (248,252,248), (5,6,5))))

    def test_alternate_axis_matches_firmware_floor_sampling_on_every_pixel(self):
        for axis, rotation in ((0, 90), (1, 180)):
            sw, sh = (HEIGHT, WIDTH) if axis else (WIDTH, HEIGHT)
            w, h = sh, sw
            words = [(x*137 + y*163) & 0xffff for y in range(sh) for x in range(sw)]
            # Use literal packets to check the other-axis fallback independently.
            data = b"".join(struct.pack(">H", v) for v in words)
            raster = bytearray()
            for start in range(0, len(data), 256):
                block = data[start:start+256]
                raster.append(len(block)//2-1)
                raster.extend(block)
            actual = page_layer(bytes(raster), axis, rotation, "dark")
            dw, dh = min(w, h*sw//sh), min(h, w*sh//sw)
            left, top = (w-dw)//2, (h-dh)//2
            result = [words[0]] * (w*h)
            for y in range(dh):
                row = (y+top)*w+left
                result[row:row+dw] = [words[(y*sh//dh)*sw + x*sw//dw] for x in range(dw)]
            self.assertEqual(actual.tobytes(), word_bytes(result))

    def test_drawer_and_horizontal_motion_at_integer_endpoints(self):
        w, h = 19, 13
        base = Image.frombytes("I;16", (w, h), word_bytes(range(w*h)))
        sheet = Image.frombytes("I;16", (w, h), word_bytes(range(2000, 2000+w*h)))
        for extent in (0, 1, w//2, w-1, w):
            for direction in (-1, 1):
                result = compose_slide(base, sheet, direction, extent)
                expected = []
                for y in range(h):
                    for x in range(w):
                        sx = x + direction*extent
                        layer = base if 0 <= sx < w else sheet
                        expected.append(layer.getpixel((sx % w, y)))
                self.assertEqual(result.tobytes(), word_bytes(expected))
        for extent in (0, 1, h//2, h-1, h):
            result = compose_drawer(base, sheet, extent)
            expected = [sheet.getpixel((x, h - extent + y)) if y < extent else base.getpixel((x, y))
                        for y in range(h) for x in range(w)]
            self.assertEqual(result.tobytes(), word_bytes(expected))
            bottom = compose_drawer(base, sheet, extent, from_bottom=True)
            expected = [sheet.getpixel((x, y - h + extent)) if y >= h-extent else base.getpixel((x, y))
                        for y in range(h) for x in range(w)]
            self.assertEqual(bottom.tobytes(), word_bytes(expected))

    def test_legacy_light_and_invalid_payloads(self):
        source = Image.new("RGB", (WIDTH, HEIGHT))
        for x, color in enumerate(((0,0,0), (255,255,255), (255,0,0), (0,255,0), (0,0,255))):
            source.putpixel((x, 0), color)
        payload = encode_frame(source)
        self.assertEqual([page_layer(payload, 0, 0, "light").getpixel((x,0)) for x in range(5)],
                         [0xffff, 0, 0xfdd7, 0x0320, 0xef5f])
        source.putpixel((0,0), (255,255,255))
        payload = encode_frame(source)
        self.assertEqual(page_layer(payload, 0, 0, "dark").tobytes(),
                         page_layer(payload, 0, 0, "light").tobytes())
        for invalid in (b"", payload[:-1], payload + b"\x80\0\0", b"THM1", b"THM1\0\1" + bytes(4) + payload):
            with self.assertRaises(OSError):
                page_layer(invalid, 0, 0, "dark")
