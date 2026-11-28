"""Check the physical peer on the same TCP stream that will carry panel traffic."""
import re


STATUS_BYTES = 640


def verify_wifi_peer(client, headers):
    board = headers.get("X-Panel-Device")
    if not board or client.sock is not None:
        return
    # Older firmware ignores X-Panel-Device. A cached DHCP address may now
    # belong to such a panel, including one paired to the same workstation.
    client.request("GET", "/status", headers=headers)
    response = client.getresponse()
    raw = response.read(STATUS_BYTES + 1)
    identity = re.search(rb"(?:^|\s)ID=([0-9a-fA-F]{12})(?:\s|$)",raw)
    if (response.status != 200 or response.will_close or len(raw) > STATUS_BYTES or
            not raw.startswith(b"STATUS ") or not identity or identity[1].decode().lower() != board):
        raise OSError("无线地址上的小屏与已选设备不匹配，或已断开配对")
