import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from desktop.followers import FollowerPool


class FollowerPoolTests(unittest.TestCase):
    def test_unselected_boards_keep_receiving_metrics_but_only_selected_board_receives_controls(self):
        from desktop.server import Studio
        from desktop.transport import PanelLink

        a, b = "00110000000a", "00110000000b"
        pages = {a: 0, b: 0}
        brightness = {a: 75, b: 75}
        readings = {a: [], b: []}
        def push(link, conn, key, generation, layout, metrics, accounts, weather, page):
            board = conn["deviceId"]
            readings[board].append((generation, metrics["cpu"]["value"]))
            link.delivery = Mock(more=False)
            link.delivery.telemetry.return_value = {
                "lastProbeAt":time.time(), "display":{"mirror":1, "current":True, "page":pages[board], "deviceId":board}}
            return "", {"page":pages[board], "brightness":brightness[board], "theme":"dark", "rotation":0, "interval":0}
        def view(link, conn, key, gen, args):
            self.assertTrue(args.startswith("page "))
            pages[conn["deviceId"]] = int(args.split()[1])
        def setting(link, conn, key, changes):
            brightness[conn["deviceId"]] = changes["brightness"]
            return dict(changes)
        def wait_for(condition):
            deadline = time.monotonic()+4
            while not condition() and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertTrue(condition())
        def target(app):
            state = app.state()
            return dict(target=state["connection"],generation=state["generation"],controlEpoch=state["controlEpoch"],
                        deviceId=state["selectedDeviceId"])
        with TemporaryDirectory() as tmp, patch("desktop.server.send_page_data",side_effect=push), \
                patch.object(PanelLink,"remote_view",view), patch.object(PanelLink,"set_display",setting):
            app = Studio(Path(tmp))
            for port, board in [("COM8",a),("COM9",b)]:
                app._remember(board,port=port,identity=board)
            app.select_device({"id":a})
            app.metrics["cpu"] = {"value":15}
            workers = [threading.Thread(target=fn,daemon=True) for fn in (app._sync_followers, app._push)]
            for thread in workers:
                thread.start()
            try:
                wait_for(lambda: all(readings.values()) and app.status["connected"])
                first = target(app)
                app.screen_control({**first, "action":"page", "page":1})
                app.set_display({**first, "changes":{"brightness":45}})
                self.assertEqual((pages[a], pages[b], brightness[a], brightness[b]), (1,0,45,75))
                app.select_device({**first, "id":b})
                with app.lock:
                    app.metrics["cpu"] = {"value":47}
                app.refresh.set()
                wait_for(lambda: all(values[-1][1]==47 for values in readings.values()) and app.status["connected"])
                second = target(app)
                self.assertNotEqual(first["controlEpoch"],second["controlEpoch"])
                self.assertEqual(first["generation"],second["generation"])
                with self.assertRaises(OSError):
                    app.set_display({**first,"changes":{"brightness":10}})
                app.screen_control({**second, "action":"page", "page":1})
                app.set_display({**second, "changes":{"brightness":25}})
                self.assertEqual((pages[a], pages[b], brightness[a], brightness[b]), (1,1,45,25))
                self.assertEqual({row["id"] for row in app.state()["devices"] if row["connected"]}, {a,b})
            finally:
                app.close()
                for thread in workers:
                    thread.join(3)

    def test_a_slow_screen_does_not_stop_another_and_promotion_releases_the_serial_port(self):
        in_flight = threading.Event()
        finish_write = threading.Event()
        second_updated = threading.Event()
        released = threading.Event()
        links = {}

        def send_once(board_id, link):
            links[board_id] = link
            if board_id == "one":
                in_flight.set()
                finish_write.wait(2)
            else:
                second_updated.set()
            return "usb", 2

        pool = FollowerPool(send_once)
        with patch("desktop.followers.PanelLink", side_effect=Mock):
            try:
                pool.reconcile({"one", "two"})
                self.assertTrue(in_flight.wait(1))
                self.assertTrue(second_updated.wait(1))
                def promote():
                    pool.release("one")
                    released.set()
                handoff = threading.Thread(target=promote)
                handoff.start()
                self.assertFalse(released.wait(.05), "the selected screen must finish the current USB packet")
                finish_write.set()
                self.assertTrue(released.wait(1))
                handoff.join()
                links["one"].close.assert_called_once()
                self.assertFalse(pool.status("one")["connected"])
                self.assertTrue(pool.status("two")["connected"])
                pool.reconcile({"two"})
                self.assertEqual(list(pool.workers), ["two"])
            finally:
                finish_write.set()
                pool.close()
        links["two"].close.assert_called_once()

    def test_no_response_or_old_response_does_not_count_as_connected(self):
        seen = time.time()
        pool = FollowerPool(None)
        worker = Mock(observation=("wifi", seen))
        pool.workers["A"] = worker
        with patch("desktop.followers.time.time", return_value=seen+12):
            self.assertEqual(pool.status("A"), {"connected": False, "mode": None, "lastProbeAt": seen})
        worker.observation = None, seen
        self.assertFalse(pool.status("A")["connected"])
        self.assertFalse(pool.status("absent")["connected"])
