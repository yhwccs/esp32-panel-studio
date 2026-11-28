from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PIL import Image

from desktop.display import encode_frame
from desktop.scene import parse_scene
from desktop.screen import ScreenReader, mirror_png, parse_header
from desktop.server import Studio
from desktop.transport import PageUnavailable, parse_display_status


class MirrorTests(unittest.TestCase):
    def test_local_apps_are_valid_on_all_physical_screen_protocols(self):
        for surface in ("functions", "mouse"):
            with self.subTest(surface=surface):
                proof = parse_display_status(
                    f"FRAMES=2 PAINTS=1 SHOWGEN=3 SHOWPAGE=0 SHOWFRAME=1 VIEW={surface} DISPLAY={surface}")
                self.assertEqual((proof["view"], proof["surface"]), (surface, surface))
                header = f"MIRROR/1 10 90 3 0 2 {surface} light 0\n".encode()
                scene = f"SCENE/1 5 10 3 0 2 90 light {surface} 123 none 0 0 -1 -1 0 0 0\n".encode()
                self.assertEqual(parse_header(header)[0], parse_scene(scene).stamp)
                self.assertEqual(parse_scene(scene).stamp.surface, surface)

    def test_mirror_expands_every_rgb565_level_like_the_panel(self):
        # Literal packets cross row boundaries and cover every RGB565 word.
        pixels = 368 * 448
        palette = b"".join(word.to_bytes(2, "big") for word in range(65536))
        raw = (palette * 3)[:pixels * 2]
        encoded = bytearray()
        for start in range(0, len(raw), 256):
            literal = raw[start:start + 256]
            encoded.append(len(literal) // 2 - 1)
            encoded.extend(literal)
        expected = bytearray()
        for word in range(65536):
            red, green, blue = word >> 11, (word >> 5) & 63, word & 31
            expected.extend(((red << 3) | (red >> 2), (green << 2) | (green >> 4),
                             (blue << 3) | (blue >> 2)))
        with Image.open(BytesIO(mirror_png(bytes(encoded), 0))) as actual:
            self.assertEqual(actual.tobytes(), (expected * 3)[:pixels * 3])

    def test_physical_565_orientation_bounds_and_headers(self):
        photo=Image.new("RGB",(368,448),"#000000")
        for xy, c in [((0,0),(255,0,0)),((367,0),(0,255,0)),((0,447),(0,0,255)),((367,447),(255,255,255))]:
            photo.putpixel(xy,c)
        encoded=encode_frame(photo)
        for angle in (0,90,180,270):
            with Image.open(BytesIO(mirror_png(encoded,angle))) as actual:
                expected=photo.rotate(angle,expand=True)
                self.assertEqual((actual.size,actual.tobytes()), (expected.size,expected.tobytes()))
        for blob in (b"",encoded[:-1],encoded+b"\x00\xff\xff"):
            with self.assertRaises(OSError): mirror_png(blob,0)
        with self.assertRaises(OSError): parse_header(b"MIRROR/1 3 90 1 0 2 data light 340001\n")
        with self.assertRaises(OSError): parse_header(b"MIRROR/1 3 90 1 2 2 data light 0\n")
        self.assertEqual(parse_header(b"MIRROR/1 5 90 11 1 2 data light 17\r\n")[0].page,1)
        self.assertEqual(parse_display_status("FRAMES=1 PAINTS=2 SHOWGEN=3 SHOWPAGE=0 SHOWFRAME=1 VIEW=data DISPLAY=data MIRROR=34 PALETTE=1")["mirror"],34)

    def test_wifi_snapshot_dedup_and_target_scoped_control(self):
        data=encode_frame(Image.new("RGB",(368,448),"blue"))
        queries=[]
        class Device(BaseHTTPRequestHandler):
            protocol_version="HTTP/1.1"
            def do_GET(self):
                self.assert_request()
                since=self.headers["X-Panel-Since"]
                queries.append(since)
                payload=data if since=="0" else b""
                body=f"MIRROR/1 7 0 9 0 1 settings light {len(payload)}\n".encode()+payload
                self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def assert_request(self):
                assert self.path=="/mirror" and self.headers["X-Panel-Key"]=="pair"
            def log_message(self,*_): pass
        with ThreadingHTTPServer(("127.0.0.1",0),Device) as board, TemporaryDirectory() as temp:
            worker=threading.Thread(target=board.serve_forever,daemon=True)
            worker.start()
            reader=ScreenReader()
            try:
                conn={"mode":"wifi","host":f"127.0.0.1:{board.server_port}"}
                target=reader.bind(conn,"pair",9,1,None)
                first=reader.latest(target)
                time.sleep(.14)
                self.assertEqual(reader.latest(target),first)
                self.assertEqual(queries,["0","7"])
            finally:
                reader.close()
                board.shutdown()
                worker.join()
            studio=Studio(Path(temp))
            conn={"mode":"usb","port":"COM8","host":""}
            studio.connection=conn
            studio.status.update(connected=True,display={"mirror":3})
            base=dict(generation=studio.generation,target=conn)
            with patch.object(studio.link,"remote_view") as remote:
                studio.screen_control(dict(base,action="tap",rotation=90,x=447,y=367))
                self.assertEqual(remote.call_args.args[-1],"tap 447 367 90")
                studio.screen_control(dict(base,action="drawer",open=False))
                self.assertEqual(remote.call_args.args[-1],"data 0")
                for bad in (dict(target={**conn,"port":"COM9"},action="page",page=0),
                            dict(generation=studio.generation+1,action="page",page=0),
                            dict(action="page",page=-1),dict(action="tap",rotation=0,x=400,y=0)):
                    with self.assertRaises(ValueError): studio.screen_control({**base,**bad})
                self.assertEqual(remote.call_count,2)
            studio.link.delivery=SimpleNamespace(requested_page=None)
            with patch.object(studio.link,"remote_view",side_effect=[PageUnavailable(),None]) as remote:
                studio.screen_control(dict(base,action="page",page=1))
                self.assertEqual(studio.link.delivery.requested_page,1)
                self.assertEqual(remote.call_count,2)

    def test_tabs_share_capture_and_switching_devices_wakes_subscribers(self):
        from concurrent.futures import ThreadPoolExecutor
        from desktop.screen import ScreenStamp
        frame=encode_frame(Image.new("RGB",(368,448),"blue"))
        release=threading.Event()
        entered=threading.Event()
        sequence=[1]
        queries=[]
        def snapshot(_conn,since):
            queries.append(since)
            entered.set()
            release.wait(2)
            stamp=ScreenStamp(sequence[0],0,9,0,1,"data","dark")
            return stamp,frame if since!=stamp.sequence else b""
        reader=ScreenReader()
        target=reader.bind({"mode":"usb","port":"fake"},"",9,1,SimpleNamespace(mirror_usb=snapshot))
        try:
            with ThreadPoolExecutor(2) as pool:
                a=pool.submit(reader.latest,target)
                b=pool.submit(reader.latest,target)
                self.assertTrue(entered.wait(1))
                release.set()
                first=a.result(2)
                self.assertEqual(b.result(2),first)
                self.assertEqual(queries,[0])
                a=pool.submit(reader.latest,target,first.etag,True)
                b=pool.submit(reader.latest,target,first.etag,True)
                sequence[0]=2
                second=a.result(2)
                self.assertEqual(b.result(2),second)
                self.assertNotEqual(first.etag,second.etag)
                waiting=pool.submit(reader.latest,target,second.etag,True)
                reader.invalidate()
                with self.assertRaises(ValueError): waiting.result(2)
            time.sleep(.2)
            count=len(queries)
            time.sleep(.2)
            self.assertEqual(len(queries),count)
        finally:
            reader.close()

