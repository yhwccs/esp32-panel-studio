from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import shutil
import sys
import tempfile
from hashlib import sha256
import unittest
from unittest.mock import patch

from PIL import ImageColor, ImageDraw

from desktop import display
from desktop.accounts import PROVIDERS
from desktop.display import BACKGROUND, COMPUTER_CARDS, DEFAULT_LAYOUT, LEGACY_AI_CARDS, render, validate_layout
from desktop.metrics import LABELS, metric


STAMP = datetime(2026, 11, 28, 10, 30)


def metric_page(cards):
    return {"name": "自选指标", "type": "metrics", "background": BACKGROUND, "cards": cards}


def account_page(*providers):
    return {"name": "我的账号", "type": "accounts", "background": BACKGROUND, "providers": list(providers)}


def account(provider, windows, plan=""):
    return {"label": PROVIDERS[provider], "windows": windows, "plan": plan, "status": "需要登录"}


def window(label, percent=50, reset="12-04 23:40", detail=""):
    return dict(label=label, percent=percent, reset=reset, detail=detail)


class TestDisplayTiles(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows FreeType Unicode path handling")
    def test_chinese_installation_does_not_copy_full_font_for_each_size(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "中文安装目录.ttf"
            shutil.copyfile(display.CARD_FONT, source)
            with patch.object(display, "CARD_FONT", source):
                display._font_path.cache_clear()
                display.font.cache_clear()
                try:
                    for size in (15, 24, 32):
                        self.assertFalse(hasattr(display.font(size), "font_bytes"))
                finally:
                    display.font.cache_clear()
                    display._font_path.cache_clear()

    def test_cards_use_pinned_chinese_font_for_labels_and_readings(self):
        self.assertEqual(sha256(display.CARD_FONT.read_bytes()).hexdigest(),
                         "d68bafcb48a2707749396aa12bbbd833cb70401f3a9a689fd2902c7e0d295964")
        regular, bold = display.font(26), display.font(26, True)
        self.assertIn("Noto Sans SC", regular.getname()[0])
        for text in ("设置", "藕色荷塘", "72%"):
            normal_mask = bytes(regular.getmask(text))
            self.assertTrue(any(normal_mask))
            self.assertNotEqual(normal_mask, bytes(bold.getmask(text)))

    def setUp(self):
        self.layout = {"pages": [metric_page(deepcopy(COMPUTER_CARDS))]}
        self.metrics = {k: metric(k, "75%", 75) for k in ("cpu", "ram", "disk")}
        self.metrics["net_down"] = metric("net_down", "851 KB/s", None, "本机网络接口合计")
        self.metrics["net_up"] = metric("net_up", "9.4 MB/s", None, "本机网络接口合计")

    def test_four_quadrants_without_title_or_gear_in_both_orientations(self):
        for rotation, size in [(0, (368, 448)), (90, (448, 368))]:
            with self.subTest(rotation=rotation):
                screen = render(self.layout, self.metrics, STAMP, rotation=rotation)
                self.assertEqual(screen.size, size)
                w, h = size
                for box, card in zip(display.tile_boxes(w, h, 4), COMPUTER_CARDS):
                    tile = screen.crop(box)
                    accent = ImageColor.getrgb(card["color"])
                    count = sum(n for n, rgb in tile.getcolors(tile.width*tile.height) if rgb == accent)
                    self.assertGreater(count, 20)
                top_right = screen.crop((w-65, 0, w, 16))
                self.assertEqual(len(top_right.getcolors()), 1)
                renamed = {"pages": [dict(self.layout["pages"][0], name="桌面状态")]}
                self.assertEqual(screen.tobytes(), render(renamed, self.metrics, STAMP, rotation=rotation).tobytes())
                self.assertEqual(screen.tobytes(), render(self.layout, self.metrics, STAMP, rotation=rotation+180).tobytes())

    def test_network_tile_updates_independently_for_both_directions(self):
        card = next(card for card in COMPUTER_CARDS if card["metric"] == "network")
        for cards in ([card], COMPUTER_CARDS):
            for rotation in (0, 90):
                layout = {"pages": [metric_page(cards)]}
                screen = render(layout, self.metrics, STAMP, rotation=rotation)
                box = display.tile_boxes(*screen.size, len(cards))[-1]
                before = screen.crop(box).tobytes()
                for key in ("net_down", "net_up"):
                    changed = dict(self.metrics)
                    changed[key] = metric(key, "—")
                    self.assertNotEqual(before, render(layout, changed, STAMP, rotation=rotation).crop(box).tobytes())

    def test_network_arrows_replace_stock_direction_labels_only(self):
        for cards, wanted in (([COMPUTER_CARDS[3]], ["↑", "↓", "9.4", "851", "MB/s", "KB/s"]),
                              ([dict(metric="net_up", label="上传速度", color="#ffaa22")], ["↑", "9.4", "MB/s"]),
                              ([dict(metric="net_down", label="下载速度", color="#ffaa22")], ["↓", "851", "KB/s"]),
                              ([dict(metric="net_down", label="我的下行", color="#ffaa22")], ["我的下行", "851", "KB/s"])):
            with patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as draw:
                render({"pages": [metric_page(cards)]}, self.metrics, STAMP)
            labels = [call.args[2] for call in draw.call_args_list]
            self.assertTrue(all(value in labels for value in wanted), labels)
            self.assertFalse(any("上传" in s or "下载" in s for s in labels))

    def test_missing_reading_never_acquires_a_progress_indicator(self):
        card = LEGACY_AI_CARDS[0]
        layout = {"pages": [metric_page([card])]}
        key = card["metric"]
        def draw(value, percent):
            return render(layout, {key: metric(key, value, percent, "等待更新")}, STAMP).tobytes()
        self.assertEqual(draw("—", None), draw("—", 100))
        self.assertNotEqual(draw("0%", 0), draw("—", None))

    def test_explicit_page_boundaries_background_and_wrap(self):
        custom = dict(COMPUTER_CARDS[0], label="ABC"*8, color="#ff0000")
        pages = [metric_page([COMPUTER_CARDS[0]]), dict(metric_page([custom]), background="#f6f8f8")]
        layout = validate_layout({"pages": pages}, LABELS)
        single = render(layout, self.metrics, STAMP, page=1, rotation=90)
        self.assertIn((255, 0, 0), set(single.get_flattened_data()))
        self.assertEqual(single.getpixel((0, 0)), (246, 248, 248))
        self.assertEqual(render(layout, self.metrics, STAMP, page=3, rotation=90).tobytes(), single.tobytes())
        self.assertNotEqual(render(layout, self.metrics, STAMP, page=0, rotation=90).tobytes(), single.tobytes())

    def test_migrate_stock_ai_cards_and_preserve_user_customizations(self):
        old_cards = deepcopy(COMPUTER_CARDS+LEGACY_AI_CARDS)
        old_cards[0]["color"] = "#ff0000"
        old_cards[3].update(metric="net_down", label="下载速度", color="#ddcc00")
        legacy = dict(title="桌面状态", background=BACKGROUND, cards=old_cards)
        result = validate_layout(legacy, LABELS)
        self.assertEqual(result["pages"][0]["cards"][0]["color"], "#ff0000")
        self.assertEqual(result["pages"][0]["cards"][3], dict(metric="network", label="网络速度", color="#ddcc00"))
        self.assertEqual([p["providers"] for p in result["pages"][1:]], [["codex"],["claude"],["antigravity"],["minimax"]])
        self.assertEqual(validate_layout(result, LABELS), result)
        self.assertEqual(validate_layout(DEFAULT_LAYOUT, LABELS), DEFAULT_LAYOUT)
        old_cards[-1]["label"] = "自选 MiniMax"
        old_cards[3]["label"] = "吞吐"
        changed = validate_layout(legacy, LABELS)
        self.assertEqual(changed["pages"][0]["cards"][3]["label"], "吞吐")
        self.assertEqual(changed["pages"][1]["cards"], old_cards[4:])

    def test_validate_page_types_and_account_overrides(self):
        page = account_page("codex")
        for invalid in ({"pages": []}, {"pages": [page]*9}, {"pages": [account_page("missing")]},
                        {"pages": [account_page("claude", "claude")]}, {"pages": [account_page(*PROVIDERS)]},
                        {"pages": [metric_page([])]},
                        {"pages": [dict(page, overrides={"claude": {}})]},
                        {"pages": [dict(page, overrides={"codex": {"color": "bad"}})]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_layout(invalid, LABELS)
        layout = {"pages": [dict(page, overrides={"codex": {"label": "我的 GPT", "color": "#FF0022"}})]}
        layout = validate_layout(layout, LABELS)
        accounts = {"codex": account("codex", [window("周额度")], "Pro")}
        screen = render(layout, {}, STAMP, accounts=accounts)
        self.assertIn((255, 0, 34), set(screen.get_flattened_data()))
        self.assertEqual(accounts["codex"]["label"], PROVIDERS["codex"])

    def test_validate_quota_styles_for_all_three_page_types(self):
        account_setup = account_page("codex")
        for style in ("bar", "ring", "number"):
            card = dict(LEGACY_AI_CARDS[0], style=style)
            mixed = dict(name="混排", type="mixed", background=BACKGROUND, items=[card, dict(provider="codex", style=style)])
            layout = {"pages": [metric_page([card]), dict(account_setup, overrides={"codex": {"style": style}}), mixed]}
            self.assertEqual(validate_layout(layout, LABELS), layout)
        self.assertEqual(validate_layout(DEFAULT_LAYOUT, LABELS), DEFAULT_LAYOUT)
        for page in (metric_page([dict(COMPUTER_CARDS[0], style="ring")]),
                     metric_page([dict(LEGACY_AI_CARDS[0], style="bad")]),
                     dict(account_setup, overrides={"codex": {"style": None}})):
            with self.assertRaises(ValueError):
                validate_layout({"pages": [page]}, LABELS)

    def test_account_styles_preserve_every_value_and_reset_in_each_rotation(self):
        windows = [window("Gemini Models · 5 小时", 0), window("Gemini Models · 周额度", 98.29),
                   window("Claude and GPT models · 5 小时", 120.5), window("Claude and GPT models · 周额度", None, "", "不限量")]
        accounts = {"antigravity": account("antigravity", windows)}
        for compact in (False, True):
            for rotation in (0, 90):
                images = {}
                for style in ("bar", "ring", "number"):
                    item = dict(provider="antigravity", style=style, color="#ff6699")
                    page = (dict(name="混排", type="mixed", background=BACKGROUND, items=[item, *COMPUTER_CARDS[:3]]) if compact
                            else dict(account_page("antigravity"), overrides={"antigravity": {"style": style, "color":"#ff6699"}}))
                    with patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as draw:
                        for offset in (0, 8, 16, 24):
                            screen = render({"pages":[page]}, self.metrics, STAMP+timedelta(seconds=offset),
                                            rotation=rotation, accounts=accounts)
                    labels = [call.args[2] for call in draw.call_args_list]
                    for value in ("0%", "98.29%", "120.5%", "不限量", "12-04 23:40 重置"):
                        self.assertIn(value, labels)
                    for model in ("Gemini", "Claude/GPT"):
                        for period in ("5 小时", "周额度"):
                            self.assertTrue(any(s.startswith(period) and s.endswith(model) for s in labels),
                                            (style, compact, rotation, model, period, labels))
                    self.assertIn((255, 102, 153), set(screen.get_flattened_data()))
                    images[style] = screen.tobytes()
                self.assertEqual(len(set(images.values())), 3)

    def test_metric_styles_preserve_real_percent_and_reset(self):
        card = LEGACY_AI_CARDS[0]
        values = {card["metric"]: metric(card["metric"], "129.75%", 129.75, "5 小时窗口剩余 · 12-04 23:40 重置")}
        for rotation in (0, 90):
            images = []
            for style in ("bar", "ring", "number"):
                layout = {"pages":[metric_page([dict(card, style=style), *COMPUTER_CARDS[:3]])]}
                with patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as draw:
                    images.append(render(layout, {**self.metrics, **values}, STAMP, rotation=rotation).tobytes())
                labels = [call.args[2] for call in draw.call_args_list]
                self.assertIn("129.75%", labels)
                self.assertIn("12-04 23:40 重置", labels)
                self.assertIn("5 小时剩余", labels)
            self.assertEqual(len(set(images)), 3)

    def test_quarter_screen_names_fit_beside_plan_and_window_counter(self):
        rows = [window(str(i)) for i in range(4)]
        accounts = {p: account(p, rows, "Plus") for p in PROVIDERS}
        for providers in (list(PROVIDERS)[:4], list(PROVIDERS)[-4:]):
            layout = validate_layout({"pages": [account_page(*providers)]}, LABELS)
            with patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as draw:
                render(layout, {}, STAMP, accounts=accounts)
            labels = [call.args[2] for call in draw.call_args_list]
            self.assertTrue({display.SHORT_PROVIDER_NAMES[p] for p in providers}.issubset(labels), labels)
            self.assertEqual(labels.count("Plus"), 4)
            self.assertEqual(sum(labels.count(v) for v in ("1/2", "2/2")), 4)

    def test_real_windows_only_with_plan_and_reset(self):
        layout = {"pages": [account_page("codex")]}
        for plan, windows in (("Plus", [window("5 小时", 0), window("周额度", 98)]),
                              ("Pro", [window("周额度", 100)]), ("", [])):
            data = {"codex": account("codex", windows, plan)}
            with patch.object(display, "account_window", wraps=display.account_window) as draw:
                screen = render(layout, {}, STAMP, accounts=data)
                self.assertEqual([call.args[2] for call in draw.call_args_list], windows)
            changed = deepcopy(data)
            if windows:
                changed["codex"]["windows"][0]["reset"] = ""
                self.assertNotEqual(screen.tobytes(), render(layout, {}, STAMP, accounts=changed).tobytes())
                changed = deepcopy(data)
                changed["codex"]["plan"] = ""
            else:
                changed["codex"]["status"] = "正在连接"
            self.assertNotEqual(screen.tobytes(), render(layout, {}, STAMP, accounts=changed).tobytes())

    def test_mixed_page_honors_grid_order_customizations_and_full_account(self):
        items = [dict(provider="codex", label="我的账号", color="#ff0022"), *COMPUTER_CARDS[:2], COMPUTER_CARDS[3]]
        page = dict(name="我的混排", background=BACKGROUND, type="mixed", items=items)
        layout = validate_layout({"pages": [page]}, LABELS)
        self.assertEqual(layout["pages"][0]["items"], items)
        with self.assertRaises(ValueError):
            validate_layout({"pages": [dict(page, items=[items[0],items[0]])]}, LABELS)
        windows = [window("5 小时", 73), window("周额度", 91)]
        accounts = {"codex": account("codex", windows, "Plus")}
        for rotation in (0, 90):
            with patch.object(display, "account_window", wraps=display.account_window) as draw:
                screen = render(layout, self.metrics, STAMP, rotation=rotation, accounts=accounts)
                self.assertEqual([call.args[2] for call in draw.call_args_list], windows)
            for box, item in zip(display.tile_boxes(*screen.size, len(items)), items):
                tile = screen.crop(box)
                self.assertIn(ImageColor.getrgb(item["color"]), set(tile.get_flattened_data()))

    def test_group_and_overflow_pass_every_window_to_renderer(self):
        windows = [window(f"模型 {i}", i*8) for i in range(9)]
        windows.append(window("无上限", None, "", "不限量"))
        providers = list(PROVIDERS)
        for selected in (providers[:4], providers[-4:], providers[:1]):
            layout = validate_layout({"pages": [account_page(*selected)]}, LABELS)
            data = {p: account(p, windows if p == selected[0] else [window(p)]) for p in selected}
            seen = set()
            for interval in range(5):
                with patch.object(display, "account_window", wraps=display.account_window) as draw:
                    render(layout, {}, STAMP+timedelta(seconds=interval*8), rotation=90, accounts=data)
                    batch = {call.args[2]["label"] for call in draw.call_args_list}
                    self.assertTrue(set(selected[1:]).issubset(batch))
                    seen.update(batch)
            self.assertTrue({w["label"] for w in windows}.issubset(seen))

    def test_actual_model_groups_keep_period_and_decimal_percentage_on_screen(self):
        groups = ("Gemini Models", "Claude and GPT models")
        periods = ("5 小时", "周额度")
        rows = [window(f"{group} · {period}", 98.29) for group in groups for period in periods]
        accounts = {"antigravity": account("antigravity", rows)}
        for rotation in (0, 90):
            for providers in (["antigravity"], list(PROVIDERS)[:4]):
                layout = validate_layout({"pages": [account_page(*providers)]}, LABELS)
                with patch.object(ImageDraw.ImageDraw, "text", autospec=True,
                                  side_effect=ImageDraw.ImageDraw.text) as paint:
                    for offset in (0, 8):
                        render(layout, {}, STAMP+timedelta(seconds=offset), rotation=rotation, accounts=accounts)
                labels = [call.args[2] for call in paint.call_args_list]
                for model in ("Gemini", "Claude/GPT"):
                    for period in periods:
                        self.assertTrue(any(s.startswith(period) and s.endswith(model) for s in labels),
                                        (model, period, labels))
                self.assertGreaterEqual(labels.count("98.29%"), 4)

    def test_window_rules_order_hide_inherit_and_keep_new_windows(self):
        windows = [dict(window(name), id=key) for key, name in
                   (("week", "周额度"), ("5h", "5 小时"), ("day", "日额度"), ("new", "新额度"))]
        legacy = window("无 ID")
        rules = [{"id":"missing", "style":"ring"}, {"id":"day", "style":"number"},
                 {"id":"5h", "visible":False}, {"id":"week"}]
        item = {"style":"ring", "windowRules":rules}
        data = {"codex": account("codex", windows+[legacy])}
        page = dict(account_page("codex"), overrides={"codex":item})
        with patch.object(display, "account_window", wraps=display.account_window) as paint:
            render({"pages":[page]}, {}, STAMP, accounts=data)
        self.assertEqual([(call.args[2]["label"], call.args[-1]) for call in paint.call_args_list],
                         [("日额度","number"), ("周额度","ring"), ("新额度","ring"), ("无 ID","ring")])
        self.assertNotIn("style", windows[0])
        self.assertEqual(display.selected_windows([legacy], item), [(legacy,"ring")])

    def test_all_actual_windows_hidden_shows_editor_selection_message(self):
        rows = [dict(window("5 小时"), id="5h"), dict(window("周额度"), id="week")]
        item = {"provider":"codex", "windowRules":[{"id":w["id"], "visible":False} for w in rows]}
        page = dict(type="mixed", name="组合", background=BACKGROUND, items=[item, COMPUTER_CARDS[0]])
        for available, message in ((rows, "未选择展示额度"), ([], "需要登录")):
            with patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as draw:
                render({"pages":[page]}, self.metrics, STAMP, accounts={"codex": account("codex", available)})
            self.assertIn(message, [call.args[2] for call in draw.call_args_list])

    def test_ring_text_is_centered_and_four_windows_use_two_columns(self):
        readings = [dict(window("Gemini Models · "+p, pct, detail="不限量" if pct is None else ""), id=str(i))
                    for i,(p,pct) in enumerate((("5 小时",98.29),("周额度",123.45),("日额度",0),("月额度",None)))]
        values = {**self.metrics, "codex_primary":metric("codex_primary", "129.75%", 129.75,
                                                        "5 小时窗口剩余 · 12-04 23:40 重置")}
        item = dict(provider="antigravity", style="ring")
        accounts = {"antigravity": account("antigravity", readings)}
        whole = dict(account_page("antigravity"), overrides={"antigravity":{"style":"ring"}})
        metric_card = dict(LEGACY_AI_CARDS[0], style="ring", label="自定义额度指标名称")
        mixed = dict(name="混排", type="mixed", background=BACKGROUND, items=[item, metric_card, *COMPUTER_CARDS[:2]])
        for rotation in (0,90):
            for page in (whole, mixed):
                with patch.object(display, "quota_ring", wraps=display.quota_ring) as rings, \
                     patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as text:
                    render({"pages":[page]}, values, STAMP, rotation=rotation, accounts=accounts)
                if page is whole:
                    self.assertEqual(len(rings.call_args_list), 4)
                    centers = [call.args[1] for call in rings.call_args_list]
                    self.assertEqual(centers[0][1], centers[1][1])
                    self.assertEqual(centers[0][0], centers[2][0])
                    self.assertGreater(centers[3][0], centers[2][0])
                    self.assertGreater(centers[3][1], centers[1][1])
                else:
                    self.assertEqual(len(rings.call_args_list), 2)
                for call in rings.call_args_list:
                    _, (cx,cy), diameter, pct, _, _ = call.args
                    reading = f"{pct:g}%" if pct is not None else "不限量"
                    glyph = next(p for p in text.call_args_list if p.args[2] == reading)
                    left,top,right,bottom = glyph.args[0].textbbox(glyph.args[1], reading, font=glyph.kwargs["font"])
                    self.assertLessEqual(abs((left+right)/2-cx), 1)
                    self.assertLessEqual(abs((top+bottom)/2-cy), 1)
                    self.assertLess(right-left, diameter*.80)
                    self.assertGreaterEqual(glyph.kwargs["font"].size, 12)


if __name__ == "__main__":
    unittest.main()
