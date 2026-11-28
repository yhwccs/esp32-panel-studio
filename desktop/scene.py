"""Absolute, pixel-verified display state reported by the physical panel."""
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass
from functools import cached_property
import http.client
import re
import threading

from . import replica

PANEL_VIEWS = ("data", "settings", "waiting", "functions", "mouse")
PANEL_SURFACES = (*PANEL_VIEWS, "transition", "none")


@dataclass(frozen=True)
class ScreenStamp:
    sequence: int
    rotation: int
    generation: int
    page: int
    count: int
    surface: str
    theme: str

    def headers(self):
        return {"X-Panel-Sequence":str(self.sequence), "X-Panel-Rotation":str(self.rotation),
                "X-Panel-Generation":str(self.generation), "X-Panel-Page":str(self.page),
                "X-Panel-Pages":str(self.count), "X-Panel-Surface":self.surface, "X-Panel-Theme":self.theme}


@dataclass(frozen=True)
class Scene:
    boot: int
    stamp: ScreenStamp
    crc: int
    motion: str
    extent: int
    direction: int
    origin: int
    destination: int
    base_crc: int
    sheet_crc: int
    overlay: bool


class InvalidScene(OSError):
    pass


def parse_scene(line):
    fields = line.split()
    if len(fields) != 18 or fields[0] != b"SCENE/1":
        raise InvalidScene("小屏返回了无效的同步状态")
    try:
        boot, seq, gen, page, count, rotation = map(int, fields[1:7])
        theme, surface = (s.decode("ascii") for s in fields[7:9])
        crc = int(fields[9])
        motion = fields[10].decode("ascii")
        extent, direction, origin, dest, base, sheet, overlay = map(int, fields[11:])
        width,height = (448,368) if rotation in (90,270) else (368,448)
        if (not all(0 <= n <= 0xffffffff for n in (boot,seq,gen,crc,base,sheet)) or
            not (0 <= count <= 8 and 0 <= page < max(count,1)) or rotation not in (0,90,180,270)
            or theme not in ("light","dark") or surface not in PANEL_SURFACES
            or motion not in ("none","page","drawer","functions") or overlay not in (0,1)
            or not all(-1 <= p < max(count,1) for p in (origin,dest))
            or not 0 <= extent <= (width if motion=="page" else height)
            or (motion=="page" and direction not in (-1,1))
            or (motion!="page" and direction!=0)):
            raise ValueError()
        stamp = ScreenStamp(seq,rotation,gen,page,count,surface,theme)
        return Scene(boot,stamp,crc,motion,extent,direction,origin,dest,base,sheet,bool(overlay))
    except (ValueError,UnicodeError):
        raise InvalidScene("小屏返回了无效的同步状态") from None


def parse_layer_header(line, expected):
    m = re.fullmatch(rb"LAYER/1 (\d{1,10}) (\d{1,6})\r?\n",line)
    if not m or int(m[1]) != expected or not 0 < int(m[2]) <= 340000:
        raise OSError("小屏图层信息无效")
    return int(m[2])


class SceneUnsupported(OSError):
    pass


@dataclass
class Asset:
    image: object
    crc: int
    key: str

    @cached_property
    def png(self):
        return replica.layer_png(self.image)


@dataclass
class ScreenFrame:
    stamp: ScreenStamp
    asset: Asset
    etag: str
    sync: str
    recipe: dict | None = None
    boot: int = 0


def gesture_slots(stamp, delivery):
    """Choose ACKed layers exactly as nextReadyPage and pageSource do on the board."""
    slots = dict(data=None, previous=None, next=None)
    if delivery is None or not stamp.count:
        return slots
    frames = delivery.frames.copy()
    axis = (stamp.rotation // 90) % 2
    pages = {}
    for page in range(stamp.count):
        for source in (axis, 1-axis):
            slot = frames.get((page, source))
            if slot is not None:
                pages[page] = (page, source, slot.payload)
                break
    slots["data"] = pages.get(stamp.page)
    for name, direction in (("previous", -1), ("next", 1)):
        for offset in range(1, stamp.count):
            candidate = (stamp.page + direction * offset) % stamp.count
            if candidate in pages:
                slots[name] = pages[candidate]
                break
    return slots


class ReplicaCache:
    def __init__(self):
        self.assets = OrderedDict()
        self.lock = threading.Lock()
        self.sheet_lock = threading.Lock()
        self.gesture_sheet = None

    def get(self, key):
        with self.lock:
            asset = self.assets.get(key)
            if asset is not None:
                self.assets.move_to_end(key)
            return asset

    def add(self, boot, rotation, image, crc):
        key = f"{boot:x}-{rotation}-{crc:08x}"
        with self.lock:
            if key not in self.assets:
                self.assets[key] = Asset(image,crc,key)
                if len(self.assets)>32:
                    self.assets.popitem(last=False)
            self.assets.move_to_end(key)
            return self.assets[key]

    def _layer(self, scene, crc, page, delivery, fetch):
        rot = scene.stamp.rotation
        key = f"{scene.boot:x}-{rot}-{crc:08x}"
        cached = self.get(key)
        if cached is not None:
            return cached
        if page >= 0 and delivery is not None:
            axis = (rot//90)%2
            for orientation in (axis,1-axis):
                slot = delivery.frames.get((page,orientation))
                if slot is None:
                    continue
                image = replica.page_layer(slot.payload,orientation,rot,scene.stamp.theme)
                if replica.physical_crc(image,rot) == crc:
                    return self.add(scene.boot,rot,image,crc)
        if fetch:
            payload = fetch(crc)
            if payload:
                image = replica.capture_layer(payload,rot)
                if replica.physical_crc(image,rot) == crc:
                    return self.add(scene.boot,rot,image,crc)
        return None

    @staticmethod
    def frame(boot, stamp, asset, sync, recipe=None):
        tag = f'"{boot:x}-{stamp.generation:x}-{stamp.sequence:x}-{asset.crc:08x}"'
        return ScreenFrame(stamp,asset,tag,sync,recipe,boot)

    def _settings_sheet(self, frame, settings_stamp, fetch):
        # A cache-only caller can obtain local page assets while another browser
        # tab or a slow USB connection is still requesting a new settings sheet.
        with self.sheet_lock if fetch is not None else nullcontext():
            with self.lock:
                cached = self.gesture_sheet
            if cached and (cached[0].boot, cached[0].rotation, cached[0].theme) != (
                    frame.boot, frame.stamp.rotation, frame.stamp.theme):
                cached = None
            if cached and settings_stamp is not None and settings_stamp == cached[0].stamp:
                return self.add(frame.boot, frame.stamp.rotation, cached[1].image, cached[1].crc)
            if fetch is None:
                return None
            info, body = fetch(cached[0].stamp if cached else None)
            if (info.boot, info.rotation, info.theme) != (frame.boot, frame.stamp.rotation, frame.stamp.theme):
                return None
            if body:
                image = replica.capture_layer(body, info.rotation)
                if replica.physical_crc(image, info.rotation) != info.crc:
                    return None
            elif cached and (info.stamp, info.crc) == (cached[0].stamp, cached[1].crc):
                image = cached[1].image
            else:
                return None
            asset = self.add(info.boot, info.rotation, image, info.crc)
            with self.lock:
                self.gesture_sheet = (info, asset)
            return asset

    def gesture_layers(self, frame, slots, settings_stamp, fetch):
        """Prewarm immutable images without changing the board's displayed page or drawer."""
        result = dict(previous=None, next=None, data=None, settings=None)
        for name, slot in slots.items():
            if slot is None:
                continue
            page, axis, payload = slot
            image = replica.page_layer(payload, axis, frame.stamp.rotation, frame.stamp.theme)
            crc = replica.physical_crc(image, frame.stamp.rotation)
            key = self.add(frame.boot, frame.stamp.rotation, image, crc).key
            result[name] = key if name == "data" else dict(page=page, id=key)
        try:
            sheet = self._settings_sheet(frame, settings_stamp, fetch)
        except (ValueError, OSError, http.client.HTTPException):
            sheet = None
        if sheet:
            result["settings"] = sheet.key
        return result

    def resolve(self, scene, delivery, fetch):
        stamp = scene.stamp
        if scene.overlay or scene.motion == "none":
            page = stamp.page if stamp.surface=="data" and not scene.overlay else -1
            visible = self._layer(scene,scene.crc,page,delivery,None)
            if visible:
                return self.frame(scene.boot,stamp,visible,"replica",{"kind":"page","base":visible.key})
            return None
        base = self._layer(scene,scene.base_crc,scene.origin,delivery,fetch)
        sheet = self._layer(scene,scene.sheet_crc,scene.destination,delivery,fetch)
        if not base or not sheet:
            return None
        slide = scene.motion=="page"
        if slide:
            image = replica.compose_slide(base.image,sheet.image,scene.direction,scene.extent)
        else:
            image = replica.compose_drawer(base.image,sheet.image,scene.extent,from_bottom=scene.motion=="functions")
        if replica.physical_crc(image,stamp.rotation) != scene.crc:
            return None
        # The composite is short lived. The browser needs only the two immutable layers.
        visible = Asset(image,scene.crc,"")
        recipe = dict(kind="slide" if slide else scene.motion,base=base.key,sheet=sheet.key,
                      direction=scene.direction,extent=scene.extent)
        return self.frame(scene.boot,stamp,visible,"replica",recipe)

    def captured(self, boot, stamp, blob, sync):
        image = replica.capture_layer(blob,stamp.rotation)
        crc = replica.physical_crc(image,stamp.rotation)
        visible = self.add(boot,stamp.rotation,image,crc)
        return self.frame(boot,stamp,visible,sync)
