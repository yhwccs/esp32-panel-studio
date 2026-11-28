"""City settings and an independent Open-Meteo weather worker."""
from datetime import datetime
from http.client import HTTPException
import json
import math
from queue import Empty, Queue
import threading
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


REQUEST_SECONDS = 9
MAX_RESPONSE = 262144
_network_slots = threading.BoundedSemaphore(4)


def request_data(url, query, cancel=None):
    req = Request(url + "?" + urlencode(query), headers={"User-Agent": "PanelStudio/1.0", "Accept": "application/json"})
    if not _network_slots.acquire(blocking=False):
        raise OSError("天气服务正在处理请求，请稍后重试")
    deadline = time.monotonic() + REQUEST_SECONDS
    answer = Queue(maxsize=1)

    def read():
        # urllib's socket timeout is per read. Bound slow headers and trickling bodies
        # separately from the caller so a previous city cannot hold the weather worker.
        try:
            body = bytearray()
            with urlopen(req, timeout=REQUEST_SECONDS) as response:
                while time.monotonic() < deadline and not (cancel and cancel.is_set()):
                    chunk = response.read1(32768)
                    if not chunk:
                        result = json.loads(body)
                        if isinstance(result, dict) and not result.get("error"):
                            answer.put(result)
                            return
                        break
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE:
                        break
        except (URLError, OSError, ValueError, HTTPException):
            pass
        finally:
            _network_slots.release()
        answer.put(None)

    threading.Thread(target=read, daemon=True).start()
    while not (cancel and cancel.is_set()):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = answer.get(timeout=min(.25, remaining))
            if result is not None:
                return result
            break
        except Empty:
            continue
    raise OSError("暂时无法访问天气服务，请稍后重试")


def coordinate(value, maximum):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > maximum:
        raise ValueError("请选择有效的天气位置")
    return round(value, 2)


def location_data(data):
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80 or not name.isprintable():
        raise ValueError("请输入有效的地点名称")
    return {"name": name.strip(), "latitude": coordinate(data.get("latitude"), 90),
            "longitude": coordinate(data.get("longitude"), 180)}


def search_cities(query):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 80 or not query.isprintable():
        raise ValueError("请输入城市或区县名称")
    query = query.strip()
    def search(term):
        data = request_data("https://geocoding-api.open-meteo.com/v1/search",
                            {"name": term, "language": "zh", "count": 10, "format": "json"})
        results = []
        rows = data.get("results", [])
        if not isinstance(rows, list):
            raise OSError("天气服务返回了无效的城市列表")
        for item in rows:
            if not isinstance(item, dict):
                continue
            try:
                place = location_data(item)
            except ValueError:
                continue
            results.append({**place, "region": item.get("admin1") or "", "country": item.get("country") or ""})
        return results
    results = search(query)
    if not results and len(query) > 2 and query[-1] in "市县区":
        results = search(query[:-1])
    return results


WEATHER_CODES = {
    0:"晴", 1:"大部晴朗", 2:"多云", 3:"阴", 45:"雾", 48:"冻雾",
    51:"小毛毛雨", 53:"毛毛雨", 55:"浓毛毛雨", 56:"冻毛毛雨", 57:"冻毛毛雨",
    61:"小雨", 63:"中雨", 65:"大雨", 66:"冻雨", 67:"强冻雨",
    71:"小雪", 73:"中雪", 75:"大雪", 77:"米雪", 80:"小阵雨", 81:"阵雨",
    82:"强阵雨", 85:"阵雪", 86:"强阵雪", 95:"雷雨", 96:"雷雨伴冰雹", 99:"强雷雨伴冰雹",
}


def fetch_weather(location, cancel=None):
    data = request_data("https://api.open-meteo.com/v1/forecast", {
        "latitude": location["latitude"], "longitude": location["longitude"], "timezone": "auto",
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min", "wind_speed_unit": "kmh", "forecast_days": 1}, cancel)
    try:
        current, daily = data["current"], data["daily"]
        code = int(current["weather_code"])
        stamp = datetime.fromisoformat(current["time"])
        result = {"condition": WEATHER_CODES.get(code, "天气"), "code": code, "day": bool(current["is_day"]),
                  "observed": stamp.isoformat(timespec="minutes")}
        fields = {"temperature": current["temperature_2m"], "feels": current["apparent_temperature"],
                  "humidity": current["relative_humidity_2m"], "wind": current["wind_speed_10m"],
                  "high": daily["temperature_2m_max"][0], "low": daily["temperature_2m_min"][0]}
        for key, number in fields.items():
            if type(number) not in (float, int) or not math.isfinite(number):
                raise ValueError()
            result[key] = round(number, 1)
        return result
    except (TypeError, ValueError, KeyError, IndexError, OverflowError) as exc:
        raise OSError("天气服务暂时缺少有效观测") from exc


class WeatherFeed:
    def __init__(self, directory, refresh):
        self.file = directory / "weather.json"
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.refresh = refresh
        self.mode, self.location, self.reading = "auto", None, {}
        self.revision = 0
        self.status = "unconfigured"
        if self.file.exists():
            try:
                saved = json.loads(self.file.read_text("utf-8"))
                place = location_data(saved["location"])
                if saved["mode"] in ("auto", "manual"):
                    self.mode, self.location, self.status = saved["mode"], place, "loading"
                    if type(saved.get("revision")) is int and saved["revision"] >= 0:
                        self.revision = saved["revision"]
            except (OSError, KeyError, TypeError, ValueError):
                pass

    def config(self):
        with self.lock:
            return {"mode": self.mode, "location": self.location, "revision": self.revision}

    def snapshot(self):
        with self.lock:
            return {**self.reading, "location": self.location, "status": self.status,
                    "mode": self.mode, "revision": self.revision}

    def configure(self, data):
        place, mode = location_data(data), data.get("mode", "manual")
        if mode not in ("auto", "manual"):
            raise ValueError("请选择自动定位或手动城市")
        with self.lock:
            current = {"mode": self.mode, "location": self.location, "revision": self.revision}
            if mode == "auto" and ((data.get("passive") is True and self.mode == "manual") or
                                   data.get("expectedRevision", self.revision) != self.revision):
                return {**current, "superseded": True}
            if self.mode == mode and self.location == place:
                return current
            config = {"mode": mode, "location": place, "revision": self.revision + 1}
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(config, ensure_ascii=False), "utf-8")
            tmp.replace(self.file)
            if self.location != place:
                self.reading, self.status = {}, "loading"
            self.mode, self.location, self.revision = mode, place, config["revision"]
            self.wake.set()
        self.refresh.set()
        return config

    def run(self, stop):
        while not stop.is_set():
            self.wake.clear()
            with self.lock:
                place = self.location
            delay = None
            if place:
                try:
                    reading = fetch_weather(place, self.wake)
                except OSError:
                    reading = None
                with self.lock:
                    if self.location == place:
                        if reading:
                            self.reading, self.status = reading, "ready"
                        else:
                            self.status = "stale" if self.reading else "error"
                self.refresh.set()
                delay = 900 if reading else 60
            if not stop.is_set():
                self.wake.wait(delay)
