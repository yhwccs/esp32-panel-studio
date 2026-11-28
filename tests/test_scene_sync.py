import unittest
import time
from types import SimpleNamespace
from PIL import Image

from desktop import replica
from desktop.display import encode_frame
from desktop.scene import ReplicaCache, Scene, ScreenStamp, parse_scene
from desktop.screen import ScreenReader
from desktop.transport import PanelLink


class SceneBoard:
    def __init__(self):
        self.colors = [encode_frame(Image.new("RGB",(368,448),color)) for color in ("blue","green","red")]
        self.crcs = [replica.physical_crc(replica.capture_layer(data,0),0) for data in self.colors]
        self.boot,self.seq,self.page,self.color = 101,100,0,0
        self.pixels = 0

    def scene_usb(self, conn):
        stamp = ScreenStamp(self.seq,0,5,self.page,2,"data","dark")
        return Scene(self.boot,stamp,self.crcs[self.color],"none",0,0,-1,-1,0,0,False)

    def mirror_usb(self, conn, since):
        if since==self.seq:
            return self.scene_usb(conn).stamp,b""
        self.pixels += 1
        return self.scene_usb(conn).stamp,self.colors[self.color]


class SceneSyncTests(unittest.TestCase):
    def test_functions_drawer_reads_top_rows_of_sheet_at_the_bottom_in_every_rotation(self):
        cache = ReplicaCache()
        for rotation in (0, 90, 180, 270):
            w,h = (448,368) if rotation % 180 else (368,448)
            base = Image.new("I;16", (w,h), 15)
            sheet = Image.new("I;16", (w,h), 310)
            sheet.paste(Image.new("I;16", (w,h-20),600), (0,20))
            base_crc, sheet_crc = (replica.physical_crc(img,rotation) for img in (base,sheet))
            cache.add(4, rotation, base, base_crc)
            cache.add(4, rotation, sheet, sheet_crc)
            expected = base.copy()
            expected.paste(Image.new("I;16", (w,20),310), (0,h-50))
            expected.paste(Image.new("I;16", (w,30),600), (0,h-30))
            wanted = replica.physical_crc(expected,rotation)
            scene = parse_scene(f"SCENE/1 4 5 7 0 2 {rotation} dark transition {wanted} functions 50 0 0 -1 {base_crc} {sheet_crc} 0\n".encode())
            frame = cache.resolve(scene,None,None)
            self.assertEqual(frame.recipe["kind"], "functions")
            self.assertEqual(frame.asset.image.tobytes(), expected.tobytes())

    def test_read_after_command_never_reuses_a_capture_started_before_the_command(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        board=SceneBoard()
        entered,released=threading.Event(),threading.Event()
        sampled=board.scene_usb
        observations=[]
        def delayed(conn):
            result=sampled(conn)
            observations.append(result.stamp.sequence)
            if len(observations)==2:
                entered.set()
                released.wait(3)
            return result
        board.scene_usb=delayed
        # The ordinary initial full-pixel read must not itself take a second scene sample.
        board.mirror_usb=lambda conn,since:(sampled(conn).stamp,board.colors[board.color])
        reader=ScreenReader()
        self.addCleanup(reader.close)
        slots=SimpleNamespace(frames={(1,0):SimpleNamespace(payload=board.colors[1])})
        target=reader.bind({"mode":"usb","port":"TEST"},"",5,slots,board,True)
        first=reader.latest(target)
        with ThreadPoolExecutor(2) as pool:
            prior=pool.submit(reader.latest,target,first.etag,True)
            self.assertTrue(entered.wait(1))
            board.seq,board.page,board.color=101,1,1
            after=pool.submit(reader.latest,target,None,False,False,False,True)
            try:
                time.sleep(.03)
                self.assertFalse(after.done())
            finally:
                released.set()
            self.assertEqual(after.result(2).stamp.page,1)
            self.assertEqual(prior.result(2).stamp.page,1)
            self.assertEqual(observations[:3],[100,100,101])

    def test_usb_response_can_arrive_across_short_serial_timeouts(self):
        chunks = iter([b"STATUS FRAMES=7 ",b"",b"SHOWPAGE=2\n"])
        link = PanelLink()
        link.serial = SimpleNamespace(read_until=lambda *unused: next(chunks))
        self.assertEqual(link._reply(time.monotonic()+1,b"STATUS ",512),"FRAMES=7 SHOWPAGE=2")

    def test_skip_sequences_checksum_repair_reboot_and_manual_calibration(self):
        board = SceneBoard()
        frames = {(i,0):SimpleNamespace(payload=board.colors[i]) for i in (0,1)}
        reader = ScreenReader()
        self.addCleanup(reader.close)
        target = reader.bind({"mode":"usb","port":"TEST"},"",5,SimpleNamespace(frames=frames),board,True)
        first = reader.latest(target)
        self.assertEqual((first.sync,board.pixels),("calibrated",1))
        # A disconnected observer missed several intermediate commands.
        board.seq,board.page,board.color = 109,1,1
        next_frame = reader.latest(target,first.etag,True)
        self.assertEqual((next_frame.sync,next_frame.stamp.page,board.pixels),("replica",1,1))
        self.assertEqual(next_frame.asset.crc,board.crcs[1])
        # The physical page is newer than the desktop's uploaded/acknowledged copy.
        board.seq,board.color = 110,2
        repaired = reader.latest(target,next_frame.etag,True)
        self.assertEqual((repaired.asset.crc,board.pixels),(board.crcs[2],2))
        fresh = reader.latest(target,calibrate=True)
        self.assertEqual((fresh.sync,fresh.asset.crc,board.pixels),("calibrated",board.crcs[2],3))
        board.boot += 1
        rebooted = reader.latest(target,fresh.etag,True)
        self.assertNotEqual(rebooted.etag,fresh.etag)
        self.assertEqual(board.pixels,4)

    def test_malformed_scene_is_rejected(self):
        good=b"SCENE/1 6 10 5 0 2 0 dark transition 23 page 125 -1 0 1 44 55 0\n"
        self.assertEqual(parse_scene(good).extent,125)
        for bad in (good.replace(b"125",b"500"), good.replace(b"page 125",b"other 125"),good[:-4]):
            with self.assertRaises(OSError):
                parse_scene(bad)
