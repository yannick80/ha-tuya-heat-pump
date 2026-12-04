from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import socket
import struct
import unittest

from custom_components.tuya_heat_pump import protocol as P
from custom_components.tuya_heat_pump.cloud import (
    CloudAuthError,
    CloudError,
    TuyaCloud,
    canonical_url,
    sign,
)
from custom_components.tuya_heat_pump.discovery import UDP_KEY, decode_broadcast, discover


class SignTest(unittest.TestCase):
    def test_matches_the_official_sdk_formula(self):
        # tuya-connector-python: HMAC(secret, id + token + t + method\nsha256(body)\n\nurl).upper()
        url = canonical_url("/v1.0/devices/abc", {"b": 2, "a": 1})
        self.assertEqual(url, "/v1.0/devices/abc?a=1&b=2")
        string = "GET\n" + hashlib.sha256(b"").hexdigest() + "\n\n" + url
        expected = hmac.new(b"SECRET", ("ID" + "TOK" + "1700000000000" + string).encode(), hashlib.sha256)
        self.assertEqual(sign("ID", "SECRET", "1700000000000", "GET", url, "TOK"), expected.hexdigest().upper())


class _Response:
    def __init__(self, data):
        self._text = json.dumps(data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return self._text


class _Session:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def get(self, url, headers, timeout):
        self.calls.append((url, headers))
        for prefix, data in self.answers:
            if prefix in url:
                return _Response(data)
        raise AssertionError(url)


TOKEN = ("/v1.0/token", {"success": True, "result": {"access_token": "tok", "expire_time": 7200}})


class CloudTest(unittest.IsolatedAsyncioTestCase):
    async def test_devices_heat_pumps_first_and_local_key(self):
        session = _Session([
            TOKEN,
            ("/associated-users/devices", {"success": True, "result": {"has_more": False, "devices": [
                {"id": "a", "name": "Plug", "category": "cz"},
                {"id": "b", "name": "Heat pump", "category": "znrb"},
            ]}}),
            ("/v1.0/devices/b", {"success": True, "result": {"local_key": "0123456789abcdef"}}),
        ])
        cloud = TuyaCloud(session, " id ", " secret ", "eu")
        devices = await cloud.devices()
        self.assertEqual([d["id"] for d in devices], ["b", "a"])
        self.assertEqual(await cloud.local_key("b"), "0123456789abcdef")
        self.assertTrue(session.calls[0][0].startswith("https://openapi.tuyaeu.com/v1.0/token?grant_type=1"))
        self.assertNotIn("access_token", session.calls[0][1])
        self.assertEqual(session.calls[1][1]["access_token"], "tok")
        self.assertEqual(session.calls[1][1]["client_id"], "id")

    async def test_error_mapping(self):
        cloud = TuyaCloud(_Session([("/v1.0/token", {"success": False, "code": 1004, "msg": "sign invalid"})]),
                          "id", "secret", "eu")
        with self.assertRaises(CloudAuthError):
            await cloud.devices()
        cloud = TuyaCloud(_Session([TOKEN, ("/v1.0/devices/x", {"success": False, "code": 28841101, "msg": "no"})]),
                          "id", "secret", "eu")
        with self.assertRaises(CloudError):
            await cloud.local_key("x")
        with self.assertRaises(CloudError):
            TuyaCloud(_Session([]), "id", "secret", "mars")


def broadcast(info: dict, encrypted: bool = True) -> bytes:
    payload = json.dumps(info).encode()
    if encrypted:
        payload = P._ecb(UDP_KEY, P.pad(payload), False)
    body = b"\x00\x00\x00\x00" + payload + b"\x00\x00\x00\x00" + P.SUFFIX
    return P.PREFIX + struct.pack(">III", 0, 19, len(body)) + body


class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    def test_decode(self):
        info = {"ip": "192.0.2.10", "gwId": "dev1", "version": "3.4", "productKey": "pk"}
        self.assertEqual(decode_broadcast(broadcast(info)), info)
        self.assertEqual(decode_broadcast(broadcast(info, encrypted=False)), info)
        self.assertIsNone(decode_broadcast(b"garbage"))
        self.assertIsNone(decode_broadcast(broadcast({"no": "gwId"})))

    async def test_discover_returns_early(self):
        async def send():
            await asyncio.sleep(0.2)
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            for gw in ("other", "dev1"):
                sock.sendto(broadcast({"ip": "10.0.0.5", "gwId": gw, "version": "3.4"}), ("127.0.0.1", 6667))
            sock.close()

        sender = asyncio.ensure_future(send())
        loop = asyncio.get_running_loop()
        start = loop.time()
        found = await discover("dev1", timeout=5)
        await sender
        self.assertLess(loop.time() - start, 3)
        self.assertEqual(found["dev1"]["ip"], "10.0.0.5")
        self.assertIn("other", found)


if __name__ == "__main__":
    unittest.main()
