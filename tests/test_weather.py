from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from PIL import ImageDraw

from desktop import weather
from desktop.display import BACKGROUND, encode_themed_frame, render, tile_boxes, validate_layout
from desktop.replica import page_layer
from desktop.server import page_versions


class WeatherTests(unittest.TestCase):
    def test_stalled_request_stops_waiting_and_a_new_city_can_still_fetch(self):
        entered, release = threading.Event(), threading.Event()
        class SlowResponse:
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def read1(self, _n):
                entered.set()
                release.wait(2)
                return b""
        try:
            with patch.object(weather, "urlopen", return_value=SlowResponse()), patch.object(weather, "REQUEST_SECONDS", .15):
                start=time.monotonic()
                with self.assertRaises(OSError):
                    weather.request_data("https://example.test",{})
                self.assertTrue(entered.is_set())
                self.assertLess(time.monotonic()-start, 1)
            from io import BytesIO
            with patch.object(weather, "urlopen", return_value=BytesIO(b'{"ok":true}')):
                self.assertEqual(weather.request_data("https://example.test",{}), {"ok":True})
        finally:
            release.set()

    def test_location_defaults_privacy_and_manual_precedence(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            feed = weather.WeatherFeed(path, threading.Event())
            self.assertEqual(feed.config(), {"mode":"auto", "location":None, "revision":0})
            city = {"name":"杭州", "latitude":30.25983, "longitude":120.14}
            self.assertEqual(feed.configure(city)["location"]["latitude"], 30.26)
            self.assertEqual(feed.configure(dict(city, mode="auto", passive=True))["mode"], "manual")
            self.assertTrue(feed.configure(dict(city, mode="auto", expectedRevision=0))["superseded"])
            self.assertEqual(weather.WeatherFeed(path, threading.Event()).config(), feed.config())
            for number in (True, float("nan"), float("inf"), 181):
                with self.assertRaises(ValueError):
                    feed.configure(dict(city, longitude=number))
            self.assertEqual(feed.configure(dict(city, mode="auto"))["mode"], "auto")

    def test_city_change_during_fetch_discards_old_location_and_failure_keeps_last_reading(self):
        with TemporaryDirectory() as directory:
            feed = weather.WeatherFeed(Path(directory), threading.Event())
            stop, entered, release = threading.Event(), threading.Event(), threading.Event()
            a = dict(name="甲市", latitude=10, longitude=11)
            b = dict(name="乙市", latitude=20, longitude=21)
            feed.configure(a)
            visits = []
            def fetch(place, _wake):
                visits.append(place["name"])
                if place["name"] == "甲市":
                    entered.set()
                    release.wait(3)
                if len(visits) == 3:
                    raise OSError()
                return {"condition":place["name"]}
            with patch.object(weather, "fetch_weather", side_effect=fetch):
                worker = threading.Thread(target=feed.run, args=(stop,), daemon=True)
                worker.start()
                try:
                    self.assertTrue(entered.wait(2))
                    feed.configure(b)
                    feed.refresh.clear()
                    release.set()
                    deadline = time.monotonic() + 3
                    while feed.snapshot()["status"] != "ready" and time.monotonic() < deadline:
                        feed.refresh.wait(.05)
                        feed.refresh.clear()
                    self.assertEqual(feed.snapshot()["condition"], "乙市")
                    feed.refresh.clear()
                    feed.wake.set()
                    self.assertTrue(feed.refresh.wait(2))
                    self.assertEqual((feed.snapshot()["condition"], feed.snapshot()["status"]), ("乙市","stale"))
                finally:
                    stop.set()
                    release.set()
                    feed.wake.set()
                    worker.join(2)

    def test_weather_rendering_and_page_version_only_change_with_weather(self):
        layout = validate_layout({"pages":[{"type":"weather","name":"天气","background":BACKGROUND}]}, {})
        raw = {"current":{"temperature_2m":-3.4,"relative_humidity_2m":0,"apparent_temperature":-9,
                          "weather_code":75,"time":"2026-11-28T07:15","is_day":0,"wind_speed_10m":1.5},
               "daily":{"temperature_2m_max":[0],"temperature_2m_min":[-10]}}
        place = {"name":"测试城市","latitude":23,"longitude":66}
        with patch.object(weather,"request_data",return_value=raw):
            reading = weather.fetch_weather(place)
        self.assertEqual((reading["condition"], reading["high"], reading["humidity"]), ("大雪",0,0))
        sample = dict(reading, status="ready", location=place)
        stamp = datetime.now()
        for rotation, size in ((0,(368,448)),(90,(448,368))):
            waiting = render(layout,{},stamp,rotation=rotation)
            ready = render(layout,{},stamp,rotation=rotation,weather=sample)
            stale = render(layout,{},stamp,rotation=rotation,weather=dict(sample,status="stale"))
            self.assertEqual(ready.size,size)
            self.assertNotEqual(ready.tobytes(),waiting.tobytes())
            self.assertNotEqual(stale.tobytes(),ready.tobytes())
        self.assertEqual(page_versions(layout,{}, {},stamp,sample), page_versions(layout,{"cpu":3},{},stamp,sample))
        self.assertNotEqual(page_versions(layout,{}, {},stamp,sample), page_versions(layout,{}, {},stamp,None))

    def test_weather_icon_color_reaches_both_oled_palettes(self):
        layout = {"pages": [{"type": "weather", "name": "天气", "background": BACKGROUND}]}
        stamp = datetime(2026, 11, 28, 9, 15)
        sample = dict(status="ready", temperature=12, low=-13, high=-6, feels=7, humidity=0,
                      wind=123.4, observed="2026-11-28T09:15", condition="天气")
        conditions = [(0, True), (0, False), (2, True), (3, True), (45, True),
                      (65, True), (75, True), (95, True), (None, True)]

        def count_colors(region, predicate):
            matches = 0
            for count, word in region.convert("I").getcolors(maxcolors=region.width * region.height):
                r = (word >> 11) * 255 // 31
                g = ((word >> 5) & 63) * 255 // 63
                b = (word & 31) * 255 // 31
                if predicate(r, g, b):
                    matches += count
            return matches

        for rotation in (0, 90):
            for code, day in conditions:
                weather_data = {} if code is None else dict(sample, code=code, day=day)
                dark, light = (render(layout, {}, stamp, rotation=rotation, theme=theme, weather=weather_data)
                               for theme in ("dark", "light"))
                data = encode_themed_frame(dark, light)
                width, height = dark.size
                left, top, right, bottom = tile_boxes(width, height, 1)[0]
                if code is None:
                    cx, cy = width // 2, (top + bottom) // 2 - 55
                else:
                    cx = round(left + 20 + (right - left - 40) * .77)
                    split = top + (bottom - top) * 51 // 100
                    cy = (top + 59 + split - 10) // 2 - 11
                for theme in ("dark", "light"):
                    with self.subTest(rotation=rotation, theme=theme, code=code, day=day):
                        panel = page_layer(data, rotation // 90, rotation, theme)
                        icon = panel.crop((cx - 40, cy - 40, cx + 41, cy + 38))
                        chromatic = count_colors(icon, lambda r, g, b: max(r, g, b) - min(r, g, b) >= 24)
                        self.assertGreater(chromatic, 110, "weather symbol lost its color in RGB565")
                        if code in (0, 2) and day:
                            self.assertGreater(count_colors(icon, lambda r, g, b: r - b > 45 and g - b > 20), 100)
                        if code == 0 and not day:
                            self.assertGreater(count_colors(icon, lambda r, g, b: b > r > g and b - g > 32), 100)
                        if code in (65, 75, 95):
                            detail = panel.crop((cx - 25, cy + 21, cx + 26, cy + 37))
                            if code == 95:
                                pixels = count_colors(detail, lambda r, g, b: r - b > 45 and g - b > 20)
                            else:
                                pixels = count_colors(detail, lambda r, g, b: b > g > r and b - r > 45)
                            self.assertGreater(pixels, 25, "precipitation or lightning lost its own color")

    def test_larger_weather_values_fit_each_cell_without_truncating(self):
        layout = {"pages": [{"type": "weather", "name": "天气", "background": BACKGROUND}]}
        reading = dict(status="stale", code=75, day=False, condition="大雪", temperature=-16,
                       low=-37, high=-18, feels=-42, humidity=0, wind=123.4, observed="2026-11-28T07:15")
        stamp = datetime(2026, 11, 28, 7, 15)
        original = ImageDraw.ImageDraw.text
        labels = ["今日低 / 高", "体感温度", "湿度", "风速"]
        values = ["-37° / -18°", "-42°", "0%", "123.4 km/h"]
        for rotation in (0, 90):
            with self.subTest(rotation=rotation):
                drawn = {}

                def record(draw, xy, text, *args, **kwargs):
                    face = kwargs["font"]
                    drawn[text] = (draw.textbbox(xy, text, font=face, anchor=kwargs.get("anchor")), face.size)
                    return original(draw, xy, text, *args, **kwargs)

                with patch.object(ImageDraw.ImageDraw, "text", record):
                    render(layout, {}, stamp, rotation=rotation, weather=reading)
                    for i, (label, value) in enumerate(zip(labels, values)):
                        box, font_size = drawn[value]
                        limit_x = drawn[labels[i + 1]][0][0] - 4 if i % 2 == 0 else drawn["Open-Meteo"][0][2] + 1
                        limit_y = drawn[labels[i + 2]][0][1] if i < 2 else drawn["Open-Meteo"][0][1]
                        self.assertGreaterEqual(box[0], drawn[label][0][0] - 1)
                        self.assertGreaterEqual(box[1], drawn[label][0][3])
                        self.assertLessEqual(box[2], limit_x)
                        self.assertLess(box[3], limit_y)
                        if value == "0%":
                            self.assertGreater(font_size, 28)
                    for status, title in (("loading", "正在获取天气"), ("error", "天气暂不可用"), ("unconfigured", "等待定位")):
                        drawn.clear()
                        render(layout, {}, stamp, rotation=rotation, weather={"status": status})
                        self.assertIn(title, drawn)
                        self.assertTrue(set(values).isdisjoint(drawn))
