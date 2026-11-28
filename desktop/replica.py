"""Reconstruct panel layers in logical screen coordinates with exact RGB565 pixels."""
from array import array
from binascii import crc32
from functools import lru_cache
from io import BytesIO
import struct
import sys

from PIL import Image


WIDTH, HEIGHT = 368, 448
MAX_BYTES = 340000
_PIXELS = WIDTH * HEIGHT
_EXPAND_5 = [(n & 0xf8) | (n >> 5) for n in range(256)]
_EXPAND_6 = [(n & 0xfc) | (n >> 6) for n in range(256)]
_RGB565_LEVELS = _EXPAND_5 + _EXPAND_6 + _EXPAND_5
_ROTATIONS = {0: None, 90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
              270: Image.Transpose.ROTATE_270}


def _logical_size(rotation):
    if rotation not in _ROTATIONS:
        raise ValueError("无效的小屏方向")
    return (HEIGHT, WIDTH) if rotation % 180 else (WIDTH, HEIGHT)


def _rle_words(body, size):
    # The panel tags match 16-bit TGA RLE, but may cross scanlines. Validate
    # the complete packet because Pillow normally ignores trailing TGA data.
    pos = pixels = 0
    if len(body) > MAX_BYTES:
        raise OSError("小屏镜像数据超出允许范围")
    while pos < len(body):
        tag = body[pos]
        count = 1 + (tag & 127)
        pixels += count
        pos += 3 if tag & 128 else 1 + 2 * count
    if pos != len(body) or pixels != _PIXELS:
        raise OSError("小屏返回了损坏的镜像像素")
    row = Image.frombytes("I;16", (pixels, 1), body, "tga_rle", "I;16B", 1, 16)
    return Image.frombytes("I;16", size, row.tobytes())


def capture_layer(rle, rotation):
    """Decode a physical MIRROR/1 calibration into a logical little-endian RGB565 image."""
    _logical_size(rotation)
    image = _rle_words(rle, (WIDTH, HEIGHT))
    return image.transpose(_ROTATIONS[rotation]) if rotation else image


def _remap(image, palette):
    if image.getextrema()[1] >= len(palette):
        raise OSError("小屏页面的调色板索引无效")
    raw = image.tobytes()
    if len(palette) <= 256:
        # Most pages fit an 8-bit table. Translate both colour bytes in native code.
        ids = raw[::2]
        low = bytes(word & 255 for word in palette).ljust(256, b"\0")
        high = bytes(word >> 8 for word in palette).ljust(256, b"\0")
        result = bytearray(len(raw))
        result[::2], result[1::2] = ids.translate(low), ids.translate(high)
        return Image.frombytes("I;16", image.size, result)
    ids = array("H")
    ids.frombytes(raw)
    if sys.byteorder != "little":
        ids.byteswap()
    words = array("H", map(palette.__getitem__, ids))
    if sys.byteorder != "little":
        words.byteswap()
    return Image.frombytes("I;16", image.size, words.tobytes())


def _channels(word):
    r, g, b = word >> 11, (word >> 5) & 63, word & 31
    return (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)


def _luma(r, g, b):
    return (54 * r + 183 * g + 19 * b + 128) >> 8


@lru_cache(maxsize=1)
def _legacy_light_palette():
    # PanelTheme.h uses integer luminance and rounded channel scaling for legacy frames.
    palette = []
    for word in range(65536):
        channels = _channels(word)
        y = _luma(*channels)
        target = 255 - y
        if target > y:
            r, g, b = (v + ((255-v)*(target-y) + (255-y)//2) // (255-y) for v in channels)
        else:
            r, g, b = ((v*target + y//2) // y for v in channels)
        palette.append(((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
    return palette


@lru_cache(maxsize=16)
def page_layer(payload, axis, rotation, theme):
    """Decode an acknowledged page payload. Treat the returned cached image as read-only."""
    target_size = _logical_size(rotation)
    if axis not in (0, 1) or theme not in ("dark", "light"):
        raise ValueError("无效的小屏页面图层参数")
    size = (HEIGHT, WIDTH) if axis else (WIDTH, HEIGHT)
    if len(payload) > MAX_BYTES:
        raise OSError("小屏页面数据超出允许范围")
    if payload.startswith(b"THM1"):
        count = int.from_bytes(payload[4:6], "big")
        start = 6 + 4 * count
        if not count or start >= len(payload):
            raise OSError("小屏页面的调色板无效")
        colors = struct.unpack_from(f">{2*count}H", payload, 6)
        ids = _rle_words(memoryview(payload)[start:], size)
        image = _remap(ids, colors[int(theme == "light")::2])
    else:
        image = _rle_words(payload, size)
        if theme == "light" and _luma(*_channels(image.getpixel((0, 0)))) < 132:
            image = _remap(image, _legacy_light_palette())
    if size == target_size:
        return image
    # Legacy or partially filled device caches may only have the other axis.
    # Match orientPage's upper-left integer sampling and its letterbox fill.
    sw, sh = size
    w, h = target_size
    dw, dh = min(w, h * sw // sh), min(h, w * sh // sw)
    sx, sy = sw / dw, sh / dh
    matrix = (sx, 0, -sx/2 + .5/dw, 0, sy, -sy/2 + .5/dh)
    scaled = image.transform((dw, dh), Image.Transform.AFFINE, matrix, Image.Resampling.NEAREST)
    result = Image.new("I;16", target_size, image.getpixel((0, 0)))
    result.paste(scaled, ((w-dw)//2, (h-dh)//2))
    return result


def compose_slide(base, target, direction, extent):
    """Move the current logical page left (+1) or right (-1) by extent pixels."""
    w, h = base.size
    if base.size != target.size or direction not in (-1, 1) or not 0 <= extent <= w:
        raise ValueError("无效的小屏翻页位置")
    if direction > 0:
        left, right, cut = base, target, extent
    else:
        left, right, cut = target, base, w - extent
    result = Image.new("I;16", (w, h))
    result.paste(left.crop((cut, 0, w, h)), (0, 0))
    result.paste(right.crop((0, 0, cut, h)), (w-cut, 0))
    return result


def compose_drawer(base, sheet, extent, *, from_bottom=False):
    """Reveal the incoming sheet over the stationary logical backdrop."""
    w, h = base.size
    if base.size != sheet.size or not 0 <= extent <= h:
        raise ValueError("无效的小屏抽屉位置")
    result = base.copy()
    source_y = 0 if from_bottom else h-extent
    result.paste(sheet.crop((0, source_y, w, source_y+extent)), (0, h-extent if from_bottom else 0))
    return result


def physical_crc(image, rotation):
    """CRC-32 over physical, row-major, little-endian RGB565, as on the ESP32."""
    if image.mode != "I;16" or image.size != _logical_size(rotation):
        raise ValueError("小屏校验图层的方向或颜色无效")
    physical = image.transpose(_ROTATIONS[(-rotation) % 360]) if rotation else image
    return crc32(physical.tobytes())


def layer_png(image):
    rgb = Image.frombytes("RGB", image.size, image.tobytes(), "raw", "BGR;16")
    # Match the panel's bit repetition when expanding to a browser's RGB888.
    output = BytesIO()
    rgb.point(_RGB565_LEVELS).save(output, format="PNG", compress_level=1)
    return output.getvalue()
