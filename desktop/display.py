from functools import lru_cache
from array import array
from pathlib import Path
import os
import re
import math
import sys

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFont
from .accounts import PREFIXES, PROVIDERS
from .theme import WHITE, LIGHT_TILE, LIGHT_INK


SIZE = (368, 448)
MAX_PAGES = 8
BACKGROUND = "#10181d"
QUOTA_PREFIXES = tuple(PREFIXES.values())
PROVIDER_COLORS = {
    "codex": "#85d6ad", "claude": "#eda68b",
    "antigravity": "#85c3ed", "minimax": "#efc27f", "deepseek": "#83adff",
}
SHORT_PROVIDER_NAMES = {"codex": "Codex", "claude": "Claude", "minimax": "MiniMax", "antigravity": "Antigravity", "deepseek": "DeepSeek"}
COMPUTER_CARDS = [
    {"metric": "cpu", "label": "处理器", "color": "#85d6ad"},
    {"metric": "ram", "label": "内存", "color": "#85c3ed"},
    {"metric": "disk", "label": "系统盘", "color": "#efc27f"},
    {"metric": "network", "label": "网络速度", "color": "#b7a8e7"},
]
LEGACY_AI_CARDS = [
    {"metric": "codex_primary", "label": "Codex 剩余额度", "color": "#85d6ad"},
    {"metric": "claude_primary", "label": "Claude Code 剩余额度", "color": "#eda68b"},
    {"metric": "ag_gemini_week", "label": "Antigravity · Gemini 周额度", "color": "#85c3ed"},
    {"metric": "minimax_week", "label": "MiniMax 周额度", "color": "#efc27f"},
]


def account_pages(background, providers=PROVIDERS):
    return [{"type": "accounts", "name": PROVIDERS[provider], "background": background, "providers": [provider]}
            for provider in providers]


DEFAULT_LAYOUT = {"pages": [
    {"type": "metrics", "name": "电脑概览", "background": BACKGROUND, "cards": COMPUTER_CARDS},
    *account_pages(BACKGROUND),
    {"type": "weather", "name": "天气", "background": BACKGROUND},
]}


def validate_layout(value, metric_ids):
    def string(s, limit):
        if not isinstance(s, str) or not s.strip() or len(s) > limit or any(ord(c) < 32 for c in s):
            raise ValueError(f"文字需为 1 至 {limit} 个可显示字符")
        return s.strip()

    def color(s):
        if not isinstance(s, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", s):
            raise ValueError("请选择有效的六位颜色")
        return s.lower()

    def quota_style(value):
        if value not in ("bar", "ring", "number"):
            raise ValueError("额度样式请选择进度条、圆环或大字")
        return value

    def validate_card(card):
        if not isinstance(card, dict) or not isinstance(card.get("metric"), str) or card["metric"] not in metric_ids:
            raise ValueError("未知的指标")
        result = dict(metric=card["metric"], label=string(card.get("label"), 24), color=color(card.get("color")))
        if "style" in card:
            if not card["metric"].startswith(QUOTA_PREFIXES):
                raise ValueError("只有额度卡支持选择额度样式")
            result["style"] = quota_style(card["style"])
        return result

    def account_options(options):
        if not isinstance(options, dict) or options.keys() - {"label", "color", "style", "windowRules"}:
            raise ValueError("账号卡配置格式不正确")
        custom = {}
        if "label" in options:
            custom["label"] = string(options["label"], 24)
        if "color" in options:
            custom["color"] = color(options["color"])
        if "style" in options:
            custom["style"] = quota_style(options["style"])
        if "windowRules" in options:
            rules = options["windowRules"]
            if not isinstance(rules, list):
                raise ValueError("额度窗口配置需要按顺序排列")
            seen = set()
            cleaned = []
            for rule in rules:
                if not isinstance(rule, dict) or rule.keys() - {"id", "style", "visible", "label"}:
                    raise ValueError("额度窗口配置格式不正确")
                key = string(rule.get("id"), 256)
                if key in seen:
                    raise ValueError("同一额度窗口不能重复配置")
                seen.add(key)
                entry = {"id": key}
                if "visible" in rule:
                    if type(rule["visible"]) is not bool:
                        raise ValueError("额度窗口的显示开关无效")
                    entry["visible"] = rule["visible"]
                if "style" in rule:
                    entry["style"] = quota_style(rule["style"])
                if "label" in rule:
                    entry["label"] = string(rule["label"], 128)
                cleaned.append(entry)
            if cleaned:
                custom["windowRules"] = cleaned
        return custom

    if not isinstance(value, dict):
        raise ValueError("布局格式不正确")
    if "pages" not in value and "cards" in value:
        old_cards = value["cards"]
        if not isinstance(old_cards, list) or not 1 <= len(old_cards) <= 12:
            raise ValueError("旧版布局需要 1 至 12 张卡片")
        cards = [validate_card(card) for card in old_cards]
        has_upload = any(card["metric"] == "net_up" for card in cards)
        for card in cards:
            if card["metric"] == "net_down" and not has_upload:
                card["metric"] = "network"
                if card["label"] in ("下载速度", "网络下载"):
                    card["label"] = "网络速度"
        bg = color(value.get("background"))
        old_title = string(value.get("title"), 32)
        pages = []
        for offset in range(0, len(cards), 4):
            group = cards[offset:offset+4]
            if offset == 4 and group == LEGACY_AI_CARDS:
                pages.extend(account_pages(bg, ("codex", "claude", "antigravity", "minimax")))
                continue
            name = f"第 {offset // 4 + 1} 页"
            if offset == 0:
                name = "电脑概览" if old_title == "桌面状态" else old_title[:24]
            pages.append({"type": "metrics", "name": name, "background": bg, "cards": group})
        return {"pages": pages}

    raw_pages = value.get("pages")
    if not isinstance(raw_pages, list) or not 1 <= len(raw_pages) <= MAX_PAGES:
        raise ValueError(f"请保留 1 至 {MAX_PAGES} 页")
    pages = []
    for page in raw_pages:
        if not isinstance(page, dict):
            raise ValueError("页面格式不正确")
        kind = page.get("type")
        entry = dict(name=string(page.get("name"), 24), background=color(page.get("background")), type=kind)
        if kind == "metrics":
            cards = page.get("cards")
            if not isinstance(cards, list) or not 1 <= len(cards) <= 4:
                raise ValueError("每个指标页需要 1 至 4 张卡片")
            entry["cards"] = [validate_card(card) for card in cards]
        elif kind == "accounts":
            providers = page.get("providers")
            if (not isinstance(providers, list) or not 1 <= len(providers) <= 4
                    or any(not isinstance(p, str) or p not in PROVIDERS for p in providers)
                    or len(set(providers)) != len(providers)):
                raise ValueError("每个账号页需要 1 至 4 个不同的账号来源")
            entry["providers"] = providers.copy()
            overrides = page.get("overrides", {})
            if not isinstance(overrides, dict) or any(p not in providers for p in overrides):
                raise ValueError("只能编辑本页已选择的账号")
            normalized = {}
            for provider, options in overrides.items():
                custom = account_options(options)
                if custom:
                    normalized[provider] = custom
            if normalized:
                entry["overrides"] = normalized
        elif kind == "mixed":
            items = page.get("items")
            if not isinstance(items, list) or not 1 <= len(items) <= 4:
                raise ValueError("每个混排页需要 1 至 4 张卡片")
            seen = set()
            entry["items"] = []
            for item in items:
                if isinstance(item, dict) and "provider" in item:
                    provider = item["provider"]
                    if not isinstance(provider, str) or provider not in PROVIDERS or provider in seen:
                        raise ValueError("请选择不同的有效账号来源")
                    seen.add(provider)
                    custom = account_options({k: v for k, v in item.items() if k != "provider"})
                    entry["items"].append({"provider": provider, **custom})
                else:
                    entry["items"].append(validate_card(item))
        elif kind != "weather":
            raise ValueError("未知的页面类型")
        pages.append(entry)
    return {"pages": pages}


CARD_FONT = Path(__file__).parent / "static/fonts/NotoSansSC-Sans2.004.ttf"


@lru_cache(maxsize=1)
def _font_path():
    path = str(CARD_FONT.resolve())
    if sys.platform != "win32" or path.isascii():
        return path
    # Pillow copies the entire font into each FreeType face for Unicode
    # Windows paths. Open a short filename or one private temporary copy.
    import atexit
    import ctypes
    import shutil
    import tempfile
    short_path = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.kernel32.GetShortPathNameW(path, short_path, len(short_path)) and short_path.value.isascii():
        return short_path.value
    for parent in (Path(tempfile.gettempdir()), Path(os.environ["SystemRoot"]) / "Temp", Path.cwd()):
        try:
            parent_name = str(parent) if str(parent).isascii() else os.path.relpath(parent)
            if not parent_name.isascii():
                continue
            directory = tempfile.TemporaryDirectory(prefix="panel-font-", dir=parent_name, ignore_cleanup_errors=True)
            filename = Path(directory.name) / "panel.ttf"
            shutil.copyfile(path, filename)
            atexit.register(directory.cleanup)
            atexit.register(font.cache_clear)
            return str(filename) if str(filename).isascii() else os.path.relpath(filename)
        except (OSError, ValueError):
            continue
    return path


@lru_cache(maxsize=64)
def font(size, bold=False):
    face = ImageFont.truetype(_font_path(), size)
    if hasattr(face, "font_bytes"):
        # A locked-down installation may offer no writable ASCII path.
        # Keep only the current in-memory face when disk-backed faces fail.
        font.cache_clear()
    face.set_variation_by_axes([700 if bold else 400])
    return face


def blend(base, overlay, strength):
    return tuple(round(a + (b - a) * strength) for a, b in zip(base, overlay))


def fitted(draw, value, face, width):
    if draw.textlength(value, font=face) <= width:
        return value
    while value and draw.textlength(value + "…", font=face) > width:
        value = value[:-1]
    return value + "…"


def wrapped(draw, text, face, width, max_lines):
    """Wrap Latin words and individual CJK characters within a physical tile."""
    tokens = re.findall(r"[A-Za-z0-9]+(?:[.:%/-][A-Za-z0-9]+)*|[\u3400-\u9fff]+|\s+|.", text)
    lines = [""]
    for token in tokens:
        parts = list(token) if draw.textlength(token, font=face) > width else [token]
        for part in parts:
            trial = (lines[-1] + part).lstrip()
            if lines[-1] and draw.textlength(trial.rstrip(), font=face) > width:
                lines.append(part.lstrip())
            else:
                lines[-1] = trial
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fitted(draw, lines[-1].rstrip() + "…", face, width)
    return [line.rstrip() for line in lines]


def centered_text(draw, xy, value, face, fill):
    # Visible glyph bounds keep Chinese, percentages and the em dash vertically aligned.
    left, top, right, bottom = draw.textbbox((0, 0), value, font=face)
    x, y = xy
    draw.text((round(x - (right + left) / 2), round(y - (bottom + top) / 2)), value, font=face, fill=fill)


def value_text(draw, xy, value, width, size, fill, min_size=18):
    face = font(size, True)
    while size > min_size and draw.textlength(value, font=face) > width:
        size -= 1
        face = font(size, True)
    centered_text(draw, xy, fitted(draw, value, face, width), face, fill)


def gauge(image, center, diameter, metric, accent, surface, ink):
    # Supersample the circular edge only. The transmitted image stays at native resolution.
    factor = 2
    side = diameter * factor
    dial = Image.new("RGB", (side, side), surface)
    painter = ImageDraw.Draw(dial)
    stroke = max(6, diameter // 13) * factor
    bounds = (1, 1, side - 2, side - 2)
    painter.ellipse(bounds, outline=blend(surface, ink, .19), width=stroke)
    percent = max(0, min(100, metric["percent"]))
    if percent > 0:
        painter.arc(bounds, -90, -90 + 3.6 * percent, fill=accent, width=stroke)
    cx, cy = center
    resized = dial.resize((diameter, diameter), Image.Resampling.LANCZOS)
    image.paste(resized, (cx - diameter // 2, cy - diameter // 2))
    draw = ImageDraw.Draw(image)
    value_text(draw, (cx, cy - diameter * .055), metric["value"], diameter * .78, round(diameter * .34), ink)
    centered_text(draw, (cx, cy + diameter * .19), "占用", font(max(14, int(diameter * .12))), blend(surface, ink, .76))


def tile_boxes(width, height, count):
    margin, gap = 12, 8
    top, bottom = 17, height - 23
    if count == 1:
        return [(margin, top, width-margin, bottom)]
    middle_y = (top + bottom) // 2
    rows = [(top, middle_y-gap//2), (middle_y+gap//2, bottom)]
    if count == 2:
        return [(margin, y, width-margin, end) for y, end in rows]
    cols = [(margin, width//2-gap//2), (width//2+gap//2, width-margin)]
    boxes = [(x, y, right, end) for y, end in rows for x, right in cols]
    if count == 3:
        boxes[2:] = [(margin, rows[1][0], width-margin, bottom)]
    return boxes


def resource_tile(image, box, card, metric, accent, surface, ink, subtle):
    draw = ImageDraw.Draw(image)
    x, y, right, end = box
    w, h = right-x, end-y
    cx, cy = (x+right)//2, (y+end)//2
    horizontal = w >= h * 1.3
    title = font(21 if h < 220 else 28, True)
    if horizontal:
        diameter = min(h-22, w//2-9, 156)
        center = (x+diameter//2+10, cy)
        text_x = x + diameter + 19
        text_width = right - text_x - 10
        labels = wrapped(draw, card["label"], title, text_width, 2)
        small = font(15 if w < 255 else 18)
        detail = metric["detail"]
        if w < 255:
            if card["metric"] == "cpu":
                detail = detail.partition(" · ")[0].replace(" 个逻辑处理器", " 线程")
            else:
                free = re.search(r"可用 ([\d.]+) / 总计 [\d.]+ GiB", detail)
                if free:
                    detail = "可用 " + free[1] + " GiB"
        details = wrapped(draw, detail, small, text_width, 2)
        start_y = cy - (len(labels)*24 + 8 + len(details)*(small.size+4))//2
        for line in labels:
            draw.text((text_x, start_y), line, font=title, fill=ink, anchor="lt")
            start_y += 24
        start_y += 8
        for line in details:
            draw.text((text_x, start_y), line, font=small, fill=subtle, anchor="lt")
            start_y += small.size + 4
    else:
        labels = wrapped(draw, card["label"], title, w-18, 2)
        text_y = y+12
        for line in labels:
            draw.text((cx, text_y), line, font=title, fill=ink, anchor="mt")
            text_y += title.size+2
        large = h >= 220
        bottom = end-44 if large else end-8
        diameter = min(w-22, bottom-text_y-5, 232 if large else 129)
        center = (cx, (bottom+text_y+5)//2)
        if large:
            sm = font(18)
            centered_text(draw, (cx,end-24), fitted(draw, metric["detail"], sm,w-26), sm, subtle)
    gauge(image, center, diameter, metric, accent, surface, ink)


def reading_tile(draw, box, card, metric, accent, ink, subtle, track):
    x, y, right, end = box
    w, h = right-x, end-y
    pad = 13 if w < 250 else 20
    size = 20 if h < 220 else 28
    content_w = w-2*pad
    label = card["label"]
    direction = {"net_up": ("↑", "上传速度", "网络上传"), "net_down": ("↓", "下载速度", "网络下载")}.get(card["metric"])
    if direction and label in direction[1:]:
        label = direction[0]
    title = font(size, True)
    if size == 20 and draw.textlength(label, font=title) > content_w:
        smaller = font(18, True)
        if draw.textlength(label, font=smaller) <= content_w:
            title = smaller
    text_y = y+11
    for line in wrapped(draw, label, title, content_w, 2):
        if direction:
            draw.text(((x + right) // 2, text_y), line, font=title, fill=accent, anchor="mt")
        else:
            draw.text((x+pad, text_y), line, font=title, fill=ink, anchor="lt")
        text_y += title.size + 2
    value = metric["value"]
    missing = value == "—"
    cx = (x+right)//2
    if missing or (metric["percent"] is None and not direction):
        draw.rounded_rectangle((right-8, y+14, right-5, y+32), radius=1, fill=accent)
    if direction and not missing:
        number, _, unit = value.partition(" ")
        center_y = (text_y + end)//2
        value_text(draw, (cx, center_y-14), number, content_w, min(64, max(38, h//3)), ink)
        centered_text(draw, (cx, center_y+24), unit, font(20, True), accent)
        return
    detail_face = font(15 if h < 220 else 19)
    details = metric["detail"].replace("窗口剩余", "剩余").split(" · ", 1)
    if len(details) == 1:
        details = wrapped(draw, details[0], detail_face, content_w, 2)
    detail_y = end - len(details)*(detail_face.size+3) - 6
    for i, line in enumerate(details):
        draw.text((x+pad, detail_y + i*(detail_face.size+3)), fitted(draw, line, detail_face, content_w),
                  font=detail_face, fill=subtle, anchor="lt")
    percent = metric["percent"]
    style = card.get("style", "bar")
    if style != "bar" and not missing:
        styled_quota_value(draw, (x+pad, text_y+2, right-pad, detail_y-4),
                           value, percent, style, accent, ink, track)
        return
    capped = percent is not None and not missing
    bar_y = detail_y-9
    if capped:
        left, stop = x+pad, right-pad
        draw.rounded_rectangle((left, bar_y, stop, bar_y+4), radius=2, fill=track)
        length = round((stop-left)*max(0, min(100, percent))/100)
        if length:
            draw.rounded_rectangle((left, bar_y, left+length, bar_y+4), radius=2, fill=accent)
    value_bottom = bar_y-5 if capped else detail_y-3
    available = value_bottom - text_y
    target = min(32 if missing else 64, max(20, available+2), max(32, h//3))
    value_text(draw, (cx, (text_y+value_bottom)//2), "暂无数据" if missing else value,
               content_w, target, subtle if missing else ink)


def network_tile(draw, box, card, metrics, accent, ink, subtle, track):
    x, y, end, bottom = box
    w, h = end-x, bottom-y
    pad = 13 if w < 250 else 20
    title = font(20 if h < 220 else 28, True)
    text_y = y+11
    for line in wrapped(draw, card["label"], title, w-2*pad, 2):
        draw.text(((x+end)//2, text_y), line, font=title, fill=ink, anchor="mt")
        text_y += title.size+2
    top = text_y+4
    lower = bottom-7
    split = (top+lower)//2
    left, right = x+pad, end-pad
    draw.line((left, split, right, split), fill=track)
    for row_y, row_end, key, direction in ((top, split-3, "net_up", "↑"), (split+3, lower, "net_down", "↓")):
        value, _, unit = metrics.get(key, {}).get("value", "—").partition(" ")
        row_h = row_end-row_y
        cy = (row_y+row_end)//2
        arrow = font(min(46, max(20, min(w//6, row_h//2))), True)
        arrow_span = round(draw.textlength(direction, font=arrow)) + 6
        face = font(max(17, min(88, round(row_h*.9))), True)
        unit_face = font(min(23, max(13, w//11)))
        unit_w = draw.textlength(unit, font=unit_face) if unit else 0
        suffix = 4+unit_w if unit else 0
        while face.size > 17 and draw.textlength(value, font=face)+suffix > right-left-arrow_span:
            face = font(face.size-1, True)
        value_w = draw.textlength(value, font=face)
        centered_text(draw, (left+(arrow_span-6)/2, cy), direction, arrow, accent)
        start = right-value_w-suffix
        glyph = draw.textbbox((0, 0), value, font=face, anchor="ls")
        baseline = round(cy-(glyph[1]+glyph[3])/2)
        draw.text((start, baseline), value, font=face, fill=ink, anchor="ls")
        if unit:
            draw.text((start+value_w+4, baseline), unit, font=unit_face, fill=subtle, anchor="ls")


def account_header(draw, x, y, right, account, accent, ink, subtle, size, indicator, show_remaining=False):
    """The title identifies the signed-in service; only a reported plan gets a badge."""
    end = right
    narrow = right-x < 190
    if indicator:
        face = font(12 if narrow else 14)
        draw.text((end, y+size//2), indicator, fill=subtle, font=face, anchor="rm")
        end -= round(draw.textlength(indicator, font=face)) + (4 if narrow else 12)
    plan = account.get("plan", "")
    if plan:
        face = font(min(13 if narrow else 18, size), True)
        name = fitted(draw, plan, face, (right-x)//3)
        width = round(draw.textlength(name, font=face)) + (8 if narrow else 15)
        draw.rounded_rectangle((end-width, y-2, end, y+size+2), radius=7, outline=accent, width=1)
        centered_text(draw, (end-width/2, y+size/2), name, face, ink)
        end -= width+(4 if narrow else 9)
    face = font(size, True)
    while face.size > 13 and draw.textlength(account["label"], font=face) > end-x:
        face = font(face.size-1, True)
    title = fitted(draw, account["label"], face, end-x)
    draw.text((x,y+(size-face.size)//2), title, font=face, fill=accent, anchor="lt")
    if show_remaining:
        note_x = x+round(draw.textlength(title, font=face))+9
        small = font(14)
        for note in ("剩余额度", "剩余"):
            if draw.textlength(note, font=small) <= end-note_x:
                draw.text((note_x,y+size//2), note, font=small, fill=subtle, anchor="lm")
                break


def quota_bar(draw, left, right, y, height, pct, accent, track):
    draw.rounded_rectangle((left, y, right, y+height-1), radius=height//2, fill=track)
    filled = round((right-left+1)*min(100, max(0, pct))/100)
    if filled:
        draw.rounded_rectangle((left, y, left+filled-1, y+height-1), radius=min(height, filled)//2, fill=accent)


def quota_ring(draw, center, diameter, pct, accent, track):
    # Supersample the edge for the small, high-contrast dials on the AMOLED panel.
    side = diameter*2
    bounds = (1, 1, side-2, side-2)
    stroke = 2*max(3, diameter//12)
    origin = (round(center[0]-diameter/2), round(center[1]-diameter/2))
    portion_filled = min(100, max(0, pct)) if pct is not None else 0
    for color, portion in ((track, 100), (accent, portion_filled)):
        if portion == 0:
            continue
        mask = Image.new("L", (side, side))
        painter = ImageDraw.Draw(mask)
        if portion == 100:
            painter.ellipse(bounds, outline=255, width=stroke)
        else:
            painter.arc(bounds, -90, -90+portion*3.6, fill=255, width=stroke)
        draw.bitmap(origin, mask.resize((diameter, diameter), Image.Resampling.LANCZOS), fill=color)


def styled_quota_value(draw, box, value, percent, style, accent, ink, track):
    left, top, right, bottom = box
    w, h = right-left, max(1, bottom-top)
    cx, cy = (left+right)//2, (top+bottom)//2
    if style == "ring":
        diameter = max(10, min(h-3, w-4, 196))
        quota_ring(draw, (cx,cy), diameter, percent, accent, track)
        value_text(draw, (cx,cy), value, diameter*.78, max(13, round(diameter*.32)), ink, min_size=9)
        return
    value_text(draw, (cx,cy), value, w, min(138, max(18, round(h*1.13)), max(18, round(w*.37))),
               ink if style == "ring" else accent)


def window_title(draw, x, y, label, width, size, fill, compact=False, remaining=False):
    group, separator, period = label.partition(" · ")
    if separator:
        group = {"gemini models": "Gemini", "claude and gpt models": "Claude/GPT"}.get(group.casefold(), group)
        label = f"{period} · {group}"
    face = font(size, not compact)
    # Keep the period and the model visible together in a quarter-screen tile.
    while face.size > 13 and draw.textlength(label, font=face) > width:
        face = font(face.size-1, not compact)
    if compact and remaining:
        named = f"{period}剩余 · {group}" if separator else f"{label}剩余"
        if draw.textlength(named, font=face) <= width:
            label = named
    draw.text((x,y), fitted(draw, label, face, width), fill=fill, font=face, anchor="lt")


def account_window(draw, box, window, accent, ink, subtle, track, compact, style="bar", *, show_remaining=True):
    x, y, right, bottom = box
    w, h = right-x, bottom-y
    pct = window.get("percent")
    value = f"{pct:g}%" if pct is not None else (window.get("detail") or "暂无数据")
    reset = window.get("reset", "")
    when = f"{reset} 重置" if reset else ""
    if style != "bar":
        title_size = min(18 if compact else 24, max(13, h//5))
        small = font(13 if compact or h < 80 else 18)
        if w >= 265 and h < 110:
            # On a shallow full-width row the reset and period fit beside the number.
            split = x+w//2
            window_title(draw, x, y+3, window["label"], split-x-6, title_size, subtle, compact, show_remaining and pct is not None)
            if when:
                draw.text((x,bottom-3), fitted(draw, when, small, split-x-6), font=small, fill=subtle, anchor="lb")
            value_box = (split, y, right, bottom)
        else:
            window_title(draw, x, y, window["label"], w, title_size, subtle, compact, show_remaining and pct is not None)
            value_bottom = bottom
            if when:
                draw.text((x,bottom), fitted(draw, when, small, w), font=small, fill=subtle, anchor="lb")
                value_bottom -= small.size+3
            value_box = (x, y+title_size+3, right, value_bottom)
        styled_quota_value(draw, value_box, value, pct, style, accent, ink, track)
        return
    if compact:
        # Two neighbouring windows share a service heading on a multi-account page.
        window_title(draw, x, y, window["label"], w, min(18, max(13, h//4)), subtle, True, show_remaining and pct is not None)
        if h >= 98:
            small = font(13)
            bar_y = bottom-(small.size+12 if when else 7)
            value_text(draw, ((x+right)//2, (y+19+bar_y)//2), value, w, min(48,h//3), ink)
            if pct is not None:
                quota_bar(draw, x, right, bar_y, 6, pct, accent, track)
            if when:
                draw.text((x,bottom), fitted(draw, when, small, w), fill=subtle, font=small, anchor="lb")
            return
        face = font(min(32, max(17, h//3)), True)
        value_width = round(draw.textlength(value, font=face))
        middle = y+h//2
        draw.text((x,middle), fitted(draw, value, face, w), fill=ink, font=face, anchor="lm")
        if pct is not None and right-x-value_width >= 16:
            quota_bar(draw, x+value_width+6, right, middle-2, 5, pct, accent, track)
        if when:
            small = font(13 if h < 70 else 15)
            draw.text((x,bottom), fitted(draw, when, small, w), fill=subtle, font=small, anchor="lb")
        return

    # Full-width rows keep label, remaining percentage and reset visible together.
    title_size = min(25, max(16, h//5))
    if h >= 120:
        window_title(draw, x, y, window["label"], w, title_size, subtle)
        value_y = (y+title_size + bottom-31)//2
        value_text(draw, ((x+right)//2, value_y), value, w, min(90, max(40, h//3)), ink)
    else:
        face = font(min(38, max(21, h//2)), True)
        shown = fitted(draw, value, face, w*.48)
        remaining_width = w-round(draw.textlength(shown, font=face))-9
        window_title(draw, x, y, window["label"], remaining_width, title_size, subtle)
        draw.text((right,y), shown, font=face, fill=ink, anchor="rt")
    bottom_text = font(14 if h < 80 else 18)
    bar_y = bottom - (bottom_text.size+12 if when else 7)
    if pct is not None:
        quota_bar(draw, x, right, bar_y, 5 if h < 80 else 8, pct, accent, track)
    if when:
        draw.text((x,bottom), fitted(draw, when, bottom_text, w), font=bottom_text, fill=subtle, anchor="lb")


def selected_windows(windows, item):
    default_style = item.get("style", "bar")
    rules = {rule["id"]: rule for rule in item.get("windowRules", ())}
    rank = {key: i for i, key in enumerate(rules)}
    ordered = sorted(windows, key=lambda win: rank.get(win.get("id"), len(rank))) if rules else windows
    selected = []
    for window in ordered:
        rule = rules.get(window.get("id"), {})
        if rule.get("visible", True):
            selected.append((window, rule.get("style", default_style)))
    return selected


def account_tile(draw, box, item, accounts, stamp, single, ink, subtle, surface, track):
    x, y, end, bottom = box
    provider = item["provider"]
    accent = ImageColor.getrgb(item.get("color", PROVIDER_COLORS[provider]))
    account = accounts.get(provider) or {"label": PROVIDERS[provider], "windows": [], "status": "正在读取额度"}
    narrow = end-x < 255
    label = item.get("label") or (SHORT_PROVIDER_NAMES[provider] if narrow else account["label"])
    windows = selected_windows(account["windows"], item)
    has_rings = any(style == "ring" for _, style in windows)
    grid = single and has_rings and (len(windows) >= 3 or (len(windows) == 2 and end-x > bottom-y))
    header_size = 29 if single else min(19 if narrow else 22, max(17, (bottom-y)//5))
    if grid:
        header_size = 25
    pad = 15 if single else 11
    left, right = x+pad, end-pad
    draw.rounded_rectangle(box, radius=15, fill=surface)
    header_y = y+(13 if single else 7)
    body_y = header_y + header_size + (10 if grid else 38 if single else 7)
    body_end = bottom-(13 if single else 7)
    body_h = body_end-body_y
    columns = 2 if grid or (not single and not narrow) else 1
    if single:
        row_capacity = 2 if grid else 4
    else:
        # Reserve enough room for a real percentage inside every ring, including in landscape.
        row_capacity = 2 if body_h >= (220 if has_rings else 116) else 1
    capacity = columns*row_capacity
    batches = max(1, (len(windows)+capacity-1)//capacity)
    batch = int(stamp.timestamp()//8) % batches
    visible = windows[batch*capacity:(batch+1)*capacity]
    indicator = f"{batch+1}/{batches}" if batches > 1 else ""
    account_header(draw, left, header_y, right, dict(account, label=label), accent, ink, subtle, header_size, indicator, grid)
    if not visible:
        message = "未选择展示额度" if account["windows"] else account.get("status") or "暂无额度数据"
        face = font(22 if single else 16)
        max_lines = max(1, min(3, body_h//(face.size+4)))
        lines = wrapped(draw, message, face, right-left, max_lines)
        text_y = (body_y+body_end - len(lines)*(face.size+4))//2
        for line in lines:
            draw.text((left,text_y), line, font=face, fill=subtle, anchor="lt")
            text_y += face.size+4
        return
    if single and not grid:
        draw.text((left,header_y+header_size+7), "API 余额" if provider == "deepseek" else "剩余额度", fill=subtle, font=font(17), anchor="lt")
    cols = min(columns, len(visible))
    rows = (len(visible)+cols-1)//cols
    for i, (win, style) in enumerate(visible):
        row, col = divmod(i, cols)
        row_y = body_y + body_h*row//rows
        row_end = body_y + body_h*(row+1)//rows
        if row > 0 and col == 0:
            draw.line((left,row_y,right,row_y), fill=track)
        start = left if col == 0 else (left+right)//2 + 8
        stop = right if col == cols-1 else (left+right)//2 - 8
        account_window(draw, (start, row_y+(7 if row else 0), stop, row_end-(7 if row < rows-1 else 0)),
                       win, accent, ink, subtle, track, not single or grid, style, show_remaining=not single)


def weather_icon(draw, cx, cy, code, day, surface, ink):
    # The text colour already accounts for the user's card background as well as the light theme.
    dark_surface = sum(ink) > 3*128
    if code <= 2:
        sx, sy = (cx-13, cy-12) if code else (cx, cy)
        if day:
            amber = "#ffb34d" if dark_surface else "#dc801c"
            for i in range(8):
                angle = i * math.pi / 4
                dx, dy = math.cos(angle), math.sin(angle)
                draw.line((sx+dx*24, sy+dy*24, sx+dx*31, sy+dy*31), fill=amber, width=3)
            draw.ellipse((sx-18, sy-18, sx+18, sy+18), fill=amber)
            draw.ellipse((sx-16, sy-16, sx+15, sy+14), fill="#ffda72" if dark_surface else "#ffc955")
        else:
            draw.ellipse((sx-18, sy-18, sx+18, sy+18), fill="#bfafff" if dark_surface else "#8467c4")
            draw.ellipse((sx-6, sy-23, sx+21, sy+3), fill=surface)
            draw.polygon([(sx+19,sy-23),(sx+21,sy-18),(sx+25,sy-16),(sx+21,sy-14),
                          (sx+19,sy-10),(sx+17,sy-14),(sx+13,sy-16),(sx+17,sy-18)], fill="#e9b987")
        if code == 0:
            return
    cloud = "#b1d2ec" if dark_surface else "#8bb2d1"
    shadow = "#708cae" if dark_surface else "#527799"
    if code >= 95:
        cloud = "#acb5dc" if dark_surface else "#8d99c0"
        shadow = "#69759c" if dark_surface else "#5e6c95"
    for offset, color in ((3,shadow),(0,cloud)):
        y = cy+offset
        draw.ellipse((cx-28,y-7,cx-3,y+16), fill=color)
        draw.ellipse((cx-17,y-20,cx+17,y+14), fill=color)
        draw.ellipse((cx+4,y-8,cx+29,y+16), fill=color)
        draw.rounded_rectangle((cx-24,y+2,cx+24,y+16), radius=6, fill=color)
    if code in (45, 48):
        mist = "#84c8c1" if dark_surface else "#4b938b"
        for dy in (23, 29):
            draw.rounded_rectangle((cx-20,cy+dy,cx+19,cy+dy+2), radius=1, fill=mist)
    elif code >= 95:
        draw.polygon([(cx,cy+11),(cx-8,cy+26),(cx,cy+25),(cx-3,cy+37),(cx+12,cy+19),(cx+4,cy+20)],
                     fill="#ffc35c" if dark_surface else "#e49321")
        if code in (96,99):
            for dx in (-16,18):
                draw.ellipse((cx+dx-2,cy+23,cx+dx+2,cy+27), fill="#7bc9dd")
    elif code in (71,73,75,77,85,86):
        ice = "#9ceef5" if dark_surface else "#288ca9"
        for dx in (-15,0,15):
            x, y = cx+dx, cy+28
            draw.line((x,y-4,x,y+4), fill=ice, width=2)
            draw.line((x-3,y-2,x+3,y+2), fill=ice, width=2)
            draw.line((x-3,y+2,x+3,y-2), fill=ice, width=2)
    elif code >= 51:
        rain = "#60b6ff" if dark_surface else "#267db9"
        length = 4 if code < 61 else 9
        for dx in (-15,0,15):
            draw.line((cx+dx+2,cy+23,cx+dx+2-length//2,cy+23+length), fill=rain, width=3)


def weather_page(draw, width, height, weather, ink, subtle, surface, track):
    x, y, right, bottom = tile_boxes(width, height, 1)[0]
    draw.rounded_rectangle((x,y,right,bottom), radius=17, fill=surface)
    left, end = x+20, right-20
    place = weather.get("location") or {}
    name = place.get("name") or "天气"
    draw.text((left,y+17), fitted(draw,name,font(27,True),end-left), font=font(27,True), fill=ink, anchor="lt")
    if weather.get("status") not in ("ready", "stale"):
        middle = (y+bottom)//2
        status = weather.get("status", "unconfigured")
        title, note = {"loading": ("正在获取天气", "联网后自动更新"), "error": ("天气暂不可用", "稍后会自动重试")}.get(
            status, ("等待定位", "可在电脑端允许定位或选择城市"))
        weather_icon(draw, width//2,middle-55,2,True,surface,ink)
        centered_text(draw,(width//2,middle+15),title,font(29,True),ink)
        centered_text(draw,(width//2,middle+57),note,font(18),subtle)
        return
    split = y + (bottom-y)*51//100
    center_y = (y+59+split-10)//2
    value = f"{weather['temperature']:.0f}°"
    value_text(draw,(left+(end-left)*.26,center_y),value,(end-left)*.53,min(99,split-y-70),ink)
    icon_x = round(left+(end-left)*.77)
    weather_icon(draw,icon_x,center_y-16,weather["code"],weather["day"],surface,ink)
    value_text(draw,(icon_x,center_y+36),weather["condition"],2*(end-icon_x),19,ink,min_size=14)
    draw.line((left,split,end,split),fill=track,width=2)
    items = (("今日低 / 高",f"{weather['low']:.0f}° / {weather['high']:.0f}°"),
             ("体感温度",f"{weather['feels']:.0f}°"), ("湿度",f"{weather['humidity']:.0f}%"),
             ("风速",f"{weather['wind']:g} km/h"))
    row_h = (bottom-31-split)//2
    for i,(label,val) in enumerate(items):
        col, row = i%2, i//2
        tx, ty = left+col*((end-left)//2+7), split+row*row_h+7
        draw.text((tx,ty),label,font=font(15),fill=subtle,anchor="lt")
        cell_width = (end-left)//2-7
        face = font(min(34,row_h-23),True)
        while face.size > 12 and draw.textlength(val,font=face) > cell_width:
            face = font(face.size-1,True)
        draw.text((tx,ty+20),fitted(draw,val,face,cell_width),font=face,fill=ink,anchor="lt")
    observed = weather["observed"].replace("T"," ")[5:]
    when = observed + (" · 上次天气" if weather["status"] == "stale" else " 更新")
    draw.text((left,bottom-10),when,font=font(13),fill=subtle,anchor="lb")
    draw.text((end,bottom-10),"Open-Meteo",font=font(13),fill=subtle,anchor="rb")


def render(layout, metrics, stamp, page=0, rotation=0, accounts=None, weather=None, theme="dark"):
    width, height = SIZE[::-1] if rotation in (90,270) else SIZE
    pages = len(layout["pages"])
    page %= pages
    selected = layout["pages"][page]
    if theme == "light":
        base, surface, ink = WHITE, LIGHT_TILE, LIGHT_INK
    else:
        base = ImageColor.getrgb(selected["background"])
        light_bg = sum(v*w for v,w in zip(base, (.2126,.7152,.0722))) >= 132
        ink = (12,20,25) if light_bg else (244,248,246)
        surface = blend(base, ink, .07)
    image = Image.new("RGB", (width,height), base)
    draw = ImageDraw.Draw(image)
    subtle = blend(surface, ink, .77)
    track = blend(surface, ink, .19)
    # A small pull handle leaves the instrument area free for user-selected content.
    draw.rounded_rectangle((width//2-16, 5, width//2+16, 8), radius=2, fill=track)
    if selected["type"] == "weather":
        weather_page(draw,width,height,weather or {},ink,subtle,surface,track)
        cards = []
    elif selected["type"] == "accounts":
        cards = [{"provider": p, **selected.get("overrides", {}).get(p, {})} for p in selected["providers"]]
    else:
        cards = selected["items"] if selected["type"] == "mixed" else selected["cards"]
    for box, card in zip(tile_boxes(width,height,len(cards)), cards):
        if "provider" in card:
            account_tile(draw, box, card, accounts or {}, stamp, len(cards)==1, ink, subtle, surface, track)
            continue
        draw.rounded_rectangle(box, radius=15, fill=surface)
        accent = ImageColor.getrgb(card["color"])
        if card["metric"] == "network":
            network_tile(draw, box, card, metrics, accent, ink, subtle, track)
            continue
        metric = metrics[card["metric"]]
        if card["metric"] in ("cpu","ram","disk") and metric["value"] != "—" and metric["percent"] is not None:
            resource_tile(image,box,card,metric,accent,surface,ink,subtle)
        else:
            reading_tile(draw,box,card,metric,accent,ink,subtle,track)
    if pages > 1:
        widths = [21 if i == page else 7 for i in range(pages)]
        left = (width - sum(widths) - (pages-1)*6)//2
        for i, length in enumerate(widths):
            draw.rounded_rectangle((left,height-17,left+length-1,height-12), radius=3, fill=ink if i == page else track)
            left += length+6
    return image


_RED_HIGH = [v & 0xf8 for v in range(256)]
_GREEN_HIGH = [v >> 5 for v in range(256)]
_GREEN_LOW = [(v << 3) & 0xe0 for v in range(256)]
_BLUE_LOW = [v >> 3 for v in range(256)]


def _rgb565_bands(image):
    red, green, blue = (image if image.mode == "RGB" else image.convert("RGB")).split()
    high = ImageChops.add(red.point(_RED_HIGH), green.point(_GREEN_HIGH))
    low = ImageChops.add(green.point(_GREEN_LOW), blue.point(_BLUE_LOW))
    return high, low


def encode_frame(image):
    """PackBits-style runs over big-endian RGB565 pixels, including row boundaries."""
    return _encode_words(Image.merge("LA", _rgb565_bands(image)).tobytes())


def encode_themed_frame(dark, light):
    """A common raster of palette indices, each referencing the two true RGB565 colours."""
    # Build a combined key from both rendered colours, including both backgrounds'
    # antialiasing. A user accent may equal another element's colour in just one theme.
    bands = (*_rgb565_bands(dark), *_rgb565_bands(light))
    pairs = memoryview(Image.merge("RGBA", bands).tobytes()).cast("I")
    colors = dict.fromkeys(pairs)
    if len(colors) > 65535:
        raise ValueError("画面的颜色组合过多")
    ids = {key: i for i, key in enumerate(colors)}
    table = array("I", colors).tobytes()
    indices = array("H", map(ids.__getitem__, pairs))
    if sys.byteorder == "little":
        indices.byteswap()
    return b"THM1" + len(colors).to_bytes(2, "big") + table + _encode_words(indices.tobytes())


def _encode_words(data):
    raw = memoryview(data)
    pixels = raw.cast("H")
    result = bytearray()
    i, total = 0, len(pixels)
    while i < total:
        end = i + 1
        limit = min(total, i + 128)
        while end < limit and pixels[end] == pixels[i]:
            end += 1
        if end - i >= 2:
            result.append(0x80 | (end - i - 1))
            result.extend(raw[2*i:2*i+2])
        else:
            while end < limit and (end + 1 == total or pixels[end] != pixels[end + 1]):
                end += 1
            result.append(end - i - 1)
            result.extend(raw[2*i:2*end])
        i = end
    return bytes(result)
