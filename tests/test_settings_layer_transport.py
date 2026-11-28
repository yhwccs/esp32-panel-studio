import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest

from desktop.transport import PanelLink


class LayerTransportTests(unittest.TestCase):
    @staticmethod
    def packet(cached=False):
        payload = b"" if cached else b"\xff\n\x00 "
        return f"SETLAYER/1 23 180 light 96 0 143 718 {len(payload)}\n".encode()+payload

    def test_usb_conditional_reply_preserves_binary_pixels(self):
        packet = self.packet
        class Port:
            port = "fixture"
            def __init__(self): self.commands=[]
            def write(self,cmd):
                self.commands.append(cmd)
                self.stream=io.BytesIO(packet(b"143" in cmd))
            def read_until(self,term,limit):return self.stream.readline(limit)
            def read(self,n):return self.stream.read(n)
            def close(self):pass
        link=PanelLink()
        link.serial=Port()
        conn={"mode":"usb","port":"fixture"}
        info,blob=link.settings_layer(conn,"")
        self.assertEqual(blob,b"\xff\n\x00 ")
        self.assertEqual((info.boot,info.rotation,info.theme,info.stamp,info.crc),(23,180,"light",143,718))
        self.assertEqual(link.settings_layer(conn,"",143),(info,b""))
        self.assertEqual(link.serial.commands,[b"SETLAYER?\n",b"SETLAYER? 143\n"])

    def test_wifi_preload_is_read_only_and_rejects_truncated_payload(self):
        requests=[]
        packet=self.packet
        class Device(BaseHTTPRequestHandler):
            def do_GET(self):
                version=self.headers.get("X-Panel-Stamp")
                requests.append((self.path,self.headers["X-Panel-Key"],version))
                body=packet(version=="143")
                if version=="1":body=body[:-2]
                self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*_):pass
        with ThreadingHTTPServer(("127.0.0.1",0),Device) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            link=PanelLink()
            conn={"mode":"wifi","host":f"127.0.0.1:{server.server_port}"}
            try:
                info,blob=link.settings_layer(conn,"pair")
                self.assertEqual(blob,b"\xff\n\x00 ")
                self.assertEqual(link.settings_layer(conn,"pair",143),(info,b""))
                with self.assertRaises(OSError):link.settings_layer(conn,"pair",1)
                self.assertEqual(requests,[("/settings-layer","pair",v) for v in (None,"143","1")])
            finally:
                link.close()
                server.shutdown()
                thread.join()
