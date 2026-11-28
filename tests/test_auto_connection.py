from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop.device_identity import STATUS_BYTES, verify_wifi_peer
from desktop.server import Studio
from desktop.transport import enumerate_ports, PanelLink


def port(name, identity=None, native=True):
    return {"id": name, "identity": identity, "espUsb": native, "label": name}


class AutoConnectionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.app = Studio(self.directory)
        self.addCleanup(self.app.close)

    def test_composite_mouse_replaces_legacy_port_by_confirmed_board_identity(self):
        board = "02000000d00d"
        old = SimpleNamespace(device="COM8", description="Hardware CDC", vid=0x303a, pid=0x1001, serial_number="old")
        app = SimpleNamespace(device="COM19", description="USB 串行设备", vid=0x303a, pid=2, serial_number="PANEL"+board.upper())
        other = SimpleNamespace(device="COM17", description="ESP32", vid=0x303a, pid=2, serial_number=board)
        with patch("desktop.transport.list_ports.comports", side_effect=[[old], [other, app]]), \
                patch.object(PanelLink, "probe_panel", return_value={"deviceId":board, "host":""}) as probe:
            self.app._update_usb_ports(enumerate_ports())
            self.assertEqual(self.app.connection["port"], "COM8")
            self.app._update_usb_ports(enumerate_ports())
            self.assertEqual(self.app.connection["port"], "COM19")
            self.assertEqual(self.app.selected_device_id, board)
            self.assertEqual(self.app.devices[board]["usbIdentity"], f"303a:0002:panel{board}")
            self.assertEqual([call.args[0] for call in probe.call_args_list], ["COM8", "COM19"])

    def test_first_run_waits_for_a_single_verified_panel_and_survives_restart(self):
        panel = port("COM8", "303a:1001:panel1")
        self.assertTrue(self.app.state()["autoDiscoverUsb"])
        with patch("desktop.server.PanelLink.probe_panel") as probe:
            self.app._update_usb_ports([port("COM3", native=False)])
            probe.assert_not_called()
            probe.side_effect = OSError("other firmware")
            self.app._update_usb_ports([panel])
            self.assertEqual(self.app.connection["mode"], "preview")
            self.app._update_usb_ports([panel])
            self.assertEqual(probe.call_count, 1, "do not continually reopen another device")
            self.app._update_usb_ports([])
            probe.side_effect = None
            self.app._update_usb_ports([panel])
        saved = Studio(self.directory)
        self.addCleanup(saved.close)
        self.assertEqual(saved.connection, {"mode": "usb", "port": "COM8", "host": ""})
        self.assertEqual(saved.usb_identity, panel["identity"])
        self.assertFalse(saved.auto_discover_usb)

    def test_manual_preview_during_probe_wins_and_remains_off_after_restart(self):
        def choose_preview(_):
            self.app.update("connection", self.app.connection)
        with patch("desktop.server.PanelLink.probe_panel", side_effect=choose_preview):
            self.app._update_usb_ports([port("COM8")])
        saved = Studio(self.directory)
        self.addCleanup(saved.close)
        with patch("desktop.server.PanelLink.probe_panel") as probe:
            saved._update_usb_ports([port("COM8")])
            probe.assert_not_called()
        self.assertFalse(saved.auto_discover_usb)
        self.assertEqual(saved.connection["mode"], "preview")

    def test_verified_old_configuration_learns_identity_and_follows_com_renumber(self):
        conn = {"mode": "usb", "port": "COM8", "host": ""}
        panel = port("COM8", "303a:1001:panel1")
        self.app.update("connection", conn)
        self.app._update_usb_ports([panel])
        self.app.link.delivery = Mock(more=False)
        self.app.link.delivery.telemetry.return_value = {}
        with patch.object(self.app.link, "send_pages", return_value=("", {})), patch.object(
            self.app.refresh, "wait", side_effect=lambda _: self.app.stop.set()
        ):
            self.app._push()
        saved = Studio(self.directory)
        self.addCleanup(saved.close)
        self.assertEqual(saved.usb_identity, panel["identity"])
        same = port("COM12", panel["identity"])
        different = port("COM8", "303a:1001:other")
        saved._update_usb_ports([different])
        with patch.object(saved.link, "send_pages") as send, patch.object(
            saved.refresh, "wait", side_effect=lambda _: saved.stop.set()
        ):
            saved._push()
            send.assert_not_called()
        saved.stop.clear()
        saved._update_usb_ports([different, same, port("COM13", same["identity"])])
        self.assertEqual(saved.connection, conn, "duplicate serial numbers do not identify a unique replacement port")
        old_generation = saved.generation
        saved._update_usb_ports([different, same])
        self.assertEqual(saved.connection["port"], "COM12")
        self.assertNotEqual(saved.generation, old_generation)
        self.assertNotIn("identity", saved.state()["ports"][0])
        restarted = Studio(self.directory)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.connection, saved.connection)
        self.assertEqual(restarted.layout, self.app.layout)
        self.assertEqual(restarted.key, self.app.key)

    def test_wifi_resumes_saved_target_after_transient_failure_without_usb(self):
        target = {"mode": "wifi", "port": "COM8", "host": "192.168.1.24"}
        self.app.update("connection", target)
        saved = Studio(self.directory)
        self.addCleanup(saved.close)
        with patch("desktop.server.PanelLink.probe_panel") as probe:
            saved._update_usb_ports([port("COM8")])
            probe.assert_called_once_with("COM8")
        saved.link.delivery = Mock(more=False)
        saved.link.delivery.telemetry.return_value = {}
        seen = []

        def finish(_):
            seen.append(saved.status["connected"])
            if len(seen) == 2:
                saved.stop.set()
        with patch.object(saved.link, "send_pages", side_effect=[OSError("offline"), (target["host"], {})]) as send:
            with patch.object(saved.refresh, "wait", side_effect=finish):
                saved._push()
        self.assertEqual(seen, [False, True])
        self.assertEqual([call.args[0] for call in send.call_args_list], [target, target])

    def test_two_identified_panels_reselect_and_fail_over_only_to_the_same_board(self):
        a,b = "001122aabb01","001122aabb02"
        pa,pb = port("COM8","usb-a"), port("COM10","usb-b")
        replies = {"COM8":dict(deviceId=a,host="192.168.1.8"),"COM10":dict(deviceId=b,host="192.168.1.10")}
        probe = lambda name: replies[name]
        with patch.object(PanelLink,"probe_panel",side_effect=probe):
            self.app._update_usb_ports([pb,pa])
            self.assertEqual(self.app.selected_device_id,a)
            state = self.app.state()
            self.assertEqual({d["id"] for d in state["devices"]},{a,b})
            generation = state["generation"]
            command = dict(deviceId=a,controlEpoch=state["controlEpoch"],target=self.app.connection,changes={"brightness":75})
            self.app.select_device({"id":b})
            self.app.select_device({"id":a})
            with patch.object(self.app.link,"set_display") as write:
                with self.assertRaises(OSError):
                    self.app.set_display(command)
                with self.assertRaises(OSError):
                    self.app.set_display({"brightness":75})
                write.assert_not_called()
            self.app._update_usb_ports([pb])
            self.assertEqual(self.app.connection["mode"],"wifi")
            self.assertEqual(self.app._bound()["host"],"192.168.1.8")
            self.assertEqual(self.app._bound()["deviceId"],a)
            self.assertEqual(self.app.device_target(b)["port"],"COM10")
            self.app.select_device({"id":None})
            self.assertEqual(self.app.selected_device_id,b,"explicit USB auto-select chooses an attached board")
            self.app.select_device({"id":a})
            self.app._update_usb_ports([pb,pa])
            self.assertEqual(self.app.connection["mode"],"usb")
            self.assertEqual(self.app.generation,generation)
            self.app.usb_failed(self.app._bound())
            self.app._update_usb_ports([pb,pa])
            self.assertEqual(self.app.connection["mode"],"wifi","enumerated but busy USB must not oscillate")
            self.app.usb_retry.clear()
            self.app._update_usb_ports([pb,pa])
            self.assertEqual(self.app.connection["mode"],"usb")
        restarted=Studio(self.directory)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.selected_device_id,a)
        self.assertEqual(restarted.device_target(a)["host"],"192.168.1.8")
        self.assertEqual(restarted.device_target(b)["host"],"192.168.1.10")

    def test_existing_wifi_recognizes_matching_board_before_promoting_any_usb(self):
        a,b = "001122aabb01","001122aabb02"
        self.app.update("connection",dict(mode="wifi",port="COM10",host="192.168.1.8"))
        ports = [port("COM8","usb-a"),port("COM10","usb-b")]
        with patch.object(PanelLink,"probe_panel",side_effect=[
                dict(deviceId=a,host="192.168.1.8"),dict(deviceId=b,host="192.168.1.10")]):
            self.app._update_usb_ports(ports)
        self.assertIsNone(self.app.selected_device_id)
        self.app.link.delivery = Mock(more=False)
        self.app.link.delivery.telemetry.return_value = {"display":{"deviceId":a}}
        with patch.object(self.app.link,"send_pages",return_value=("192.168.1.8",{})), patch.object(
                self.app.refresh,"wait",side_effect=lambda _:self.app.stop.set()):
            self.app._push()
        self.app.stop.clear()
        self.app._update_usb_ports(ports)
        self.assertEqual(self.app._bound(),dict(mode="usb",host="192.168.1.8",port="COM8",deviceId=a))
        with self.assertRaises(OSError), patch.object(self.app.link,"provision") as provision:
            self.app.wifi_setup(dict(deviceId=a,controlEpoch=self.app.control_epoch,port="COM10"),False)
        provision.assert_not_called()

    def test_legacy_or_recycled_wifi_address_receives_no_write_or_heartbeat(self):
        board = "001122aabb01"
        target = dict(mode="wifi",host="192.168.1.8",deviceId=board)
        status = "STATUS FRAMES=0 PAINTS=0 SHOWGEN=0 SHOWFRAME=0 SHOWPAGE=0 VIEW=data DISPLAY=data"
        for suffix in ("", " ID=001122aabb02"):
            with self.subTest(suffix=suffix),patch("desktop.transport.http.client.HTTPConnection") as factory:
                client = factory.return_value
                client.sock=None
                response = client.getresponse.return_value
                response.read.return_value = (status+suffix).encode("ascii")
                response.status,response.will_close = 200,False
                conn=PanelLink()
                with self.assertRaisesRegex(OSError,"不匹配"):
                    conn._http(target,"secret","POST","/settings",b"SETTINGS")
                client.request.assert_called_once_with("GET","/status",headers={"X-Panel-Key":"secret","X-Panel-Device":board})

    def test_wifi_identity_accepts_extended_status_bounded_by_the_firmware_buffer(self):
        board = "001122aabb01"
        headers = {"X-Panel-Key": "key", "X-Panel-Device": board}
        client = Mock(sock=None)
        response = client.getresponse.return_value
        response.status, response.will_close = 200, False
        response.read.return_value = b"STATUS ID=001122aabb01 ".ljust(520, b" ") + b"SCROLLREV=1\n"
        verify_wifi_peer(client, headers)
        response.read.assert_called_once_with(STATUS_BYTES + 1)
        response.read.return_value = response.read.return_value.ljust(STATUS_BYTES + 1, b" ")
        with self.assertRaisesRegex(OSError, "不匹配"):
            verify_wifi_peer(client, headers)
