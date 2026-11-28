import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop.transport import PanelLink, parse_display_status


class BoardClockTests(unittest.TestCase):
    def test_unknown_readings_and_invalid_values(self):
        base = "FRAMES=1 VIEW=settings DISPLAY=settings PAINTS=1 SHOWGEN=1 SHOWPAGE=0 SHOWFRAME=1"
        self.assertNotIn("clockSupported", parse_display_status(base))
        status = parse_display_status(base+" CLOCK=1 CLOCKMIN=-1 BATTERY=-1 CHARGING=0")
        self.assertEqual((status["clockMinute"],status["batteryPercent"],status["charging"]),(-1,-1,False))
        for fields in ("CLOCKMIN=1440 BATTERY=8 CHARGING=0", "CLOCKMIN=720 BATTERY=102 CHARGING=0",
                       "CLOCKMIN=720 BATTERY=12 CHARGING=2"):
            with self.assertRaises(OSError):
                parse_display_status(base+" CLOCK=1 "+fields)

    def test_pc_local_wall_clock_sync_on_both_transports(self):
        fixed = time.struct_time((2026,11,28,17,3,8,5,332,0))
        for conn in ({"mode":"usb"}, {"mode":"wifi","host":"192.168.1.5","deviceId":"aabbccddeeff"}):
            link = PanelLink()
            link.serial = Mock()
            session = SimpleNamespace(next_clock_sync=0)
            with patch("desktop.transport.time.localtime",return_value=fixed), \
                 patch("desktop.transport.time.monotonic",return_value=120), \
                 patch.object(link,"_http",return_value="OK") as http, patch.object(link,"_reply") as reply:
                link._sync_clock(conn,"key",session,{})
                self.assertEqual(session.next_clock_sync,0)
                link._sync_clock(conn,"key",session,{"clockSupported":True})
                link._sync_clock(conn,"key",session,{"clockSupported":True})
                data = b"CLOCK 20261128170308\n"
                if conn["mode"]=="usb":
                    link.serial.write.assert_called_once_with(data)
                    reply.assert_called_once()
                else:
                    http.assert_called_once_with(conn,"key","POST","/clock",data,{"Content-Type":"text/plain"})
                self.assertEqual(session.next_clock_sync,3720)
