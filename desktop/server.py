import argparse
import copy
from datetime import datetime
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import ai_quota, deepseek, extra_quota, startup
from .accounts import PREFIXES, PROVIDERS, account_summary
from .display import DEFAULT_LAYOUT, encode_frame, render, validate_layout
from .followers import FollowerPool
from .metrics import LABELS, Machine, metric, quota_metric
from .minimax_credentials import MiniMaxCredentials
from .transport import DEFAULT_CONNECTION, DISPLAY_VALUES, PageUnavailable, PanelLink, enumerate_ports, validate_connection
from .screen import ScreenReader
from .scene import gesture_slots
from .weather import WeatherFeed, search_cities


RESOURCES = Path(__file__).resolve().parent
UNCHANGED = object()


def default_directory():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PanelStudio"


def page_versions(layout, metrics, accounts, stamp, weather=None):
    """Only changes to a page's own inputs can require fresh portrait or landscape pixels."""
    versions = []
    for page in layout["pages"]:
        if page["type"] == "weather":
            versions.append([weather])
            continue
        if page["type"] == "accounts":
            cards = [{"provider": provider} for provider in page["providers"]]
        else:
            cards = page["items"] if page["type"] == "mixed" else page["cards"]
        inputs = []
        for card in cards:
            if "provider" in card:
                account = accounts.get(card["provider"]) or {}
                inputs.append(account)
                # Account tiles with overflow can display a different batch every eight seconds.
                if len(account.get("windows", ())) > (4 if len(cards) == 1 else 1):
                    inputs.append(int(stamp.timestamp() // 8))
            elif card["metric"] == "network":
                inputs.extend((metrics.get("net_up"), metrics.get("net_down")))
            else:
                inputs.append(metrics.get(card["metric"]))
        versions.append(inputs)
    return versions


def send_page_data(link, conn, key, generation, layout, metrics, accounts, weather, page):
    from .display import encode_themed_frame

    stamp = datetime.now()
    versions = page_versions(layout, metrics, accounts, stamp, weather)

    def frame(index, rotation):
        return encode_frame(render(layout, metrics, stamp, index, rotation=rotation, accounts=accounts, weather=weather))

    def themed_frame(index, rotation):
        options = dict(rotation=rotation, accounts=accounts, weather=weather)
        dark = render(layout, metrics, stamp, index, theme="dark", **options)
        light = render(layout, metrics, stamp, index, theme="light", **options)
        return encode_themed_frame(dark, light)

    return link.send_pages(conn, key, generation, len(layout["pages"]), page, frame,
                           versions=versions, themed_frame=themed_frame)


class Studio:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.settings = directory / "settings.json"
        self.lock = threading.RLock()
        self.config_guard = threading.Lock()
        self.screen_reader = ScreenReader()
        self.stop = threading.Event()
        self.refresh = threading.Event()
        self.weather = WeatherFeed(directory, self.refresh)
        self.link = PanelLink()
        self.followers = FollowerPool(self._push_follower)
        # Wi-Fi can send a view command while the page uploader is rendering the next page.
        # USB has a single byte stream and continues to use the shared PanelLink.
        self.wifi_controls = PanelLink()
        self.wifi_layers = PanelLink()
        self.minimax_credentials = MiniMaxCredentials(directory)
        self.deepseek_credentials = deepseek.DeepSeekCredentials(directory)
        self.key_stores = {"minimax": self.minimax_credentials, "deepseek": self.deepseek_credentials}
        self.key_edits = {provider: threading.Lock() for provider in self.key_stores}
        self.key_revisions = dict.fromkeys(self.key_stores, 0)
        self.key_wakeups = {provider: threading.Event() for provider in self.key_stores}
        self.changed = time.monotonic()
        self.revision = 0
        self.generation = secrets.randbits(32)
        self.usb_inventory = []
        self.usb_identity = None
        self.devices = {}
        self.selected_device_id = self.last_device_id = None
        self.verified_usb = {}
        self.usb_retry = {}
        self.control_epoch = secrets.randbits(32)
        self.auto_discover_usb = not self.settings.exists()
        self.registry_dirty = False
        if self.settings.exists():
            saved = json.loads(self.settings.read_text("utf-8"))
            self.key = saved["key"]
            if not isinstance(self.key, str) or not re.fullmatch("[0-9a-f]{32}", self.key):
                raise ValueError("配对配置损坏，请备份 settings.json 后重新配对")
            self.layout = validate_layout(saved["layout"], LABELS)
            self.connection = validate_connection(saved["connection"])
            for board, entry in saved.get("devices", {}).items():
                if re.fullmatch("[0-9a-f]{12}", board) and isinstance(entry, dict):
                    address = validate_connection({"mode":"preview","host":entry.get("host",""),"port":entry.get("port","")})
                    self.devices[board] = dict(port=address["port"],host=address["host"],usbIdentity=entry.get("usbIdentity"))
            self.last_device_id = saved.get("lastDeviceId") if saved.get("lastDeviceId") in self.devices else None
            self.selected_device_id = self.last_device_id if self.connection["mode"] != "preview" else None
            self.auto_discover_usb = saved.get("autoDiscoverUsb") is True and self.connection["mode"] == "preview"
            self.usb_identity = saved.get("usbIdentity") if self.connection["mode"] == "usb" else None
            if self.layout != saved["layout"]:
                self._save(self.layout, self.connection, self.usb_identity, self.auto_discover_usb)
        else:
            self.key = secrets.token_hex(16)
            self.layout = copy.deepcopy(DEFAULT_LAYOUT)
            self.connection = DEFAULT_CONNECTION.copy()
            self._save(self.layout, self.connection, None, self.auto_discover_usb)
        self.metrics = {k: metric(k) for k in LABELS}
        self.accounts = {provider: account_summary(provider, {}) for provider in PROVIDERS}
        self.status = self.initial_status()
        self.ports = []
        self.workers = []

    def initial_status(self):
        msg = "仅在电脑预览" if self.connection["mode"] == "preview" else "正在连接小屏"
        if self.auto_discover_usb:
            msg = "等候首次通过 USB 接入小屏"
        phase = "searching" if self.auto_discover_usb else "preview" if self.connection["mode"] == "preview" else "switching"
        return {"connected": False, "connectionState":phase, "message": msg, "deviceIp": "", "paged": False, "settings": None,
                "lastAckAt": None, "lastProbeAt": None, "lastPaintAt": None, "staleAfterSeconds": 15, "display": None}

    def tray_status(self):
        with self.lock:
            status, conn = self.status, self.connection
            phase = status.get("connectionState")
            board = f" · 小屏 {self.selected_device_id[-6:].upper()}" if self.selected_device_id else ""
            last_seen = max(status.get("lastProbeAt") or 0, status.get("lastAckAt") or 0)
            fresh = last_seen > 0 and time.time() - last_seen <= (status.get("staleAfterSeconds") or 15)
            if phase == "connected" and status["connected"] and fresh:
                route = f"USB · {conn['port']}" if conn["mode"] == "usb" else f"Wi-Fi · {conn['host']}"
                return f"小屏工作台{board} · 已连接 {route}", False
            if phase == "preview":
                return "小屏工作台 · 仅在电脑预览", False
            tip = {
                "switching": "正在连接或切换线路",
                "searching": "正在查找 USB 小屏",
                "connected": "设备回报超时" if last_seen else "等待小屏确认",
            }.get(phase, "小屏已断开，正在重连")
            return f"小屏工作台{board} · {tip}", True

    def _save(self, layout, conn, identity, discover, last_device=UNCHANGED):
        tmp = self.settings.with_suffix(".tmp")
        saved = dict(key=self.key, layout=layout, connection=conn, usbIdentity=identity, autoDiscoverUsb=discover,
                     devices=self.devices, lastDeviceId=self.last_device_id if last_device is UNCHANGED else last_device)
        tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.settings)
        self.registry_dirty = False

    def _apply_target(self, layout, conn, identity, discover, *, new_layout=True, board=UNCHANGED):
        last = self.last_device_id if board is UNCHANGED or conn["mode"] == "preview" else board
        self._save(layout, conn, identity, discover, last)
        if board is not UNCHANGED:
            self.selected_device_id = board
        self.last_device_id = last
        self.link.close()
        self.layout, self.connection = layout, conn
        self.usb_identity, self.auto_discover_usb = identity, discover
        self.revision += 1
        if new_layout:
            self.generation = secrets.randbits(32)
        self.control_epoch += 1
        self.changed = time.monotonic()
        self.status = self.initial_status()
        self.screen_reader.invalidate()
        self.refresh.set()
        return self.generation

    def update(self, field, value):
        with self.config_guard, self.link.guard, self.lock:
            if field == "layout":
                return self._apply_target(validate_layout(value, LABELS), self.connection, self.usb_identity, self.auto_discover_usb)
            self._check_control(value)
            conn = validate_connection(value)
            known = self.verified_usb.get(conn["port"]) if conn["mode"] == "usb" else None
            if conn["mode"] == "wifi":
                matches = [board for board, entry in self.devices.items() if entry["host"] == conn["host"]]
                if len(matches) > 1:
                    raise ValueError("多块小屏记录过此地址，请从设备列表选择")
                known = matches[0] if len(matches) == 1 else None
            if known:
                return self._select(known)
            return self._apply_target(self.layout, conn, None, False, new_layout=False, board=None)

    def _check_control(self, data, *, exclusive=False):
        if exclusive and len(self.devices) > 1 and not {"controlEpoch","deviceId"} <= data.keys():
            raise OSError("已检测到多块小屏，请通过最新工作台操作当前设备")
        if (("controlEpoch" in data and data["controlEpoch"] != self.control_epoch) or
            ("deviceId" in data and data["deviceId"] != self.selected_device_id)):
            raise OSError("控制目标已切换，请刷新设备后重试")

    def _bound(self):
        if self.selected_device_id:
            return {**self.connection, "deviceId": self.selected_device_id}
        return self.connection

    def device_target(self, board):
        with self.lock:
            entry = self.devices.get(board)
            if not entry:
                return None
            ports = [p for p, b in self.verified_usb.items() if b == board]
            if len(ports) == 1:
                return dict(mode="usb",port=ports[0],host=entry["host"],deviceId=board)
            if entry["host"]:
                return dict(mode="wifi",port=entry["port"],host=entry["host"],deviceId=board)
            return None

    def _select(self, board):
        entry = self.devices[board]
        target = self.device_target(board)
        if not target:
            target = dict(mode="usb",port=entry["port"],host="")
        conn = validate_connection(target)
        if board == self.selected_device_id and conn == self.connection:
            return self.generation
        return self._apply_target(self.layout, conn, entry.get("usbIdentity"), False, new_layout=False, board=board)

    def select_device(self, data):
        if "id" not in data:
            raise ValueError("请选择需要控制的小屏")
        with self.config_guard, self.link.guard, self.lock:
            self._check_control(data)
            board = data["id"]
            if board is None:
                attached = [self.verified_usb[port] for port in sorted(self.verified_usb,key=lambda p:int(p[3:]))]
                preferred = self.selected_device_id or self.last_device_id
                board = (preferred if preferred in attached else attached[0]) if attached else preferred
                if not board:
                    return self._apply_target(self.layout,DEFAULT_CONNECTION.copy(),None,True,new_layout=False,board=None)
            if not isinstance(board, str) or board not in self.devices:
                raise ValueError("未找到该小屏")
            return self._select(board)

    def _remember(self, board, *, port=None, host=None, identity=None):
        before = self.devices.get(board)
        entry = dict(before or {"port":"","host":"","usbIdentity":None})
        if port:
            entry.update(port=port, usbIdentity=identity)
            self.verified_usb[port] = board
        if host:
            entry["host"] = host
        self.devices[board] = entry
        self.registry_dirty |= before != entry
        return before != entry

    def _persist_registry(self):
        if self.registry_dirty:
            try:
                self._save(self.layout,self.connection,self.usb_identity,self.auto_discover_usb)
            except OSError:
                pass  # Keep the live connection; the next discovery or heartbeat retries.

    def usb_failed(self, conn):
        with self.lock:
            if conn["mode"] == "usb" and conn.get("deviceId") and self.verified_usb.get(conn["port"]) == conn["deviceId"]:
                self.verified_usb.pop(conn["port"], None)
                self.usb_retry[conn["port"]] = time.monotonic() + 4
                self.refresh.set()

    def note_follower_address(self, board, conn, address):
        if conn["mode"] == "usb" and address:
            with self.lock:
                if board in self.devices and self.verified_usb.get(conn["port"]) == board:
                    self._remember(board, host=address)
                    self._persist_registry()

    def state(self):
        with self.lock:
            devices = []
            for board, entry in self.devices.items():
                selected = board == self.selected_device_id
                live = (dict(connected=self.status["connected"],mode=self.connection["mode"] if self.status["connected"] else None,
                             lastProbeAt=self.status["lastProbeAt"]) if selected else self.followers.status(board))
                devices.append(dict(id=board,port=entry["port"],host=entry["host"],usbPresent=board in self.verified_usb.values(),
                                    selected=selected,**live))
            return dict(layout=self.layout, connection=self.connection, status=self.status, generation=self.generation,
                        devices=devices, selectedDeviceId=self.selected_device_id, controlEpoch=self.control_epoch,
                        metrics=self.metrics.copy(), accounts=self.accounts.copy(), ports=self.ports, autoDiscoverUsb=self.auto_discover_usb,
                        weather=self.weather.snapshot(), screenSync=self.screen_reader.activity())

    def _check_screen(self, generation):
        if self.connection["mode"] == "preview" or not self.status["connected"]:
            raise OSError("请先连接小屏")
        if "mirror" not in (self.status.get("display") or {}):
            raise OSError("请使用支持真机镜像的固件")
        if generation != self.generation:
            raise ValueError("屏幕布局已更新，请等待最新画面")

    def screen_target(self, requested):
        with self.lock:
            generation = self.generation
            self._check_screen(generation if requested is None else requested)
            return self.screen_reader.bind(self._bound(),self.key,generation,self.link.delivery,self.link,
                                           bool(self.status["display"].get("scene")))

    def read_screen(self, requested, etag=None, wait=False, full=False, calibrate=False, fresh=False):
        target = self.screen_target(requested)
        frame = self.screen_reader.latest(target,etag,wait,full,calibrate,fresh)
        with self.lock:
            self._check_screen(target[3])
        return frame

    def gesture_version(self, frame):
        with self.lock:
            display = self.status.get("display") or {}
            if not display.get("settingsLayer") or frame.stamp.generation != self.generation:
                return None
            slots = gesture_slots(frame.stamp, self.link.delivery)
            # Bytes cache their Python hash. Neighbour readiness and changed payloads
            # invalidate this token without coupling it to each OLED animation frame.
            inputs = (frame.boot, self.generation, frame.stamp.page, frame.stamp.theme, frame.stamp.rotation,
                      display.get("settingsStamp"), *slots.values())
            return f"{hash(inputs) & 0xffffffffffffffff:016x}"

    def gesture_layers(self, requested, page, rotation, theme, cached=False):
        with self.lock:
            target = self.screen_target(requested)
            display = self.status.get("display") or {}
            if not display.get("settingsLayer"):
                raise ValueError("小屏固件尚未支持手势图层预取")
            conn, key = self._bound(), self.key
            link = self.wifi_layers if conn["mode"] == "wifi" else self.link
            stamp = display.get("settingsStamp")
        read_sheet = None if cached else lambda since: link.settings_layer(conn, key, since)
        return self.screen_reader.gesture_layers(target, page, rotation, theme, stamp, read_sheet)

    def screen_control(self, data):
        target = validate_connection(data.get("target"))
        gen, action = data.get("generation"), data.get("action")
        if type(gen) is not int or not 0 <= gen <= 0xffffffff:
            raise ValueError("请使用真机画面上的控件")
        deadline = time.monotonic()+4
        while True:
            try:
                self._screen_action(target,gen,action,data)
                self.screen_reader.interaction()
                break
            except PageUnavailable:
                if action != "page" or time.monotonic() >= deadline:
                    raise
                self.refresh.set()
                self.stop.wait(.16)
        self.refresh.set()

    def gesture_start(self, data):
        target = validate_connection(data.get("target"))
        gen = data.get("generation")
        with self.lock:
            self._check_control(data, exclusive=True)
            if type(gen) is not int:
                raise ValueError("请使用当前小屏画面")
            self._check_screen(gen)
            conn = self.connection
            if target["mode"] != "usb" or conn["mode"] != "usb" or conn["port"] != target["port"]:
                raise ValueError("USB 连接已变化")
            self.link.prefer_usb_interaction(conn, gen)

    def _screen_action(self, target, gen, action, data):
        with self.config_guard:
            with self.lock:
                self._check_control(data, exclusive=True)
                self._check_screen(gen)
                conn = self._bound()
                address = "host" if conn["mode"] == "wifi" else "port"
                if target["mode"] != conn["mode"] or target[address] != conn[address]:
                    raise ValueError("连接目标已变更，请等待新设备的画面")
                if action == "page" and type(data.get("page")) is int and 0 <= data["page"] < len(self.layout["pages"]):
                    args = f"page {data['page']}"
                elif action == "drawer" and type(data.get("open")) is bool:
                    args = "settings 0" if data["open"] else "data 0"
                elif action == "tap":
                    x, y, rot = (data.get(k) for k in ("x","y","rotation"))
                    width,height = (448,368) if rot in (90,270) else (368,448)
                    if (any(type(v) is not int for v in (x,y,rot)) or rot not in DISPLAY_VALUES["rotation"]
                            or not 0 <= x < width or not 0 <= y < height):
                        raise ValueError("触点不在真机当前屏幕内")
                    args = f"tap {x} {y} {rot}"
                else:
                    raise ValueError("请选择有效的页面或屏幕操作")
            try:
                control = self.wifi_controls if conn["mode"] == "wifi" else self.link
                self.link.prefer_usb_interaction(conn, gen)
                control.remote_view(conn,self.key,gen,args)
                self.link.prefer_usb_interaction(conn, gen)
            except PageUnavailable:
                if action == "page":
                    with self.link.guard:
                        if self.link.delivery:
                            self.link.delivery.requested_page = data["page"]
                raise

    def minimax_connection(self):
        try:
            saved = self.minimax_credentials.get()
        except OSError:
            return dict(saved=True, region="cn", source="saved", warning="本机密钥读取失败，请重新填写或移除")
        if saved:
            return dict(saved=True, region=saved[0], source="saved")
        region = os.environ.get("MINIMAX_TOKEN_PLAN_REGION", "cn").lower()
        source = "none"
        if os.environ.get("MINIMAX_TOKEN_PLAN_KEY", "").strip():
            source = "env"
        elif extra_quota._mmx_command():
            source = "cli"
        return dict(saved=False, region=region if region in extra_quota.MINIMAX_ENDPOINTS else "cn", source=source)

    def connect_minimax(self, region, key):
        if isinstance(key, str):
            key = key.strip()
        return self._connect_quota_key("minimax", extra_quota.fetch_minimax, region, key)

    def deepseek_connection(self):
        try:
            saved = self.deepseek_credentials.get()
        except OSError:
            return dict(saved=True, source="saved", warning="本机密钥读取失败，请重新填写或移除")
        source = "saved" if saved else "env" if os.environ.get("DEEPSEEK_API_KEY", "").strip() else "none"
        return dict(saved=bool(saved), source=source)

    def connect_deepseek(self, key):
        return self._connect_quota_key("deepseek", deepseek.fetch_balance, key)

    def _connect_quota_key(self, provider, fetch, *fields):
        with self.key_edits[provider]:
            readings = fetch(*fields)
            self.key_stores[provider].save(*fields)
            with self.lock:
                self.key_revisions[provider] += 1
                self._record_quota((provider,), readings)
                account = self.accounts[provider]
        return dict(ok=True, account=account, message=f"{PROVIDERS[provider]} 已验证并连接")

    def disconnect_minimax(self):
        return self.disconnect_quota_key("minimax")

    def disconnect_quota_key(self, provider):
        with self.key_edits[provider]:
            self.key_stores[provider].clear()
            with self.lock:
                self.key_revisions[provider] += 1
                self._record_quota((provider,), {}, "正在检查本机其他接入方式")
        self.key_wakeups[provider].set()
        message = f"已移除工作台保存的 {PROVIDERS[provider]} 密钥"
        if provider == "deepseek" and os.environ.get("DEEPSEEK_API_KEY", "").strip():
            message += "，现在使用 DEEPSEEK_API_KEY 环境变量"
        return dict(ok=True, message=message)

    def set_display(self, changes):
        target = None
        meta = {}
        if isinstance(changes, dict) and ("target" in changes or "changes" in changes):
            if not {"target","changes"} <= changes.keys() <= {"target", "changes", "generation","deviceId","controlEpoch"}:
                raise ValueError("请提供目标小屏和需要修改的设置")
            target = validate_connection(changes["target"])
            if target["mode"] == "preview":
                raise ValueError("请选择已连接的小屏")
            meta, changes = changes, changes["changes"]
        with self.config_guard, self.link.guard:
            with self.lock:
                self._check_control(meta, exclusive=True)
                if "generation" in meta and meta["generation"] != self.generation:
                    raise OSError("布局已切换，请刷新设备后重试")
                conn = self._bound()
                if self.selected_device_id and not self.status["connected"]:
                    raise OSError("小屏已断开连接")
                if target:
                    address_key = "port" if target["mode"] == "usb" else "host"
                    if conn["mode"] != target["mode"] or conn[address_key] != target[address_key]:
                        raise OSError("连接已切换，请读取新小屏的设置后再调整")
            settings = self.link.set_display(conn, self.key, changes)
            with self.lock:
                if self._bound() != conn:
                    raise OSError("连接已切换，请刷新设备设置")
                self.status = {**self.status, "settings": settings, "paged": True}
            return settings

    def start(self):
        tasks = [(self._sample, ()), (self._push, ()), (self._ports, ()), (self._sync_followers, ()), (self.weather.run, (self.stop,)),
                 (self._quota, (ai_quota.read_quotas, ("codex", "claude"))),
                 (self._quota, (extra_quota.read_antigravity, ("antigravity",))),
                 (self._poll_key_quota, ("minimax", extra_quota.read_minimax)),
                 (self._poll_key_quota, ("deepseek", deepseek.read_balance))]
        for target, args in tasks:
            thread = threading.Thread(target=target, args=args, daemon=True)
            thread.start()
            self.workers.append(thread)

    def wifi_setup(self, data, scan):
        with self.config_guard:
            with self.lock:
                self._check_control(data, exclusive=True)
                board, port = self.selected_device_id, data.get("port")
                if board and self.verified_usb.get(port) != board:
                    raise OSError("请选择当前控制小屏的已连接 USB 串口")
                if "generation" in data and data["generation"] != self.generation:
                    raise OSError("布局已更新，请刷新设备后重试")
            if scan:
                return self.link.scan_wifi(port, board)
            self.link.provision(port,data.get("ssid"),data.get("password"),self.key,board)

    def _ports(self):
        while not self.stop.is_set():
            try:
                self._update_usb_ports(enumerate_ports())
            except (ValueError, OSError):
                pass  # A port may disappear or be in use; retry after the next inventory.
            self.stop.wait(1)

    def _update_usb_ports(self, ports):
        with self.lock:
            previous = {p["id"]:p["identity"] for p in self.usb_inventory}
            inventory = {p["id"]:p["identity"] for p in ports}
            for port in set(previous) | set(self.verified_usb):
                if port not in inventory or previous.get(port) != inventory[port]:
                    self.verified_usb.pop(port, None)
                    self.usb_retry.pop(port, None)
            self.ports = [{k: p[k] for k in ("id", "label")} for p in ports]
            self.usb_inventory = ports
            self._persist_registry()
            rev, conn = self.revision, self.connection
            if conn["mode"] == "preview" and not self.auto_discover_usb:
                return
            now = time.monotonic()
            candidates = [p for p in ports if p["espUsb"] and p["id"] not in self.verified_usb and
                          self.usb_retry.get(p["id"],0) <= now and
                          not (conn["mode"] == "usb" and conn["port"] == p["id"] and self.status["connected"])]
            # The active unbound legacy port is verified by the page sender.
            if conn["mode"] == "usb" and not self.selected_device_id:
                candidates = [p for p in candidates if p["id"] != conn["port"]]
            # Older firmware has no shared hardware ID. Limit its reconnection to
            # a unique, previously recorded USB serial and never infer a Wi-Fi peer.
            legacy = [p for p in ports if self.usb_identity and p["identity"] == self.usb_identity]
            old_usb = not self.selected_device_id and conn["mode"] == "usb"
            if old_usb and len(legacy) == 1:
                candidates = [p for p in candidates if p != legacy[0]]
        self._follow_discovered(rev, legacy[0] if old_usb and len(legacy)==1 else None)
        for candidate in sorted(candidates,key=lambda p:int(p["id"][3:])):
            port = candidate["id"]
            try:
                observed = PanelLink().probe_panel(port)
            except (ValueError, OSError):
                with self.lock:
                    self.usb_retry[port] = time.monotonic() + (4 if candidate["identity"] in
                        {d["usbIdentity"] for d in self.devices.values()} else 15)
                continue
            board = observed.get("deviceId") if isinstance(observed,dict) else None
            with self.lock:
                if self.stop.is_set() or not any(p == candidate for p in self.usb_inventory):
                    return
                if board:
                    self._remember(board,port=port,host=observed.get("host"),identity=candidate["identity"])
                    self._persist_registry()
                else:
                    self.usb_retry[port] = time.monotonic()+25
            single_usb = sum(p["espUsb"] for p in ports) == 1
            self._follow_discovered(rev, candidate if not board and single_usb else None)

    def _follow_discovered(self, rev, legacy):
        with self.config_guard, self.link.guard, self.lock:
            if self.stop.is_set() or self.revision != rev:
                return
            if self.selected_device_id:
                self._select(self.selected_device_id)
            elif self.auto_discover_usb and self.verified_usb:
                self._select(next(iter(self.verified_usb.values())))
            elif legacy and (self.auto_discover_usb or
                    (self.connection["mode"] == "usb" and self.usb_identity == legacy["identity"] and
                     self.connection["port"] != legacy["id"])):
                self._apply_target(self.layout,{**self.connection,"mode":"usb","port":legacy["id"]},legacy["identity"],False)

    def _sample(self):
        machine = Machine()
        while not self.stop.is_set():
            try:
                collected = machine.sample()
            except (OSError, RuntimeError):
                collected = {key: metric(key, detail="本机采样失败，正在重试") for key in
                             ("cpu", "ram", "disk", "clock", "net_down", "net_up", "network")}
            with self.lock:
                self.metrics.update(collected)
            self.refresh.set()
            self.stop.wait(1)

    def _record_quota(self, providers, result, fallback="读取额度失败，稍后重试"):
        for provider in providers:
            for key in LABELS:
                if key.startswith(PREFIXES[provider]):
                    self.metrics[key] = quota_metric(key, result[key]) if key in result else metric(key, detail=fallback)
            self.accounts[provider] = account_summary(provider, result, fallback)
        self.refresh.set()

    def _quota(self, read, providers):
        while not self.stop.is_set():
            try:
                result = read()
            except Exception:
                result = {}
            with self.lock:
                self._record_quota(providers, result)
            self.stop.wait(120)

    def _poll_key_quota(self, provider, read):
        wake = self.key_wakeups[provider]
        while not self.stop.is_set():
            wake.clear()
            with self.lock:
                revision = self.key_revisions[provider]
            reason = f"读取 {PROVIDERS[provider]} 额度失败，稍后重试"
            try:
                saved = self.key_stores[provider].get()
                result = read(saved)
            except OSError:
                result = {}
                reason = f"无法读取本机 {PROVIDERS[provider]} 密钥，请重新连接"
            except Exception:
                result = {}
            with self.lock:
                if self.key_revisions[provider] == revision:
                    self._record_quota((provider,), result, reason)
            wake.wait(120)

    def _sync_followers(self):
        while not self.stop.is_set():
            with self.lock:
                enabled = self.connection["mode"] != "preview" and self.selected_device_id is not None
                targets = {board_id for board_id in self.devices if enabled and board_id != self.selected_device_id}
                self.followers.reconcile(targets)
            self.stop.wait(.4)

    def _push_follower(self, board_id, link):
        with self.lock:
            if self.connection["mode"] == "preview" or not self.selected_device_id or board_id == self.selected_device_id or self.stop.is_set():
                return None, .4
            conn = self.device_target(board_id)
            layout, generation = self.layout, self.generation
            metrics, accounts = self.metrics.copy(), self.accounts.copy()
            page = int((time.monotonic() - self.changed) // 10)
        if not conn:
            link.close()
            return None, .8
        try:
            ip, _ = send_page_data(link, conn, self.key, generation, layout, metrics, accounts, self.weather.snapshot(), page)
            self.note_follower_address(board_id, conn, ip)
            return conn["mode"], .08 if link.delivery.more else .8
        except (ValueError, OSError, http.client.HTTPException):
            link.close()
            if conn["mode"] == "usb":
                self.usb_failed(conn)
            return None, 1.5

    def _push(self):
        while not self.stop.is_set():
            self.refresh.clear()
            with self.lock:
                rev, conn, layout = self.revision, self._bound(), self.layout
                generation = self.generation
                metrics = self.metrics.copy()
                accounts = self.accounts.copy()
                page = int((time.monotonic() - self.changed) // 10)
                waiting_for_usb = (conn["mode"] == "usb" and
                    (self.verified_usb.get(conn["port"]) != self.selected_device_id if self.selected_device_id else
                     self.usb_identity and [p["id"] for p in self.usb_inventory if p["identity"]==self.usb_identity] != [conn["port"]]))
            delay = 2
            if conn["mode"] == "preview":
                self.link.close()
            elif waiting_for_usb:
                self.link.close()
                with self.lock:
                    if self.revision == rev:
                        self.status = {**self.initial_status(), "connectionState":"disconnected",
                                       "message": "小屏已断开 · 等待已保存的 USB 小屏重新接入"}
            elif self.link.defer_usb_pages(conn, generation):
                # Keep the port free for a pending VIEW and its physical SCENE
                # confirmation. A missing requested page wakes this loop immediately.
                delay = .065
            else:
                self.followers.release(conn.get("deviceId"))
                weather = self.weather.snapshot()

                with self.link.guard:
                    with self.lock:
                        if self.revision != rev or self.stop.is_set():
                            continue
                    try:
                        ip, settings = send_page_data(self.link, conn, self.key, generation, layout, metrics, accounts, weather, page)
                        delivery = self.link.delivery
                        status = {"connected": True, "connectionState":"connected","message": "小屏已响应", "deviceIp": ip,
                                  "paged": settings is not None, "settings": settings, **delivery.telemetry()}
                        # Release the device lock between frames for settings, scans and fresh readings.
                        delay = .04 if delivery.more else .75
                    except (ValueError, OSError, http.client.HTTPException) as error:
                        self.usb_failed(conn)
                        status = {"connected": False, "connectionState":"disconnected","message": "小屏已断开 · " + str(error)[:160],
                                  "deviceIp": "", "paged": False, "display":None, "settings": None}
                    with self.lock:
                        if self.revision == rev:
                            self.status = {**self.status, **status}
                            proof = status.get("display") or {}
                            board = proof.get("deviceId")
                            if board and status["connected"] and self.selected_device_id in (None, board):
                                binding = self.selected_device_id is None
                                port = conn["port"] if conn["mode"] == "usb" else None
                                identity = next((p["identity"] for p in self.usb_inventory if p["id"]==port),None)
                                changed = self._remember(board,port=port,host=status["deviceIp"],identity=identity)
                                if binding or changed:
                                    if binding:
                                        self.control_epoch += 1
                                    self.selected_device_id = self.last_device_id = board
                                    self.usb_identity = self.devices[board]["usbIdentity"]
                                    self.registry_dirty = True
                                self._persist_registry()
                            if status["connected"] and conn["mode"] == "usb" and not self.usb_identity:
                                identity = next((p["identity"] for p in self.usb_inventory if p["id"] == conn["port"]), None)
                                if identity:
                                    try:
                                        self._save(layout, conn, identity, False)
                                    except OSError:
                                        pass  # Retry persistence on a later successful heartbeat.
                                    else:
                                        self.usb_identity = identity
            self.refresh.wait(delay)

    def close(self):
        self.stop.set()
        self.refresh.set()
        self.weather.wake.set()
        for wake in self.key_wakeups.values():
            wake.set()
        self.screen_reader.close()
        self.followers.close()
        self.link.close()
        self.wifi_controls.close()
        self.wifi_layers.close()


class Handler(BaseHTTPRequestHandler):
    # Keep the browser's localhost connection across frame subscriptions.
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    def log_message(self, *_):
        pass

    @property
    def studio(self):
        return self.server.studio

    def respond(self, code, body, kind, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        if code != 304:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for name,value in (headers or {}).items():
            self.send_header(name,value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError, OSError):
            pass

    def json(self, status, value):
        self.respond(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def local(self):
        allowed = {f"{name}:{self.server.server_port}" for name in ("localhost", "127.0.0.1")}
        return self.headers.get("Host", "").lower() in allowed

    def startup_command(self):
        return startup.launch_command(self.server.server_port, self.studio.settings.parent, default_directory())

    def do_GET(self):
        if not self.local():
            return self.json(403, {"error": "仅允许本机访问"})
        route = urlsplit(self.path).path
        if route == "/api/state":
            return self.json(200, self.studio.state())
        if route == "/api/startup":
            return self.json(200, startup.status(self.startup_command()))
        if route in ("/api/screen","/api/screen-layer","/api/gesture-layers"):
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return self.json(403,{"error":"请在本机工作台查看真机画面"})
            try:
                query = parse_qs(urlsplit(self.path).query)
                wanted = int(query["generation"][0]) if "generation" in query else None
                if "controlEpoch" in query and int(query["controlEpoch"][0]) != self.studio.control_epoch:
                    raise ValueError("小屏控制目标已切换")
                if route == "/api/gesture-layers":
                    if wanted is None or not all(name in query for name in ("page", "rotation", "theme")):
                        raise ValueError("请指定当前小屏页面和方向")
                    if query.get("lookahead") == ["1"] and query.get("cached") != ["1"]:
                        raise ValueError("预测页面仅从电脑缓存读取")
                    layers = self.studio.gesture_layers(wanted, int(query["page"][0]), int(query["rotation"][0]),
                                                       query["theme"][0], cached=query.get("cached") == ["1"])
                    return self.json(200, layers)
                if route == "/api/screen-layer":
                    asset_id = query.get("id",[""])[0]
                    asset = self.studio.screen_reader.asset(self.studio.screen_target(wanted),asset_id)
                    if not asset:
                        return self.json(404,{"error":"该图层已更新，请重新同步"})
                    return self.respond(200,asset.png,"image/png",{"Cross-Origin-Resource-Policy":"same-origin"})
                wait = query.get("wait") == ["1"]
                mode = query.get("mode",["png"])[0]
                calibrate = query.get("calibrate") == ["1"]
                fresh = query.get("fresh") == ["1"]
                etag = None if calibrate or fresh else self.headers.get("If-None-Match")
                frame = self.studio.read_screen(wanted,etag,wait and not calibrate and not fresh,mode=="full",calibrate,fresh)
                if "controlEpoch" in query and int(query["controlEpoch"][0]) != self.studio.control_epoch:
                    raise ValueError("小屏控制目标已切换")
                headers = {**frame.stamp.headers(),"ETag":frame.etag,"X-Panel-Sync":frame.sync,
                           "Cross-Origin-Resource-Policy":"same-origin"}
                gestures = self.studio.gesture_version(frame)
                if gestures:
                    headers["X-Panel-Gestures"] = gestures
                if frame.asset.key:
                    headers["X-Panel-Layer"] = frame.asset.key
                if wait:
                    headers["X-Panel-Wait"] = "1"
                if etag == frame.etag:
                    return self.respond(304,b"","image/png",headers)
                if mode=="replica" and frame.recipe and not calibrate:
                    return self.respond(200,json.dumps(frame.recipe,separators=(",",":")).encode(),"application/json",headers)
                return self.respond(200,frame.asset.png,"image/png",headers)
            except ValueError as exc:
                return self.json(409,{"error":str(exc)})
            except (OSError,http.client.HTTPException) as exc:
                return self.json(503,{"error":str(exc)})
        if route == "/api/weather-config":
            return self.json(200, self.studio.weather.config())
        if route == "/api/health":
            return self.json(200, {"app": "PanelStudio", "version": 5,
                                   "desktopWindow": getattr(self.server, "shell", None) is not None})
        if route == "/api/minimax-connection":
            return self.json(200, self.studio.minimax_connection())
        if route == "/api/deepseek-connection":
            return self.json(200, self.studio.deepseek_connection())
        if route == "/api/claude-settings":
            cmd = ai_quota.claude_command()
            return self.json(200, {"command": cmd, "settings": json.dumps({"statusLine": {"type": "command", "command": cmd}}, indent=2, ensure_ascii=False)})
        assets = {"/": ("static/index.html", "text/html; charset=utf-8"), "/index.html": ("static/index.html", "text/html; charset=utf-8"),
                  "/favicon.ico": ("static/panel.ico", "image/x-icon"),
                  "/app.js": ("static/app.js", "text/javascript; charset=utf-8"), "/styles.css": ("static/styles.css", "text/css; charset=utf-8"),
                  "/preview-pixels.css": ("static/preview-pixels.css", "text/css; charset=utf-8"),
                  "/preview-pixels.js": ("static/preview-pixels.js", "text/javascript; charset=utf-8"),
                  "/fonts/panel-settings.woff2": ("static/fonts/panel-settings.woff2", "font/woff2"),
                  "/quota-guide": ("QUOTA.md", "text/plain; charset=utf-8")}
        if route not in assets:
            return self.json(404, {"error": "页面不存在"})
        name, kind = assets[route]
        self.respond(200, (RESOURCES / name).read_bytes(), kind)

    def do_POST(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if not self.local() or self.headers.get("X-Panel-Client") != "editor" or (origin and origin != "http://" + host):
            return self.json(403, {"error": "请从本机编辑器操作"})
        address = urlsplit(self.path)
        try:
            length = int(self.headers.get("Content-Length", -1))
            limit = 2 * 1024 * 1024 if address.path in ("/api/layout", "/api/preview") else 16384
            if self.headers.get_content_type() != "application/json" or not 0 < length <= limit:
                raise ValueError("请求格式不正确")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("请求格式不正确")
            if address.path == "/api/open-window":
                shell = getattr(self.server, "shell", None)
                if shell is None:
                    return self.json(409, {"error": "当前进程运行在网页模式"})
                shell.show()
                return self.json(200, {"ok": True})
            if address.path in ("/api/connection", "/api/layout"):
                generation = self.studio.update(address.path.split("/")[-1], data)
                return self.json(200,{"ok":True,"generation":generation})
            elif address.path == "/api/active-device":
                generation = self.studio.select_device(data)
                return self.json(200,{"ok":True,"generation":generation})
            elif address.path == "/api/startup":
                return self.json(200, startup.configure(self.startup_command(), data.get("enabled")))
            elif address.path == "/api/screen-control":
                self.studio.screen_control(data)
            elif address.path == "/api/gesture-start":
                self.studio.gesture_start(data)
            elif address.path == "/api/weather-config":
                return self.json(200, self.studio.weather.configure(data))
            elif address.path == "/api/weather-search":
                return self.json(200, {"results": search_cities(data.get("query"))})
            elif address.path == "/api/preview":
                layout = validate_layout(data, LABELS)
                query = parse_qs(address.query)
                page = int(query.get("page", ["0"])[0])
                rotation = int(query.get("rotation", ["0"])[0])
                if not 0 <= page < len(layout["pages"]):
                    raise ValueError("页码超出范围")
                if rotation not in DISPLAY_VALUES["rotation"]:
                    raise ValueError("请选择 0、90、180 或 270 度")
                theme = query.get("theme", ["dark"])[0]
                if theme not in ("dark", "light"):
                    raise ValueError("请选择深色或浅色主题")
                state = self.studio.state()
                image = render(layout, state["metrics"], datetime.now(), page, rotation=rotation,
                               accounts=state["accounts"], weather=state["weather"], theme=theme)
                out = BytesIO()
                image.save(out, format="PNG")
                return self.respond(200, out.getvalue(), "image/png")
            elif address.path == "/api/display-settings":
                return self.json(200, {"ok": True, "settings": self.studio.set_display(data)})
            elif address.path == "/api/wifi-scan":
                return self.json(200, {"networks": self.studio.wifi_setup(data, True)})
            elif address.path == "/api/touch-trace":
                return self.json(200, self.studio.link.touch_trace(data.get("port"), data.get("includeKeys") is True))
            elif address.path == "/api/minimax-connection":
                return self.json(200, self.studio.connect_minimax(data.get("region"), data.get("key")))
            elif address.path == "/api/minimax-disconnect":
                return self.json(200, self.studio.disconnect_minimax())
            elif address.path == "/api/deepseek-connection":
                return self.json(200, self.studio.connect_deepseek(data.get("key")))
            elif address.path == "/api/deepseek-disconnect":
                return self.json(200, self.studio.disconnect_quota_key("deepseek"))
            elif address.path == "/api/provision":
                self.studio.wifi_setup(data, False)
                return self.json(200, {"ok": True, "message": "小屏已接收配网信息，联网后在小屏设置中可查看 IP"})
            elif address.path == "/api/exit":
                self.json(200, {"ok": True})
                self.server.shutdown()
                return
            else:
                return self.json(404, {"error": "接口不存在"})
        except (ValueError, UnicodeError) as error:
            return self.json(400, {"error": str(error)})
        except (OSError, http.client.HTTPException) as error:
            return self.json(503, {"error": str(error)[:180]})
        self.json(200, {"ok": True})


class WorkbenchServer(ThreadingHTTPServer):
    def server_bind(self):
        if os.name == "nt":
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def activate_existing(port, visible):
    probe = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
    try:
        probe.request("GET", "/api/health")
        reply = probe.getresponse()
        health = json.loads(reply.read(512))
        if reply.status != 200 or health.get("app") != "PanelStudio":
            return False
        if visible:
            if health.get("desktopWindow"):
                probe.request("POST", "/api/open-window", body="{}",
                              headers={"Content-Type": "application/json", "X-Panel-Client": "editor"})
                result = probe.getresponse()
                result.read(512)
                if result.status != 200:
                    raise OSError("工作台窗口未能打开")
            else:
                webbrowser.open(f"http://127.0.0.1:{port}/")
        return True
    finally:
        probe.close()


def main():
    if len(sys.argv) == 2 and sys.argv[1] in ("--claude-statusline", "--claude-tap", "--claude-settings"):
        return ai_quota.claude_cli(sys.argv[1][2:])
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8741)
    parser.add_argument("--data-dir", type=Path, default=default_directory())
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--background", action="store_true", help="登录后直接在系统托盘运行")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = WorkbenchServer(("127.0.0.1", args.port), Handler)
    except OSError:
        try:
            if activate_existing(args.port, not (args.no_browser or args.background)):
                return 0
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass
        raise OSError(f"无法通过端口 {args.port} 打开工作台。请检查是否有其他程序占用该端口。") from None
    with server:
        server.studio = Studio(args.data_dir)
        server.studio.start()
        try:
            if os.name == "nt" and not args.no_browser:
                from .shell import NativeShell
                server.shell = NativeShell(url, args.data_dir, args.background, server.shutdown, server.studio.tray_status)

                def serve():
                    try:
                        server.serve_forever()
                    finally:
                        server.shell.close()

                worker = threading.Thread(target=serve, name="panel-http")
                worker.start()
                try:
                    server.shell.run()
                finally:
                    server.shutdown()
                    worker.join()
            else:
                if sys.stdout is not None:
                    print(f"Panel Studio   {url}   Ctrl+C 退出", flush=True)
                if not (args.no_browser or args.background):
                    webbrowser.open(url)
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.studio.close()
    return 0
