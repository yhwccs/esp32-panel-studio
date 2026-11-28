import unittest
from unittest.mock import patch
from datetime import datetime
from struct import iter_unpack

from desktop.display import render, encode_frame, encode_themed_frame, tile_boxes
from desktop.metrics import metric
from desktop.theme import WHITE, LIGHT_TILE
from desktop.transport import PanelLink, parse_display_status, validate_display_changes


class ThemeTests(unittest.TestCase):
    def test_accent_equal_to_dark_background_stays_distinct_from_light_background(self):
        color = (255, 0, 255)
        card = {"metric":"cpu","label":"CPU","color":"#ff00ff"}
        layout = {"pages":[{"type":"metrics","background":"#ff00ff","name":"CPU","cards":[card]}]}
        for angle in (0, 90):
            def scene(theme):
                return render(layout,{"cpu":metric("cpu","77%",77,"77%")},datetime(2026,1,1),rotation=angle,theme=theme)
            dark, light = scene("dark"), scene("light")
            self.assertEqual(dark.getpixel((0,0)),color)
            self.assertEqual(light.getpixel((0,0)),WHITE)
            self.assertGreater(light.get_flattened_data().count(LIGHT_TILE), 3000)
            self.assertGreater(light.get_flattened_data().count(color), 50)
            packet = encode_themed_frame(dark,light)
            self.assertEqual(packet[:4], b"THM1")
            end = 6 + int.from_bytes(packet[4:6],"big")*4
            table = list(iter_unpack(">HH",packet[6:end]))
            self.assertIn((0xf81f,0xffff), table)
            self.assertIn((0xf81f,0xf81f), table)
            ids = list(unpack(packet[end:]))
            for n, img in enumerate((dark,light)):
                self.assertEqual([table[i][n] for i in ids], list(unpack(encode_frame(img))))

    def test_fixed_neutral_light_surface_for_arbitrary_custom_backgrounds(self):
        for bg in ("#ffffff", "#112244", "#99ddcc"):
            page = {"type":"weather","name":"天气","background":bg}
            light=render({"pages":[page]}, {}, datetime(2026,1,1), theme="light")
            self.assertEqual(light.getpixel((0,0)), WHITE)
            self.assertEqual(light.getpixel((24,45)), LIGHT_TILE)

    def test_mixed_network_gauge_money_and_quota_use_each_cards_selected_color(self):
        colors = [(127,0,235),(181,27,54),(51,191,75),(160,97,22)]
        swatches = ["#%02x%02x%02x" % rgb for rgb in colors]
        items = [{"metric":k,"label":k,"color":color} for k,color in zip(
            ("cpu","network","deepseek_cny_total_balance"),swatches)]
        items.append({"provider":"codex","style":"ring","color":swatches[-1]})
        layout = {"pages":[{"type":"mixed","name":"我的页面","background":"#dddddd","items":items}]}
        metrics = {"cpu":metric("cpu","32%",32), "net_down":metric("net_down","8 MB/s"),
                   "net_up":metric("net_up","2 MB/s"),
                   "deepseek_cny_total_balance":metric("deepseek_cny_total_balance","¥23.58")}
        accounts = {"codex":{"label":"Codex", "windows":[{"id":"week","label":"周额度","percent":22}]}}
        for theme in ("dark","light"):
            for rotation in (0,90):
                screen=render(layout,metrics,datetime(2026,1,1),rotation=rotation,accounts=accounts,theme=theme)
                for box,accent in zip(tile_boxes(*screen.size,4),colors):
                    self.assertIn(accent,screen.crop(box).get_flattened_data())

    def test_combined_theme_and_brightness_write_and_validated_status(self):
        link = PanelLink()
        status = "FRAMES=1 VIEW=settings DISPLAY=settings PAINTS=1 SHOWGEN=9 SHOWPAGE=0 SHOWFRAME=1"
        calls = []
        def respond(conn,key,method,path,body=None,headers=None):
            if path == "/settings" and method == "POST":
                calls.append(body)
                return "OK"
            return {"/caps3":"CAPS/3 PAGES 8", "/settings":"SETTINGS 65 10 0 90",
                    "/status":status+" THEME=light SHOWTHEME=dark"}[path]
        with patch.object(link, "_http", respond):
            got = link.set_display({"mode":"wifi","host":"192.168.1.4"}, "paired", {"brightness":65,"theme":"light"})
        self.assertEqual(calls, [b"SETTINGS 65 - - light\n"])
        self.assertEqual(got, {"brightness":65,"interval":10,"page":0,"rotation":90,"theme":"light"})
        self.assertNotIn("theme", parse_display_status(status))
        for fields in (" THEME=light", " THEME=1 SHOWTHEME=dark"):
            with self.assertRaises(OSError):
                parse_display_status(status+fields)
        for theme in ("system",1,False,[],None):
            with self.assertRaises(ValueError):
                validate_display_changes({"theme":theme})

    def test_mouse_speed_round_trip_and_legacy_board(self):
        link = PanelLink()
        base = "FRAMES=1 VIEW=mouse DISPLAY=mouse PAINTS=1 SHOWGEN=9 SHOWPAGE=0 SHOWFRAME=1"
        reported = " MOUSESPEED=3"
        posts = []
        def respond(conn, key, method, path, body=None, headers=None):
            nonlocal reported
            if method == "POST":
                posts.append(body)
                reported = " MOUSESPEED=5"
                return "OK"
            return {"/caps3":"CAPS/3 PAGES 8", "/settings":"SETTINGS 65 10 0 90",
                    "/status":base+reported}[path]
        with patch.object(link, "_http", respond):
            conn = {"mode":"wifi","host":"192.168.1.4"}
            self.assertEqual(link.set_display(conn,"paired",{"mouseSpeed":5})["mouseSpeed"],5)
            reported = ""
            with self.assertRaisesRegex(ValueError,"更新小屏固件"):
                link.set_display(conn,"paired",{"mouseSpeed":4})
        self.assertEqual(posts,[b"SETTINGS - - - - 5\n"])
        self.assertNotIn("mouseSpeed", parse_display_status(base))
        for speed in (0,6,True,"3"):
            with self.assertRaises(ValueError):
                validate_display_changes({"mouseSpeed":speed})

    def test_scroll_direction_requires_boolean_and_an_unambiguous_status_flag(self):
        base = "FRAMES=0 VIEW=mouse DISPLAY=mouse PAINTS=0 SHOWGEN=0 SHOWPAGE=0 SHOWFRAME=0"
        for flag, expected in (("1", True), ("0", False)):
            self.assertIs(parse_display_status(base + " SCROLLREV=" + flag)["scrollReversed"], expected)
            self.assertIs(validate_display_changes({"scrollReversed": expected})["scrollReversed"], expected)
        self.assertNotIn("scrollReversed", parse_display_status(base))
        for value in ("true", "01", "2", "-1"):
            with self.assertRaises(OSError):
                parse_display_status(base + " SCROLLREV=" + value)
        for value in (0, 1, "0", "1", None):
            with self.assertRaisesRegex(ValueError, "滚轮方向"):
                validate_display_changes({"scrollReversed": value})

    def test_all_second_intervals_are_sent_only_to_a_capable_device(self):
        link = PanelLink()
        conn = {"mode":"wifi","host":"192.168.1.4"}
        capable = False
        interval = 0
        posts = []
        def respond(conn, key, method, path, body=None, headers=None):
            nonlocal interval
            if method == "POST":
                posts.append(body)
                interval = int(body.split()[2])
                return "OK"
            return {"/caps3":"CAPS/3 PAGES 8", "/settings":f"SETTINGS 65 {interval} 0 90",
                    "/status":f"FRAMES=0 VIEW=settings DISPLAY=settings PAINTS=1 SHOWGEN=9 SHOWPAGE=0 SHOWFRAME=1 INTSLIDER={int(capable)}"}[path]
        with patch.object(link, "_http", respond):
            with self.assertRaisesRegex(ValueError,"可选"):
                link.set_display(conn,"paired",{"interval":17})
            self.assertEqual(posts,[])
            capable = True
            self.assertEqual(link.set_display(conn,"paired",{"interval":17})["interval"],17)
            self.assertEqual(posts,[b"SETTINGS - 17 -\n"])


def unpack(data):
    pos = 0
    while pos < len(data):
        header = data[pos]
        pos += 1
        count = 1 + (header & 127)
        if header & 128:
            value = int.from_bytes(data[pos:pos+2], "big")
            yield from [value] * count
            pos += 2
        else:
            for val, in iter_unpack(">H", data[pos:pos+count*2]):
                yield val
            pos += count*2
