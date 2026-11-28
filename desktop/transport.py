import http.client
import ipaddress
from dataclasses import dataclass
import re
import threading
import time

import serial
from serial.tools import list_ports
from .device_identity import STATUS_BYTES, verify_wifi_peer
from .screen import parse_header
from .scene import PANEL_SURFACES, PANEL_VIEWS, parse_scene, parse_layer_header, SceneUnsupported
from .replica import MAX_BYTES


DEFAULT_CONNECTION = {"mode": "preview", "port": "", "host": ""}
LAN = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
LEGACY_INTERVALS = (0, 5, 10, 20, 30, 60)
DISPLAY_VALUES = {"brightness": range(10, 101), "interval": range(61),
                  "rotation": (0, 90, 180, 270), "theme": ("dark", "light"), "mouseSpeed": range(1, 6),
                  "scrollReversed": (False, True)}


def validate_display_changes(values):
    if not isinstance(values, dict) or not values or not values.keys() <= DISPLAY_VALUES.keys():
        raise ValueError("请选择需要调整的屏幕设置")
    for k, v in values.items():
        if k == "theme":
            if v not in DISPLAY_VALUES[k]:
                raise ValueError("请选择深色或浅色主题")
        elif k == "scrollReversed":
            if type(v) is not bool:
                raise ValueError("请选择有效的滚轮方向")
        elif type(v) is not int or v not in DISPLAY_VALUES[k]:
            if k == "mouseSpeed":
                raise ValueError("请选择 1 到 5 档的鼠标速度")
            raise ValueError("亮度应为 10–100%，轮播间隔应为 0–60 的整数秒，请选择有效的旋转角度")
    return values


def parse_settings(line):
    match = re.fullmatch(r"SETTINGS (\d{1,3}) (\d{1,2}) ([0-7]) (\d{1,3})", line)
    if not match:
        raise OSError("小屏返回了无效的设置")
    brightness, interval, page, rotation = map(int, match.groups())
    settings = validate_display_changes(dict(brightness=brightness, interval=interval, rotation=rotation))
    return {**settings, "page": page}


class UnknownCommand(OSError):
    pass


class PageUnavailable(OSError):
    pass


@dataclass(frozen=True)
class SettingsLayerInfo:
    boot: int
    rotation: int
    theme: str
    brightness: int
    interval: int
    stamp: int
    crc: int


def _settings_layer_header(line, previous):
    match = re.fullmatch(rb"SETLAYER/1 (\d{1,10}) (0|90|180|270) (dark|light) (\d{1,3}) (\d{1,2}) (\d{1,10}) (\d{1,10}) (\d{1,6})\r?\n",line)
    if not match:
        raise OSError("设置图层的响应头无效")
    boot,rotation,brightness,interval,stamp,crc,size = (int(match[i]) for i in (1,2,4,5,6,7,8))
    if (max(boot,stamp,crc)>0xffffffff or size>MAX_BYTES or (not size and previous!=stamp)
            or brightness not in DISPLAY_VALUES["brightness"] or interval not in DISPLAY_VALUES["interval"]):
        raise OSError("设置图层的参数无效")
    return SettingsLayerInfo(boot,rotation,match[3].decode(),brightness,interval,stamp,crc),size


_VIEW_ERRORS = {b"ERR GEN": "布局已更新，请等待小屏同步",
                b"ERR PAGE": "该页面仍在传输，请稍后再选",
                b"ERR BUSY": "小屏正在处理触摸或切换界面，请稍后再试",
                b"ERR VIEW": "小屏界面已变化，请在最新画面上操作"}


def parse_sync(line):
    match = re.fullmatch(r"SYNC/1 (\d{1,10}) ([0-8]) (\d{1,3}) (\d{1,3}) (\d{1,3}) (\d{1,2}) ([0-7]) (\d{1,3})", line)
    if not match:
        raise OSError("小屏返回了无效的缓存状态")
    generation, count, portrait, landscape, brightness, interval, page, rotation = map(int, match.groups())
    if generation > 0xffffffff or (portrait | landscape) >= 1 << count or page >= max(1, count):
        raise OSError("小屏返回了无效的页面或缓存标记")
    values = validate_display_changes(dict(brightness=brightness, interval=interval, rotation=rotation))
    return generation, count, (portrait, landscape), {**values, "page":page}


def parse_display_status(line):
    fields = dict(re.findall(r"\b([A-Z]+)=([^\s]+)", line))
    try:
        result = {name: int(fields[key]) for name, key in
                  (("receivedFrames","FRAMES"), ("paints","PAINTS"), ("generation","SHOWGEN"),
                   ("page","SHOWPAGE"), ("frame","SHOWFRAME"))}
        if any(not 0 <= n <= 0xffffffff for n in result.values()) or result["page"] >= 8:
            raise ValueError()
        if fields["VIEW"] not in PANEL_VIEWS or fields["DISPLAY"] not in PANEL_SURFACES:
            raise ValueError()
        if "IP" in fields:
            result["deviceIp"] = "" if fields["IP"] == "-" else validate_host(fields["IP"])
        if "ID" in fields:
            if not re.fullmatch(r"[a-fA-F0-9]{12}", fields["ID"]):
                raise ValueError()
            result["deviceId"] = fields["ID"].lower()
        if fields.get("LINK") in ("USB","WIFI","OFFLINE","NONE"):
            result["controlLink"] = fields["LINK"].lower()
        if "PAGE" in fields:
            match = re.fullmatch(r"([1-8])/([1-8])", fields["PAGE"])
            if not match or int(match[1]) > int(match[2]):
                raise ValueError()
            result["targetPage"] = int(match[1])-1
        for key, name in (("SHOWROT", "rotation"), ("ROT", "targetRotation")):
            if key in fields:
                angle = int(fields[key])
                if angle not in DISPLAY_VALUES["rotation"]:
                    raise ValueError()
                result[name] = angle
        if "THEME" in fields or "SHOWTHEME" in fields:
            for key, name in (("SHOWTHEME", "theme"), ("THEME", "targetTheme")):
                if fields[key] not in DISPLAY_VALUES["theme"]:
                    raise ValueError()
                result[name] = fields[key]
        if fields.get("INTSLIDER") == "1":
            result["intervalSlider"] = True
        if "MOUSESPEED" in fields:
            speed = int(fields["MOUSESPEED"])
            if speed not in DISPLAY_VALUES["mouseSpeed"]:
                raise ValueError()
            result["mouseSpeed"] = speed
        if "SCROLLREV" in fields:
            if fields["SCROLLREV"] not in ("0", "1"):
                raise ValueError()
            result["scrollReversed"] = fields["SCROLLREV"] == "1"
        if "MIRROR" in fields:
            result["mirror"] = int(fields["MIRROR"])
            if not 0 <= result["mirror"] <= 0xffffffff:
                raise ValueError()
        if fields.get("PALETTE") == "1":
            result["palette"] = True
        if fields.get("SCENE") == "1":
            result["scene"] = True
        if fields.get("CLOCK") == "1":
            minute, battery = int(fields["CLOCKMIN"]), int(fields["BATTERY"])
            if not -1 <= minute < 1440 or not -1 <= battery <= 100 or fields["CHARGING"] not in ("0","1"):
                raise ValueError()
            result.update(clockSupported=True,clockMinute=minute,batteryPercent=battery,
                          charging=fields["CHARGING"]=="1")
        if fields.get("SETLAYER") == "1":
            result["settingsLayer"] = True
            if "SETSTAMP" in fields:
                stamp = int(fields["SETSTAMP"])
                if not 0 <= stamp <= 0xffffffff:
                    raise ValueError()
                result["settingsStamp"] = stamp
        return {**result, "view":fields["VIEW"], "surface":fields["DISPLAY"]}
    except (KeyError, ValueError):
        raise OSError("小屏返回了无效的显示状态") from None


def _include_display_preferences(settings, proof):
    if "targetTheme" in proof:
        settings["theme"] = proof["targetTheme"]
    for key in ("mouseSpeed", "scrollReversed"):
        if key in proof:
            settings[key] = proof[key]


class PageDelivery:
    def __init__(self, target, address, capacity, sync):
        self.target, self.address, self.capacity, self.sync = target, address, capacity, sync
        # Slots hold the input version, exact acknowledged RLE bytes, and board frame sequence.
        self.frames = {}
        self.visits = 0
        self.foreground_burst = 0
        self.last_slot = None
        self.legacy_refresh = time.monotonic()
        self.address_checked = time.monotonic()
        self.paint_watch = None
        self.rotation = self.min_paints = None
        self.watch_since = self.repair_after = 0
        self.repaint_slot = None
        self.more = False
        self.last_ack = self.last_probe = self.last_paint = None
        self.next_clock_sync = 0
        self.display = None
        self.palette = False
        self.requested_page = None

    def telemetry(self):
        return dict(lastAckAt=self.last_ack, lastProbeAt=self.last_probe, lastPaintAt=self.last_paint,
                    staleAfterSeconds=15, display=self.display)


@dataclass
class DeliveredFrame:
    version: object
    payload: bytes
    order: int
    sequence: int | None = None


class IncompleteFrame(OSError):
    pass


class IncompleteScan(TimeoutError):
    pass


def _scan_ap(row):
    match = re.fullmatch(rb"AP ([^ ]*) (-?[0-9]{1,3}) ([01])", row)
    if not match or not -128 <= int(match[2]) <= 127:
        raise OSError("小屏返回了无效的 Wi-Fi 扫描数据")
    encoded, signal, secure = match.groups()
    if not re.fullmatch(rb"(?:[0-9a-fA-F]{2}){1,32}", encoded):
        return None
    try:
        ssid = bytes.fromhex(encoded.decode("ascii")).decode("utf-8")
    except UnicodeDecodeError:
        return None
    if ssid.strip() and ssid.isprintable():
        return {"ssid": ssid, "rssi": int(signal), "secure": secure == b"1"}
    return None


def native_panel_id(port):
    """Panel's TinyUSB composite serial includes the same eFuse ID as STATUS."""
    if (port.vid, port.pid) == (0x303a, 0x0002):
        match = re.fullmatch(r"PANEL([0-9a-f]{12})", port.serial_number or "", re.IGNORECASE | re.ASCII)
        if match:
            return match[1].lower()
    return None


def enumerate_ports():
    ports = sorted(list_ports.comports(), key=lambda p: (p.vid != 0x303A, p.vid is None, p.device))
    result = []
    for p in ports:
        identity = None
        if p.vid is not None and p.pid is not None and p.serial_number:
            identity = f"{p.vid:04x}:{p.pid:04x}:{p.serial_number}".casefold()
        result.append({"id": p.device, "label": f"{p.device} · {p.description}",
                       "identity": identity, "espUsb": (p.vid, p.pid) == (0x303a, 0x1001) or bool(native_panel_id(p))})
    return result


def validate_port(port):
    if not isinstance(port, str) or not re.fullmatch(r"COM[1-9][0-9]{0,3}", port, re.I):
        raise ValueError("请选择微雪开发板对应的 COM 口")
    return port.upper()


def validate_host(host):
    try:
        address = ipaddress.IPv4Address(host)
    except (TypeError, ValueError):
        raise ValueError("请输入小屏显示的局域网 IPv4 地址") from None
    if not any(address in net for net in LAN):
        raise ValueError("请输入小屏显示的局域网 IPv4 地址")
    return str(address)


def validate_connection(conn):
    if not isinstance(conn, dict) or conn.get("mode") not in ("preview", "wifi", "usb"):
        raise ValueError("未知连接方式")
    mode = conn["mode"]
    port, host = conn.get("port", ""), conn.get("host", "")
    return {"mode": mode, "port": validate_port(port) if port or mode == "usb" else "",
            "host": validate_host(host) if host or mode == "wifi" else ""}


class PanelLink:
    def __init__(self):
        self.guard = threading.RLock()
        # Hints must be accepted even while the serial guard owns an in-flight packet.
        self.usb_schedule = threading.Lock()
        self.usb_focus = None
        self.usb_focus_start = self.usb_focus_until = 0
        self.serial = None
        self.serial_device_id = None
        self.native_usb_id = None
        self.delivery = None
        self.http_client = self.http_target = None

    def prefer_usb_interaction(self, conn, generation):
        if conn["mode"] != "usb":
            return
        target = (conn["port"], generation)
        now = time.monotonic()
        with self.usb_schedule:
            # Continuous gestures still leave an upload opportunity every 2.2 s.
            if self.usb_focus != target or now >= self.usb_focus_until + .4:
                self.usb_focus, self.usb_focus_start = target, now
            self.usb_focus_until = min(now + .9, self.usb_focus_start + 1.8)

    def defer_usb_pages(self, conn, generation):
        if conn["mode"] != "usb":
            return False
        session = self.delivery
        if not session or not session.frames or session.requested_page is not None:
            return False
        if (session.target[0], session.target[1], session.target[3]) != ("usb", conn["port"], generation):
            return False
        with self.usb_schedule:
            return self.usb_focus == (conn["port"], generation) and time.monotonic() < self.usb_focus_until

    def close(self):
        with self.guard:
            self.delivery = None
            self.serial_device_id = None
            self.native_usb_id = None
            self._close_http()
            if self.serial:
                self.serial.close()
                self.serial = None

    def _reply(self, deadline, prefix=None, limit=128):
        partial = bytearray()
        skip = False
        while time.monotonic() < deadline:
            chunk = self.serial.read_until(b"\n", limit-len(partial))
            if not skip:
                partial.extend(chunk)
            if not chunk.endswith(b"\n"):
                if len(partial)>=limit:
                    partial.clear()
                    skip = True
                continue
            response = b"" if skip else bytes(partial).strip()
            partial.clear()
            skip = False
            if response == b"ERR COMMAND":
                raise UnknownCommand("此固件不支持该命令")
            if response == b"ERR SCAN":
                raise OSError("小屏扫描 Wi-Fi 失败，请重新扫描或手动输入网络名称")
            if response == b"ERR TIMEOUT":
                raise IncompleteFrame("小屏未收齐画面")
            if response == b"ERR PAGE":
                raise PageUnavailable(_VIEW_ERRORS[response])
            if response in _VIEW_ERRORS:
                raise OSError(_VIEW_ERRORS[response])
            if response.startswith(b"ERR "):
                raise OSError("小屏拒绝了请求，请检查固件和配置")
            if prefix is not None and response.startswith(prefix):
                return response[len(prefix):].decode("ascii", "replace")
            if prefix is None and response == b"OK":
                return True
        raise TimeoutError("小屏未应答，请确认串口和固件，或重新插入 USB")

    def _scan_write(self, packet, deadline):
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError("小屏 Wi-Fi 扫描超时，请重试")
        previous = self.serial.write_timeout
        if previous is not None and previous <= remaining:
            self.serial.write(packet)
            return
        self.serial.write_timeout = remaining
        try:
            self.serial.write(packet)
        finally:
            self.serial.write_timeout = previous

    def _identify(self, port, deadline=None):
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("小屏正在传输数据，请稍后重试 Wi-Fi 扫描")
        if self.serial is None or self.serial.port != port:
            self.close()
            native_id = next((native_panel_id(p) for p in list_ports.comports() if p.device == port), None)
            link = serial.Serial(port=None, baudrate=115200, timeout=0.25, write_timeout=5)
            # TinyUSB transmits only with DTR asserted. Keep RTS low and leave
            # the hardware USB Serial/JTAG and external bridge lines idle.
            link.dtr, link.rts = bool(native_id), False
            link.port = port
            link.open()
            self.serial = link
            self.native_usb_id = native_id
        self.serial.reset_input_buffer()
        for attempt in range(2):
            if deadline is not None and time.monotonic() >= deadline:
                break
            if deadline is None:
                self.serial.write(b"PANEL?\n")
            else:
                self._scan_write(b"PANEL?\n", deadline)
            try:
                until = time.monotonic() + 1.4
                value = self._reply(min(until, deadline) if deadline is not None else until, b"PANEL/1 ")
                return "" if value == "-" else validate_host(value)
            except TimeoutError:
                if attempt == 1:
                    raise
        raise TimeoutError("小屏未应答，请确认 USB 连接后再试")

    def probe_panel(self, port):
        """Identify a new candidate before saving it or sending display data."""
        with self.guard:
            try:
                address = self._identify(validate_port(port))
                try:
                    proof = self._display_proof({"mode":"usb","port":port}, None)
                except UnknownCommand:
                    proof = {}
                if self.native_usb_id and proof.get("deviceId") != self.native_usb_id:
                    raise OSError("小屏固件标识与 USB 设备序列号不符")
                return {"deviceId": proof.get("deviceId"), "host": proof.get("deviceIp") or address}
            finally:
                self.close()

    def _usb_frame(self, header, payload):
        for attempt in range(2):
            self.serial.write(header.encode("ascii"))
            # Allow the native S3 CDC receive queue to drain even during a landscape redraw.
            for offset in range(0, len(payload), 1024):
                self.serial.write(payload[offset:offset + 1024])
                time.sleep(0.008)
            try:
                self._reply(time.monotonic() + 5)
                return
            except IncompleteFrame:
                if attempt:
                    raise
                self._identify(self.serial.port)

    def _close_http(self):
        if self.http_client:
            self.http_client.close()
        self.http_client = self.http_target = None

    def _http(self, conn, key, method, path, body=None, headers=None, read_result=None):
        board_id = conn.get("deviceId")
        target = (conn["host"], key, board_id)
        if self.http_target != target:
            self._close_http()
        probe = method == "GET" and path in ("/sync", "/status")
        timeout = 2 if probe else 5
        # Absolute page/drawer destinations can also be replayed on an idle socket.
        absolute_view = path == "/view" and isinstance(body,bytes) and re.fullmatch(rb"VIEW \d+ (page|settings|data) \d+\n",body) is not None
        reuse = self.http_client is not None
        for attempt in range(2):
            if self.http_client is None:
                self.http_client = http.client.HTTPConnection(conn["host"], timeout=timeout)
                self.http_target = target
            try:
                if self.http_client.timeout != timeout:
                    self.http_client.timeout = timeout
                    if self.http_client.sock is not None:
                        self.http_client.sock.settimeout(timeout)
                guard_headers = {"X-Panel-Key": key}
                if board_id:
                    guard_headers["X-Panel-Device"] = board_id
                    verify_wifi_peer(self.http_client,guard_headers)
                self.http_client.request(method, path, body, {**guard_headers, **(headers or {})})
                reply = self.http_client.getresponse()
                binary = read_result is not None and reply.status == 200
                data = read_result(reply) if binary else reply.read(STATUS_BYTES if path == "/status" else 160).strip()
                if reply.will_close or not reply.isclosed():
                    self._close_http()
                break
            except (OSError, http.client.HTTPException) as error:
                self._close_http()
                if not reuse or attempt or (method != "GET" and not absolute_view):
                    raise
                if (probe or absolute_view) and not isinstance(error, (ConnectionResetError, ConnectionAbortedError,
                                                    BrokenPipeError, http.client.IncompleteRead)):
                    # A silent link already consumed the probe's wait. The next polling cycle reconnects.
                    raise
        if reply.status in (401, 403):
            raise OSError("小屏配对密钥不匹配，请用 USB 重新配网")
        if reply.status == 404 and path in ("/caps", "/caps3", "/sync"):
            raise UnknownCommand("旧固件未提供分页接口")
        if reply.status != 200:
            if path == "/view" and data == b"ERR PAGE":
                raise PageUnavailable(_VIEW_ERRORS[data])
            if path == "/view" and data in _VIEW_ERRORS:
                raise OSError(_VIEW_ERRORS[data])
            raise OSError(f"小屏请求失败（HTTP {reply.status}）")
        return data if binary else data.decode("ascii", "replace")

    def _capacity(self, conn, key):
        for cmd, path, expected, pages in ((b"CAPS? 3\n", "/caps3", "CAPS/3 PAGES 8", 8),
                                           (b"CAPS?\n", "/caps", "CAPS/2 PAGES", 3)):
            try:
                if conn["mode"] == "usb":
                    self.serial.write(cmd)
                    reply = "CAPS/" + self._reply(time.monotonic() + 2, b"CAPS/")
                else:
                    reply = self._http(conn, key, "GET", path)
                if reply != expected:
                    raise OSError("目标设备未返回已知的分页协议")
                return pages
            except UnknownCommand:
                continue
        return 1

    def _begin(self, conn):
        if conn["mode"] == "usb":
            address = self._identify(conn["port"])
            self._check_usb_id(conn)
            return address
        if conn["mode"] != "wifi":
            raise ValueError("请先通过 USB 或 Wi-Fi 连接小屏")
        if self.serial:
            self.close()
        return conn["host"]

    def _check_usb_id(self, conn):
        expected = conn.get("deviceId") or self.native_usb_id
        if expected and self.serial_device_id != expected:
            actual = self._display_proof(conn, None).get("deviceId")
            if actual != expected:
                raise OSError("此串口连接的是另一块小屏")
            self.serial_device_id = actual

    def _ensure_usb(self, conn):
        if self.serial is None or self.serial.port != conn["port"]:
            self._identify(conn["port"])
        self._check_usb_id(conn)

    def _frame(self, conn, key, payload, page_info=None):
        if conn["mode"] == "usb":
            header = f"FRAME {len(payload)}\n"
            if page_info:
                gen, idx, count, axis = page_info
                header = f"PAGE {gen} {idx} {count} {len(payload)} {axis}\n"
            self._usb_frame(header, payload)
            return
        headers = {"Content-Type": "application/octet-stream"}
        if page_info:
            gen, idx, count, axis = page_info
            headers.update({"X-Panel-Generation": str(gen), "X-Panel-Page": str(idx),
                            "X-Panel-Pages": str(count), "X-Panel-Orientation": axis})
        if self._http(conn, key, "POST", "/frame", payload, headers) != "OK":
            raise OSError("目标设备未确认收到画面")

    def _settings(self, conn, key):
        if conn["mode"] == "usb":
            self.serial.write(b"SETTINGS?\n")
            line = "SETTINGS " + self._reply(time.monotonic() + 2, b"SETTINGS ")
        else:
            line = self._http(conn, key, "GET", "/settings")
        return parse_settings(line)

    def send(self, conn, payload, key):
        """Single-frame entry point for protocol-1 callers."""
        with self.guard:
            try:
                address = self._begin(conn)
                self._frame(conn, key, payload)
                return address
            except Exception:
                self.close()
                raise

    def send_pages(self, conn, key, generation, count, fallback_page, render_frame, *, versions=None, themed_frame=None):
        """With per-page versions, perform one bounded sync step; unversioned callers preload all slots."""
        with self.guard:
            try:
                if not 1 <= count <= 8:
                    raise ValueError("布局需要 1 至 8 页")
                if versions is not None:
                    return self._sync_pages(conn, key, generation, count, fallback_page, render_frame, versions, themed_frame)
                self.delivery = None
                address = self._begin(conn)
                capacity = self._capacity(conn, key)
                if capacity == 1:
                    self._frame(conn, key, render_frame(fallback_page % count, 0))
                    return address, None
                if count > capacity:
                    raise ValueError(f"当前小屏固件最多支持 {capacity} 页，请升级固件")
                for page in range(count):
                    for axis, rotation in (("P", 0), ("L", 90)):
                        self._frame(conn, key, render_frame(page, rotation), (generation, page, count, axis))
                return address, self._settings(conn, key)
            except Exception:
                self.close()
                raise

    def _sync(self, conn, key):
        if conn["mode"] == "usb":
            self.serial.write(b"SYNC?\n")
            line = "SYNC/" + self._reply(time.monotonic() + 2, b"SYNC/")
        else:
            line = self._http(conn, key, "GET", "/sync")
        return parse_sync(line)

    def _display_proof(self, conn, key):
        if conn["mode"] == "usb":
            self.serial.write(b"STATUS?\n")
            line = self._reply(time.monotonic() + 2, b"STATUS ", STATUS_BYTES)
        else:
            line = self._http(conn, key, "GET", "/status")
        return parse_display_status(line)

    def _sync_clock(self, conn, key, session, proof):
        if not proof.get("clockSupported"):
            return
        now = time.monotonic()
        if session.next_clock_sync and now < session.next_clock_sync:
            return
        local = time.localtime()
        command = time.strftime("CLOCK %Y%m%d%H%M%S\n",local).encode("ascii")
        # The clock has its own retry cadence. A failed clock update should not
        # interrupt data delivery or cause repeated writes while disconnected.
        session.next_clock_sync = now + 30
        try:
            if conn["mode"] == "usb":
                self.serial.write(command)
                self._reply(time.monotonic()+2)
            elif self._http(conn,key,"POST","/clock",command,{"Content-Type":"text/plain"}) != "OK":
                return
        except OSError:
            return
        session.next_clock_sync = now + 3600

    def _sync_pages(self, conn, key, generation, count, fallback_page, render_frame, versions, themed_frame=None):
        target = (conn["mode"], conn.get("port") if conn["mode"] == "usb" else conn.get("host"), key, generation, count)
        session = self.delivery
        remote = None
        if session is None or session.target != target:
            address = self._begin(conn)
            try:
                remote = self._sync(conn, key)
                capacity = 8
            except UnknownCommand:
                capacity = self._capacity(conn, key)
            session = self.delivery = PageDelivery(target, address, capacity, remote is not None)
            if session.sync and themed_frame is not None:
                session.palette = self._display_proof(conn,key).get("palette", False)
        elif session.sync:
            remote = self._sync(conn, key)
        if session.palette and themed_frame is not None:
            render_frame = themed_frame
        if session.capacity == 1:
            # Protocol 1 has no cache or status probe. Its FRAME acknowledgement is the heartbeat.
            page = fallback_page % count
            previous = session.frames.get((page,0))
            if previous is None or session.last_slot != (page,0) or previous.version != versions[page] or time.monotonic()-session.legacy_refresh >= 3:
                payload = render_frame(page, 0) if previous is None or previous.version != versions[page] else previous.payload
                self._frame(conn, key, payload)
                session.last_ack = session.last_probe = time.time()
                session.last_slot = (page,0)
                session.legacy_refresh = time.monotonic()
                session.frames[(page,0)] = DeliveredFrame(versions[page], payload, 0)
            if conn["mode"] == "usb" and time.monotonic()-session.address_checked >= 15:
                session.address = self._identify(conn["port"])
                session.address_checked = time.monotonic()
            return session.address, None
        if count > session.capacity:
            raise ValueError(f"当前小屏固件最多支持 {session.capacity} 页，请升级固件")
        if remote:
            remote_gen, remote_count, masks, settings = remote
            if (remote_gen, remote_count) != (generation, count):
                session.frames.clear()
                session.last_slot = None
                masks = (0,0)
        else:
            settings = self._settings(conn, key)
            # Older boards cannot report a cache lost in a silent reboot.
            if time.monotonic()-session.legacy_refresh >= 30:
                session.frames.clear()
                session.last_slot = None
                session.legacy_refresh = time.monotonic()
            masks = ((1 << count)-1,)*2
        session.last_probe = time.time()
        axis = settings["rotation"] // 90 % 2
        visible = (settings["page"] % count, axis)
        slots = [(p, a) for a in (axis, 1-axis) for p in range(count)]
        def cached(slot):
            page, orientation = slot
            return slot in session.frames and bool(masks[orientation] & (1 << page))
        def priority(slot):
            previous = session.frames.get(slot)
            return (cached(slot), previous.order if cached(slot) else 0, slot[1] != axis, (slot[0]-visible[0]) % count)
        pending = [slot for slot in slots if not cached(slot) or session.frames[slot].version != versions[slot[0]]]
        pending.sort(key=priority)
        requested = (session.requested_page, axis)
        session.requested_page = None
        repair = session.repaint_slot == visible
        session.repaint_slot = None
        if not session.frames:
            # All paged firmwares require page zero to install a new generation.
            first = (0, axis)
        elif requested in pending:
            first = requested
        elif repair or (visible in pending and (len(pending) == 1 or
                                                (session.foreground_burst < 2 and session.last_slot != visible))):
            first = visible
        else:
            first = next((slot for slot in pending if slot != visible), None)
        sent = None
        # A requested missing page (and page zero for a new generation) must go
        # through so the waiting VIEW command can succeed on its next attempt.
        required = not session.frames or first == requested
        deferred = first is not None and not required and self.defer_usb_pages(conn, generation)
        if first is not None and not deferred:
            page, orientation = first
            previous = session.frames.get(first)
            payload = previous.payload if previous and previous.version == versions[page] else render_frame(page, orientation*90)
            # Rendering both themes takes time. Honour a gesture which started
            # during rendering before writing the header of a new serial packet.
            deferred = not required and self.defer_usb_pages(conn, generation)
            if not deferred:
                if repair or not cached(first) or previous.payload != payload:
                    self._frame(conn, key, payload, (generation, page, count, ("P","L")[orientation]))
                    session.last_ack = time.time()
                    sent = first
                session.visits += 1
                session.frames[first] = DeliveredFrame(versions[page], payload, session.visits,
                                                       previous.sequence if previous and sent is None else None)
                session.last_slot = first
                session.foreground_burst = session.foreground_burst+1 if first == visible else 0
        if deferred and repair:
            session.repaint_slot = visible
        session.more = len(pending) > 1 or deferred
        if session.sync:
            proof = self._display_proof(conn, key)
            self._sync_clock(conn,key,session,proof)
            _include_display_preferences(settings, proof)
            if "deviceIp" in proof:
                address = proof.pop("deviceIp")
                if conn["mode"] == "usb":
                    session.address = address
                    session.address_checked = time.monotonic()
            if sent is not None:
                session.frames[sent].sequence = proof["receivedFrames"]
            before = session.display
            if before and proof["paints"] > before["paints"]:
                session.last_paint = time.time()
            elif before and proof["paints"] < before["paints"]:
                session.last_paint = None
            if session.rotation != settings["rotation"] or (before and proof["paints"] < before["paints"]):
                session.min_paints = before["paints"]+1 if before and proof["paints"] >= before["paints"] else 0
                session.rotation = settings["rotation"]
            latest = session.frames.get(visible)
            proof["current"] = bool(proof["view"] == proof["surface"] == "data" and proof["paints"]
                                    and proof["generation"] == generation and proof["page"] == visible[0]
                                    and proof.get("targetPage", visible[0]) == visible[0]
                                    and proof.get("targetRotation", session.rotation) == session.rotation
                                    and proof.get("theme") == proof.get("targetTheme")
                                    and (proof.get("rotation") == session.rotation if "rotation" in proof
                                         else proof["paints"] >= session.min_paints)
                                    and latest and latest.sequence is not None and proof["frame"] == latest.sequence
                                    and latest.version == versions[visible[0]])
            # A full cache can outlive a missed physical paint. Give transitions and
            # active redraws time, and repair only a stable, stalled data surface.
            watch = None
            if not proof["current"] and latest and proof["view"] == "data" and proof["surface"] in ("data", "waiting", "none"):
                watch = (generation, visible, session.rotation, proof["surface"], proof["generation"],
                         proof["page"], proof["frame"], proof.get("rotation"))
            now = time.monotonic()
            if watch != session.paint_watch:
                session.paint_watch, session.watch_since = watch, now
            elif watch is not None and now-session.watch_since >= 3 and now >= session.repair_after:
                session.repaint_slot = visible
                session.repair_after = now+8
            session.display = proof
            if sent == visible and proof["view"] == "data" and not proof["current"]:
                session.more = True
        if conn["mode"] == "usb" and time.monotonic()-session.address_checked >= 15:
            session.address = self._identify(conn["port"])
            session.address_checked = time.monotonic()
        return session.address, settings

    def _packet_line(self, limit):
        deadline = time.monotonic()+3
        head = bytearray()
        while time.monotonic() < deadline and len(head) < limit:
            head.extend(self.serial.read_until(b"\n",limit-len(head)))
            if head.endswith(b"\n"):
                return bytes(head)
        raise OSError("USB 同步应答不完整")

    def scene_usb(self, conn):
        with self.guard:
            self._ensure_usb(conn)
            self.serial.write(b"SCENE?\n")
            line = self._packet_line(256)
            if line.strip()==b"ERR COMMAND":
                raise SceneUnsupported()
            return parse_scene(line)

    def _pixel_usb(self, conn, command, layer_crc=None):
        with self.guard:
            self._ensure_usb(conn)
            try:
                self.serial.write(command)
                line = self._packet_line(128)
                if layer_crc is None:
                    stamp, size = parse_header(line)
                elif line.strip() in (b"ERR LAYER",b"ERR COMMAND"):
                    return None, b""
                else:
                    stamp, size = None, parse_layer_header(line,layer_crc)
                return stamp, self._pixel_payload(size)
            except OSError:
                self.close()
                raise

    def mirror_usb(self, conn, since):
        return self._pixel_usb(conn,f"MIRROR? {since}\n".encode("ascii"))

    def layer_usb(self, conn, crc):
        return self._pixel_usb(conn,f"LAYER? {crc}\n".encode("ascii"),crc)[1]

    def _pixel_payload(self, size):
        deadline = time.monotonic()+4
        data = bytearray()
        while len(data)<size and time.monotonic()<deadline:
            data.extend(self.serial.read(min(16384,size-len(data))))
        if len(data)!=size:
            raise OSError("USB 图层传输超时")
        return bytes(data)

    def settings_layer(self, conn, key, stamp=None):
        if stamp is not None and (type(stamp) is not int or not 0 <= stamp <= 0xffffffff):
            raise ValueError("设置图层版本无效")
        with self.guard:
            if conn["mode"]=="wifi":
                def read_layer(reply):
                    info,size = _settings_layer_header(reply.readline(128),stamp)
                    blob = reply.read(size+1)
                    if len(blob)!=size:
                        raise OSError("设置图层长度不符")
                    return info,blob
                headers = {} if stamp is None else {"X-Panel-Stamp":str(stamp)}
                return self._http(conn,key,"GET","/settings-layer",headers=headers,read_result=read_layer)
            if conn["mode"]!="usb":
                raise ValueError("请先连接小屏")
            self._ensure_usb(conn)
            try:
                cmd = "SETLAYER?" if stamp is None else f"SETLAYER? {stamp}"
                self.serial.write((cmd+"\n").encode("ascii"))
                info,size = _settings_layer_header(self._packet_line(128),stamp)
                return info,self._pixel_payload(size)
            except OSError:
                self.close()
                raise

    def remote_view(self, conn, key, generation, args):
        cmd = f"VIEW {generation} {args}\n".encode("ascii")
        with self.guard:
            if conn["mode"] == "usb":
                self._ensure_usb(conn)
                self.serial.write(cmd)
                self._reply(time.monotonic()+3)
            elif self._http(conn,key,"POST","/view",cmd,{"Content-Type":"text/plain"}) != "OK":
                raise OSError("小屏尚未确认操作")

    def set_display(self, conn, key, changes):
        values = validate_display_changes(changes)
        args = " ".join(str(values.get(k, "-")) for k in ("brightness", "interval", "rotation"))
        if values.keys() & {"theme", "mouseSpeed", "scrollReversed"}:
            args += " " + values.get("theme", "-")
        if values.keys() & {"mouseSpeed", "scrollReversed"}:
            args += " " + str(values.get("mouseSpeed", "-"))
        if "scrollReversed" in values:
            args += " " + str(int(values["scrollReversed"]))
        command = f"SETTINGS {args}\n".encode("ascii")
        with self.guard:
            try:
                self._begin(conn)
                if self._capacity(conn, key) == 1:
                    raise ValueError("请更新小屏固件后再修改显示设置")
                address = conn.get("host") if conn["mode"] == "wifi" else conn.get("port")
                same = self.delivery and self.delivery.target[:3] == (conn["mode"], address, key)
                last = (self.delivery.display or {}) if same else {}
                if "scrollReversed" in values:
                    last = self._display_proof(conn, key)
                    if "scrollReversed" not in last:
                        raise ValueError("请更新小屏固件后再调整滚轮方向")
                if "theme" in values and last and "targetTheme" not in last:
                    raise ValueError("请更新小屏固件后再切换主题")
                if "interval" in values and values["interval"] not in LEGACY_INTERVALS:
                    if not (last or self._display_proof(conn,key)).get("intervalSlider"):
                        raise ValueError("此固件的轮播间隔可选 0、5、10、20、30 或 60 秒")
                if "mouseSpeed" in values and "mouseSpeed" not in (last or self._display_proof(conn,key)):
                    raise ValueError("请更新小屏固件后再调整鼠标速度")
                if conn["mode"] == "usb":
                    self.serial.write(command)
                    self._reply(time.monotonic() + 3)
                elif self._http(conn, key, "POST", "/settings", command, {"Content-Type": "text/plain"}) != "OK":
                    raise OSError("小屏未确认显示设置")
                settings = self._settings(conn, key)
                if (values.keys() & {"theme", "mouseSpeed", "scrollReversed"}
                        or last.keys() & {"targetTheme", "mouseSpeed", "scrollReversed"}):
                    proof = self._display_proof(conn, key)
                    if "theme" in values and "targetTheme" not in proof:
                        raise ValueError("请更新小屏固件后再切换主题")
                    if "scrollReversed" in values and proof.get("scrollReversed") != values["scrollReversed"]:
                        raise OSError("小屏回读的滚轮方向与请求不符")
                    _include_display_preferences(settings, proof)
                return settings
            except Exception:
                self.close()
                raise

    def touch_trace(self, port, include_keys=False):
        port = validate_port(port)
        with self.guard:
            reuse = self.serial is not None and self.serial.port == port
            link = self if reuse else PanelLink()
            try:
                link._identify(port)
                link.serial.write(b"TOUCH?\n")
                deadline = time.monotonic() + 3
                header = link._reply(deadline, b"TOUCH/1 ")
                if not re.fullmatch(r"[0-6](?: [0-9]{1,10}){3}", header):
                    raise OSError("小屏返回了无效的触控诊断")
                count, interrupts, dropped, errors = map(int, header.split())
                names = ("id", "ms", "angle", "view", "target", "x0", "y0", "x1", "y1",
                         "minDx", "maxDx", "minDy", "maxDy", "samples", "moves", "irqs",
                         "firstEvent", "lastEvent", "lastCount", "rawX", "rawY", "gesture", "result", "flick")
                records = []
                for _ in range(count):
                    line = link.serial.read_until(b"\n", 256)
                    if not re.fullmatch(rb"T(?: -?[0-9]{1,10}){24}\r?\n", line):
                        raise OSError("触控记录未收完整，请重试")
                    records.append(dict(zip(names, map(int, line.split()[1:]))))
                result = dict(interrupts=interrupts, dropped=dropped, errors=errors, contacts=records)
                if include_keys:
                    link.serial.write(b"KEYS?\n")
                    row = link.serial.read_until(b"\n", 256).strip()
                    if row != b"ERR COMMAND":
                        if not re.fullmatch(rb"KEYS(?: [A-Z]+=-?[0-9]{1,10})+", row):
                            raise OSError("小屏返回了无效的侧键诊断")
                        result["keys"] = {k: int(v) for k, v in
                                          (item.split("=") for item in row.decode("ascii").split()[1:])}
                return result
            finally:
                if not reuse:
                    link.close()

    def _scan_result(self, deadline):
        until = min(deadline, time.monotonic()+20)
        unread = bytearray()
        discard_until_newline = False
        total = 0
        remaining = None
        found = {}
        while time.monotonic() < until:
            # Windows USB CDC often delivers dozens of lines in one burst.
            chunk = self.serial.read(min(512, self.serial.in_waiting or 1))
            if not chunk:
                continue
            total += len(chunk)
            if total > 4096:
                raise OSError("小屏返回的 Wi-Fi 扫描数据过长")
            if discard_until_newline:
                _, newline, chunk = chunk.partition(b"\n")
                if not newline:
                    continue
                discard_until_newline = False
            unread.extend(chunk)
            while (end := unread.find(b"\n")) >= 0:
                line = bytes(unread[:end]).rstrip(b"\r")
                del unread[:end+1]
                if line == b"ERR COMMAND":
                    raise UnknownCommand("当前小屏固件不支持扫描 Wi-Fi，请更新固件或手动输入网络名称")
                if line.startswith(b"ERR "):
                    raise IncompleteScan("小屏未完成 Wi-Fi 扫描，请稍后重试")
                if remaining is None and line.startswith(b"SCAN "):
                    count = line[5:]
                    if not re.fullmatch(rb"[0-9]{1,2}", count) or int(count) > 32:
                        raise OSError("小屏返回了无效的 Wi-Fi 扫描数量")
                    remaining = int(count)
                elif remaining is not None and line.startswith(b"AP "):
                    if len(line) > 128:
                        raise OSError("小屏返回的 Wi-Fi 扫描行过长")
                    ap = _scan_ap(line)
                    if ap and (ap["ssid"] not in found or ap["rssi"] > found[ap["ssid"]]["rssi"]):
                        found[ap["ssid"]] = ap
                    remaining -= 1
                if remaining == 0:
                    return sorted(found.values(), key=lambda ap: (-ap["rssi"], ap["ssid"]))
            if len(unread) > 128:
                if unread.startswith((b"SCAN ", b"AP ")):
                    raise OSError("小屏返回的 Wi-Fi 扫描行过长")
                unread.clear()
                discard_until_newline = True
            if remaining is not None:
                until = min(deadline, time.monotonic()+1.5)
        if remaining is None:
            raise IncompleteScan("小屏 Wi-Fi 扫描未应答，请检查 USB 连接后重试")
        raise IncompleteScan("小屏 Wi-Fi 扫描结果未收完整，请重试")

    def scan_wifi(self, port, device_id=None):
        port = validate_port(port)
        deadline = time.monotonic()+25
        if not self.guard.acquire(timeout=25):
            raise TimeoutError("小屏正在传输数据，请稍后重试 Wi-Fi 扫描")
        reuse = self.serial is not None and self.serial.port == port
        # A scan of a different board must leave the active USB display connected.
        link = self if reuse else PanelLink()
        complete = False
        try:
            for attempt in range(2):
                link._identify(port, deadline)
                link._check_usb_id({"deviceId":device_id, "mode":"usb", "port":port})
                link._scan_write(b"SCAN?\n", deadline)
                try:
                    networks = link._scan_result(deadline)
                except IncompleteScan:
                    if attempt or time.monotonic() >= deadline:
                        raise
                    continue
                complete = True
                return networks
        finally:
            try:
                if not reuse or not complete:
                    link.close()
            finally:
                self.guard.release()

    def provision(self, port, ssid, password, key, device_id=None):
        port = validate_port(port)
        if not isinstance(ssid, str) or not 1 <= len(ssid.encode()) <= 32 or "\0" in ssid:
            raise ValueError("Wi-Fi 名称应为 1 至 32 个 UTF-8 字节")
        if not isinstance(password, str) or "\0" in password or (password and not
                (8 <= len(password.encode()) <= 63 or re.fullmatch("[a-fA-F0-9]{64}", password))):
            raise ValueError("密码应为 8 至 63 个 UTF-8 字节或 64 位十六进制密钥，开放网络请留空")
        command = f"WIFI {ssid.encode().hex()} {password.encode().hex() or '-'} {key}\n"
        with self.guard:
            try:
                self._identify(port)
                self._check_usb_id({"deviceId":device_id, "mode":"usb", "port":port})
                self.serial.write(command.encode("ascii"))
                self._reply(time.monotonic() + 4)
            finally:
                self.close()
