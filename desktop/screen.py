"""Decode snapshots of the physical OLED and share the latest one across browser tabs."""
from dataclasses import replace
import http.client
import re
import threading
import time

from .device_identity import verify_wifi_peer
from .replica import MAX_BYTES, capture_layer, layer_png
from .scene import PANEL_SURFACES, InvalidScene, ReplicaCache, ScreenStamp, SceneUnsupported, gesture_slots, parse_layer_header, parse_scene


_HEADER = re.compile(rb"MIRROR/1 (\d{1,10}) (0|90|180|270) (\d{1,10}) ([0-7]) ([0-8]) ([a-z]+) (light|dark) (\d{1,6})\n")


def parse_header(line):
    match = _HEADER.fullmatch(line.replace(b"\r\n", b"\n"))
    if not match or match[6].decode() not in PANEL_SURFACES:
        raise OSError("小屏尚未提供有效的镜像画面")
    seq, rot, gen, page, count = map(int, match.groups()[:5])
    size = int(match[8])
    if size > MAX_BYTES or page >= max(1,count) or max(seq,gen) > 0xffffffff:
        raise OSError("小屏镜像信息超出允许范围")
    return ScreenStamp(seq,rot,gen,page,count,match[6].decode(),match[7].decode()), size


def mirror_png(body, rotation):
    return layer_png(capture_layer(body, rotation))


class ScreenReader:
    def __init__(self):
        self.changed = threading.Condition()
        self.worker = None
        self.closed = False
        self.socket = None
        self.device_headers = {}
        self.source = self.target = None
        self.frame = self.error = None
        self.last_read = self.last_full = self.next_probe = self.lease = self.fast_until = 0
        self.clients = 0
        self.probe_number = self.completed_probe = 0
        self.full_clients = self.calibrate_requested = self.calibrate_done = 0
        self.cache = None
        self.traffic = {}

    def _close_socket(self):
        if self.socket:
            self.socket.close()
            self.socket = None

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify_all()
        if self.worker:
            self.worker.join()

    def _reset(self):
        self.frame = self.error = None
        self.cache = ReplicaCache()
        self.traffic = dict(states=0, fullFrames=0, frozenLayers=0, pixelBytes=0)
        self.calibrate_done = self.calibrate_requested
        self.last_read = self.last_full = self.next_probe = self.lease = self.fast_until = 0

    def invalidate(self):
        with self.changed:
            self.target = self.source = None
            self._reset()
            self.changed.notify_all()

    def bind(self, conn, key, generation, delivery, link, supports_scene=False):
        target = (conn["mode"], conn.get("port"), conn.get("host"), generation, delivery, conn.get("deviceId"), supports_scene)
        with self.changed:
            if self.closed:
                raise OSError("镜像服务已停止")
            if self.target != target:
                self.target = target
                self.source = (conn, key, link)
                self._reset()
                self.changed.notify_all()
            if self.worker is None:
                self.worker = threading.Thread(target=self._capture, name="panel-mirror", daemon=True)
                self.worker.start()
            return self.target

    def interaction(self):
        with self.changed:
            self.fast_until = time.monotonic()+.7
            self.next_probe = 0
            self.changed.notify_all()

    def _wifi_read(self,host,key,path,headers=None):
        if not self.socket:
            self.socket = http.client.HTTPConnection(host, timeout=3)
        try:
            peer_headers = {"X-Panel-Key":key, **self.device_headers}
            verify_wifi_peer(self.socket,peer_headers)
            self.socket.request("GET",path,headers={**peer_headers, **(headers or {})})
            reply = self.socket.getresponse()
            if reply.status == 404 and path in ("/layer","/scene"):
                self._close_socket()
                if path=="/scene":
                    raise SceneUnsupported()
                return b"",b""
            if reply.status != 200:
                raise OSError(f"暂时无法读取小屏镜像（HTTP {reply.status}）")
            line = reply.readline(256)
            blob = reply.read(1 if path=="/scene" else MAX_BYTES+1)
            if reply.will_close:
                self._close_socket()
            return line, blob
        except (OSError,http.client.HTTPException):
            self._close_socket()
            raise

    def _wifi(self, host, key, since):
        head,blob = self._wifi_read(host,key,"/mirror",{"X-Panel-Since":str(since)})
        stamp,size = parse_header(head)
        if len(blob)!=size:
            raise OSError("小屏镜像长度不符")
        return stamp,blob

    def _layer(self, conn, key, link, crc):
        if conn["mode"]=="usb":
            return link.layer_usb(conn,crc)
        head,blob = self._wifi_read(conn["host"],key,"/layer",{"X-Panel-CRC":str(crc)})
        if head and parse_layer_header(head,crc)!=len(blob):
            raise OSError("小屏图层长度不符")
        return blob

    def activity(self):
        with self.changed:
            return self.traffic.copy()

    def asset(self, target, asset_id):
        with self.changed:
            if target is self.target:
                return self.cache.get(asset_id)
            return None

    def gesture_layers(self, target, page, rotation, theme, settings_stamp, read_sheet):
        with self.changed:
            frame, cache = self.frame, self.cache
            if target is not self.target or frame is None or frame.stamp.generation != target[3]:
                raise ValueError("请等待当前小屏画面同步")
            if (rotation, theme) != (frame.stamp.rotation, frame.stamp.theme) or not 0 <= page < frame.stamp.count:
                raise ValueError("小屏页面或方向已更新")
            ahead = page != frame.stamp.page
            if ahead and read_sheet is not None:
                raise ValueError("小屏页面已更新")
            # A second drag can start before the first destination is presented.
            # Only ACKed local slots may be used to look ahead from that page.
            slots = gesture_slots(replace(frame.stamp, page=page) if ahead else frame.stamp, target[4])
            if ahead and slots["data"] is None:
                raise ValueError("预测页面尚未确认下发")

        def fetch(stamp):
            info, body = read_sheet(stamp)
            if body:
                with self.changed:
                    if target is self.target:
                        self.traffic["frozenLayers"] += 1
                        self.traffic["pixelBytes"] += len(body)
            return info, body

        layers = cache.gesture_layers(frame, slots, settings_stamp, fetch if read_sheet else None)
        with self.changed:
            current = self.frame
            if (target is not self.target or current is None or
                    (current.boot, current.stamp.generation, current.stamp.rotation, current.stamp.theme) !=
                    (frame.boot, target[3], rotation, theme) or
                    (read_sheet is not None and current.stamp.page != page)):
                raise ValueError("小屏状态已更新，请重新读取手势图层")
            return layers

    def _capture(self):
        socket_target = None
        last_scene = None
        try:
            while True:
                with self.changed:
                    while True:
                        if self.closed:
                            return
                        now = time.monotonic()
                        if self.target is not None and (self.clients or now < self.lease):
                            if now >= self.next_probe:
                                break
                            self.changed.wait(self.next_probe-now)
                        else:
                            self._close_socket()
                            self.changed.wait()
                    target, (conn, key, link) = self.target, self.source
                    self.probe_number += 1
                    probe = self.probe_number
                    previous = self.frame
                    cache = self.cache
                    force = self.calibrate_requested
                    calibrate = force != self.calibrate_done
                    raw = self.full_clients > 0
                if target is not socket_target:
                    self._close_socket()
                    self.device_headers = {"X-Panel-Device":conn["deviceId"]} if conn.get("deviceId") else {}
                    socket_target = target
                    supported = target[-1]
                    last_scene = None
                frame = error = scene = None
                took_full = False
                counts = dict(states=0,fullFrames=0,frozenLayers=0,pixelBytes=0)
                def fetch_layer(crc):
                    blob = self._layer(conn,key,link,crc)
                    if blob:
                        counts["frozenLayers"] += 1
                        counts["pixelBytes"] += len(blob)
                    return blob
                try:
                    if supported:
                        try:
                            scene = (parse_scene(self._wifi_read(conn["host"],key,"/scene")[0]) if conn["mode"]=="wifi"
                                     else link.scene_usb(conn))
                            counts["states"] = 1
                        except SceneUnsupported:
                            supported = False
                        except InvalidScene:
                            scene = None
                    new_boot = scene and (last_scene is None or scene.boot!=last_scene.boot)
                    if scene and previous and not (raw or calibrate or new_boot):
                        if scene==last_scene and previous.stamp==scene.stamp and previous.sync=="replica":
                            frame = previous
                        else:
                            try:
                                frame = cache.resolve(scene,target[4],fetch_layer)
                            except (ValueError,OSError,http.client.HTTPException):
                                # A missing, stale or invalid layer can always be repaired by the real raster.
                                frame = None
                    if frame is None:
                        since = previous.stamp.sequence if (previous and not new_boot and not calibrate and
                                previous.sync!="replica" and now-self.last_full<15) else 0
                        if conn["mode"] == "wifi":
                            stamp, blob = self._wifi(conn["host"],key,since)
                        else:
                            stamp, blob = link.mirror_usb(conn,since)
                        if blob:
                            counts["fullFrames"] = 1
                            counts["pixelBytes"] += len(blob)
                            frame = cache.captured(scene.boot if scene else 0, stamp, blob,
                                                   "calibrated" if calibrate or (scene and not raw) else "full")
                            took_full = True
                        elif previous and previous.stamp==stamp:
                            frame = previous
                        else:
                            raise OSError("正在等待小屏完整画面")
                    last_scene = scene
                except (OSError, http.client.HTTPException, ValueError) as exc:
                    error = str(exc) or "无法读取小屏镜像"
                with self.changed:
                    if target is not self.target:
                        continue
                    for name,n in counts.items():
                        self.traffic[name] += n
                    finished = time.monotonic()
                    self.error, self.last_read, self.completed_probe = error, finished, probe
                    if error:
                        self.frame = None
                        self.next_probe = finished+.4
                    else:
                        self.frame = frame
                        if took_full:
                            self.last_full = finished
                            self.calibrate_done = force
                        if previous and frame.stamp != previous.stamp:
                            self.fast_until = max(self.fast_until, finished+.45)
                        # Pace from capture start. A slow transfer already consumed its budget.
                        period = (.016 if scene else .035) if self.fast_until > finished else .085
                        self.next_probe = max(now+period, finished+.004)
                    self.changed.notify_all()
        finally:
            self._close_socket()

    def latest(self, target, etag=None, wait=False, full=False, calibrate=False, fresh=False):
        started = time.monotonic()
        deadline = started+1.1
        with self.changed:
            self.clients += 1
            self.full_clients += int(full or calibrate)
            if calibrate:
                self.calibrate_requested += 1
            if calibrate or fresh:
                self.next_probe = 0
            token = self.calibrate_requested
            # A post-command read must also exclude an older capture still in flight.
            after_probe = self.probe_number
            self.changed.notify_all()
            try:
                while True:
                    if self.closed or target is not self.target:
                        raise ValueError("连接目标已变更，请等待新设备的画面")
                    now = time.monotonic()
                    if self.error and now < self.next_probe:
                        raise OSError(self.error)
                    if self.frame and self.last_read >= started-.12:
                        ready = ((not full or self.frame.sync!="replica") and (not calibrate or self.calibrate_done>=token)
                                 and (not fresh or self.completed_probe>after_probe))
                        if ready and (not wait or self.frame.etag != etag or now >= deadline):
                            if wait:
                                # Cover the short gap while the browser presents the frame and resubscribes.
                                self.lease = now+.12
                            return self.frame
                    self.changed.wait(deadline-now if wait and deadline > now else None)
            finally:
                self.clients -= 1
                self.full_clients -= int(full or calibrate)
