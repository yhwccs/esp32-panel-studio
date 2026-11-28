from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PIL import Image

from desktop import replica
from desktop.display import encode_frame
from desktop.scene import ScreenStamp
from desktop.server import Handler, Studio


class GestureLayerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.studio = Studio(Path(directory.name))
        self.addCleanup(self.studio.close)
        self.studio.connection = {"mode":"usb", "port":"COM8", "host":""}
        self.gen, self.boot = self.studio.generation, 307
        self.display = {"mirror":12, "scene":True, "settingsLayer":True, "settingsStamp":82}
        self.studio.status.update(connected=True, display=self.display)
        self.payloads = [encode_frame(Image.new("RGB", (368,448), color))
                         for color in ("red", "green", "blue", "white")]
        self.slots = {(p,0): SimpleNamespace(payload=self.payloads[p]) for p in (0,2,3)}
        self.studio.link.delivery = SimpleNamespace(frames=self.slots)
        self.target = self.studio.screen_target(self.gen)
        self.reader = self.studio.screen_reader
        self.stamp = ScreenStamp(10, 0, self.gen, 0, 4, "data", "dark")
        self.frame = self.reader.cache.captured(self.boot, self.stamp, self.payloads[0], "calibrated")
        self.reader.frame = self.frame
        self.sheet = self.payloads[1]
        sheet_crc = replica.physical_crc(replica.capture_layer(self.sheet, 0), 0)
        self.info = SimpleNamespace(boot=self.boot, rotation=0, theme="dark", stamp=82, crc=sheet_crc)
        self.studio.link.settings_layer = Mock(return_value=(self.info, self.sheet))
        self.studio.link.remote_view = Mock(side_effect=AssertionError("prefetch sent a view command"))

    def prefetch(self):
        return self.studio.gesture_layers(self.gen, 0, 0, "dark")

    def test_cold_settings_and_adjacent_acknowledged_pages_without_switching(self):
        first = self.prefetch()
        self.assertEqual((first["previous"]["page"], first["next"]["page"]), (3,2))
        self.assertEqual(first["data"], self.frame.asset.key)
        sheet = self.reader.asset(self.target, first["settings"])
        self.assertEqual(sheet.crc, self.info.crc)
        self.assertEqual(self.prefetch(), first)
        self.studio.link.settings_layer.assert_called_once_with(self.studio.connection, self.studio.key, None)
        self.studio.link.remote_view.assert_not_called()
        self.assertEqual(self.reader.activity()["pixelBytes"], len(self.sheet))
        version = self.studio.gesture_version(self.frame)
        self.slots[(1,0)] = SimpleNamespace(payload=self.payloads[1])
        self.assertNotEqual(version, self.studio.gesture_version(self.frame))
        self.assertEqual(self.prefetch()["next"]["page"], 1)
        self.assertEqual(self.studio.link.settings_layer.call_count, 1)

    def test_settings_failure_preserves_ready_pages_and_rejects_wrong_pixels_or_boot(self):
        self.info.crc ^= 1
        for result in ((self.info,self.sheet), (self.info,b"")):
            self.studio.link.settings_layer.return_value = result
            layers = self.prefetch()
            self.assertIsNone(layers["settings"])
            self.assertEqual(layers["previous"]["page"], 3)
        self.info.crc ^= 1
        self.info.boot += 1
        self.assertIsNone(self.prefetch()["settings"])
        self.studio.link.settings_layer.side_effect = OSError("unavailable")
        self.assertIsNotNone(self.prefetch()["data"])
        with self.assertRaises(ValueError):
            self.studio.gesture_layers(self.gen, 0, 90, "dark")
        self.studio.link.remote_view.assert_not_called()

    def test_local_neighbours_remain_available_during_slow_cold_sheet_read(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*_):
            entered.set()
            release.wait(3)
            return self.info, self.sheet
        self.studio.link.settings_layer.side_effect = slow
        with ThreadPoolExecutor(2) as pool:
            pending = pool.submit(self.prefetch)
            try:
                self.assertTrue(entered.wait(1))
                ready = pool.submit(self.studio.gesture_layers, self.gen, 0, 0, "dark", True).result(1)
                self.assertIsNone(ready["settings"])
                self.assertEqual(ready["next"]["page"], 2)
            finally:
                release.set()
            ready = pending.result(1)
        self.assertEqual(self.studio.gesture_layers(self.gen, 0, 0, "dark", True), ready)
        self.assertEqual(self.studio.link.settings_layer.call_count, 1)

    def test_usb_gesture_hint_does_not_wait_for_inflight_serial_packet_or_send_a_view(self):
        hint = dict(target=self.studio.connection, generation=self.gen)
        with ThreadPoolExecutor(1) as pool:
            with self.studio.link.guard:
                pool.submit(self.studio.gesture_start, hint).result(1)
        self.assertEqual(self.studio.link.usb_focus, ("COM8", self.gen))
        for bad in ({**hint, "generation":self.gen+1},
                    {**hint, "target":{**hint["target"], "port":"COM9"}}):
            with self.assertRaises(ValueError):
                self.studio.gesture_start(bad)
        self.studio.link.remote_view.assert_not_called()

    def test_stamp_token_and_conditional_cache_refresh(self):
        initial = self.prefetch()
        before = self.studio.gesture_version(self.frame)
        self.display["settingsStamp"] += 1
        self.assertNotEqual(self.studio.gesture_version(self.frame), before)
        self.studio.link.settings_layer.return_value = (self.info, b"")
        self.assertEqual(self.prefetch()["settings"], initial["settings"])
        self.studio.link.settings_layer.assert_called_with(self.studio.connection, self.studio.key, self.info.stamp)
        new_sheet = self.payloads[3]
        info = SimpleNamespace(boot=self.boot, rotation=0, theme="dark", stamp=83,
                               crc=replica.physical_crc(replica.capture_layer(new_sheet,0),0))
        self.studio.link.settings_layer.return_value = (info, new_sheet)
        layer_id = self.prefetch()["settings"]
        self.assertNotEqual(layer_id, initial["settings"])
        self.studio.link.settings_layer.reset_mock()
        self.assertEqual(self.prefetch()["settings"], layer_id)
        self.studio.link.settings_layer.assert_not_called()

    def test_cached_lookahead_follows_acknowledged_pages_before_physical_confirmation(self):
        for expected_page, previous, following in ((2,0,3), (3,2,0)):
            layers = self.studio.gesture_layers(self.gen, expected_page, 0, "dark", True)
            self.assertEqual((layers["previous"]["page"], layers["next"]["page"]), (previous,following))
            data = self.reader.asset(self.target, layers["data"])
            self.assertEqual(data.image.tobytes(), replica.capture_layer(self.payloads[expected_page], 0).tobytes())
        self.assertEqual(self.reader.frame.stamp.page, 0)
        for args in ((self.gen,1,0,"dark",True), (self.gen,8,0,"dark",True), (self.gen,2,0,"dark",False),
                     (self.gen,2,0,"light",True), (self.gen,2,90,"dark",True), (self.gen+1,2,0,"dark",True)):
            with self.assertRaises(ValueError):
                self.studio.gesture_layers(*args)
        self.studio.link.settings_layer.assert_not_called()
        self.studio.link.remote_view.assert_not_called()

    def test_http_contract_and_capability_header_even_on_304(self):
        def dispatch(path, headers=None):
            request = SimpleNamespace(path=path, headers=headers or {}, studio=self.studio, local=lambda: True,
                                      respond=lambda *args: args, json=lambda *args: args)
            return Handler.do_GET(request)
        path = f"/api/gesture-layers?generation={self.gen}&page=0&rotation=0&theme=dark"
        self.assertEqual(dispatch(path, {"Sec-Fetch-Site":"cross-site"})[0], 403)
        self.assertEqual(dispatch("/api/gesture-layers")[0], 409)
        code, layers = dispatch(path)
        self.assertEqual((code,set(layers)), (200, {"previous","next","data","settings"}))
        self.studio.read_screen = Mock(return_value=self.frame)
        response = dispatch("/api/screen", {"If-None-Match": self.frame.etag})
        self.assertEqual(response[0], 304)
        self.assertEqual(response[3]["X-Panel-Gestures"], self.studio.gesture_version(self.frame))
        self.display.pop("settingsLayer")
        self.assertNotIn("X-Panel-Gestures", dispatch("/api/screen")[3])
        self.assertEqual(dispatch(path)[0], 409)
