from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from custom_components.tuya_heat_pump import protocol as P
from custom_components.tuya_heat_pump.decode import PUSH_ONLY_DPS

from .fake_device import KEY, FakeHeatPump, device_frame
from .packets import DP101, DP140, QUERY_DPS


class FramingTest(unittest.TestCase):
    def test_round_trip_without_and_with_header(self):
        key = KEY.encode()
        for cmd in (P.CMD_DP_QUERY_NEW, P.CMD_CONTROL_NEW):
            frame = P.encode_frame(7, cmd, b'{"a":1}', key)
            seq, got_cmd, plain = P.decode_frame(frame[:16], frame[16:], key)
            self.assertEqual((seq, got_cmd, plain), (7, cmd, b'{"a":1}'))
        # CONTROL_NEW carries the version header inside the encrypted payload
        frame = P.encode_frame(1, P.CMD_CONTROL_NEW, b"{}", key)
        raw = P._ecb(key, frame[16:-36], True)
        self.assertTrue(raw.startswith(b"3.4\x00"))

    def test_device_frame_with_return_code(self):
        key = KEY.encode()
        frame = device_frame(3, P.CMD_STATUS, b'{"dps":{"1":true}}', key, header34=True)
        _, cmd, plain = P.decode_frame(frame[:16], frame[16:], key)
        self.assertEqual(P.extract_dps(plain), {"1": True})

    def test_tampered_frame_is_rejected(self):
        key = KEY.encode()
        frame = bytearray(P.encode_frame(1, P.CMD_DP_QUERY_NEW, b"{}", key))
        frame[20] ^= 1
        with self.assertRaises(P.TuyaError):
            P.decode_frame(bytes(frame[:16]), bytes(frame[16:]), key)
        with self.assertRaises(P.TuyaError):
            P.decode_frame(b"\x00" * 16, bytes(frame[16:]), key)

    def test_extract_dps(self):
        self.assertEqual(P.extract_dps(b'{"dps":{"1":true}}'), {"1": True})
        self.assertEqual(P.extract_dps(b'{"data":{"dps":{"112":12}}}'), {"112": 12})
        self.assertIsNone(P.extract_dps(b""))
        self.assertIsNone(P.extract_dps(b"not json"))
        self.assertIsNone(P.extract_dps(b'{"dps":{}}'))

    def test_key_must_have_16_characters(self):
        with self.assertRaises(P.TuyaAuthError):
            P.TuyaHeatPumpClient("127.0.0.1", "short", lambda d: None)


class FakeDeviceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.device = FakeHeatPump()
        await self.device.start()

    async def asyncTearDown(self):
        await self.device.stop()

    async def test_probe(self):
        self.assertEqual(await P.probe("127.0.0.1", KEY, port=self.device.port), QUERY_DPS)

    async def test_probe_with_wrong_key(self):
        with self.assertRaises(P.TuyaAuthError):
            await P.probe("127.0.0.1", "fedcba9876543210", port=self.device.port)

    async def test_client_receives_query_and_pushes(self):
        received: dict = {}
        states: list[bool] = []
        got_140 = asyncio.Event()

        def on_dps(dps):
            received.update(dps)
            if "140" in dps:
                got_140.set()

        client = P.TuyaHeatPumpClient(
            "127.0.0.1", KEY, on_dps, states.append, port=self.device.port, push_dps=PUSH_ONLY_DPS
        )
        await client.start()
        self.assertTrue(await client.wait_connected(5))
        await asyncio.wait_for(got_140.wait(), 5)
        self.assertEqual(received["101"], DP101)
        self.assertEqual(received["140"], DP140)
        self.assertEqual(received["110"], 50)

        await client.set_dps({112: 15})
        for _ in range(50):
            if received.get("112") == 15:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(received["112"], 15)
        self.assertEqual(self.device.controls[0]["data"]["dps"], {"112": 15})
        self.assertEqual(self.device.controls[0]["protocol"], 5)

        await client.stop()
        self.assertEqual(states, [True, False])
        with self.assertRaises(P.TuyaError):
            await client.set_dps({1: False})

    async def test_reconnects_after_connection_loss(self):
        states: list[bool] = []
        client = P.TuyaHeatPumpClient("127.0.0.1", KEY, lambda d: None, states.append, port=self.device.port)
        with mock.patch.object(P, "BACKOFF_MIN", 0.05):
            await client.start()
            self.assertTrue(await client.wait_connected(5))
            self.device.drop_connections()
            for _ in range(100):
                if states == [True, False, True]:
                    break
                await asyncio.sleep(0.02)
            await client.stop()
        self.assertEqual(states, [True, False, True, False])
        self.assertEqual(self.device.connections, 2)

    async def _states_after_trouble(self, trouble: str, **patches) -> list[bool]:
        self.device.trouble = trouble
        states: list[bool] = []
        received: list[dict] = []
        client = P.TuyaHeatPumpClient(
            "127.0.0.1", KEY, received.append, states.append, port=self.device.port, push_dps=PUSH_ONLY_DPS
        )
        with mock.patch.multiple(P, BACKOFF_MIN=0.05, **patches):
            await client.start()
            for _ in range(200):
                if states[-1:] == [True] and len(states) >= 3 and any("140" in d for d in received):
                    break
                await asyncio.sleep(0.02)
            await client.stop()
        self.assertGreaterEqual(client.reconnects, 1)
        self.assertTrue(any("140" in d for d in received), "data after the reconnect")
        return states

    async def test_undecodable_frame_leads_to_a_reconnect_not_a_dead_client(self):
        states = await self._states_after_trouble("garbage")
        self.assertEqual(states[:3], [True, False, True])

    async def test_reconnects_when_the_device_stops_pushing_data(self):
        states = await self._states_after_trouble("silent", HEARTBEAT_INTERVAL=0.05, STALE_TIMEOUT=0.3)
        self.assertEqual(states[:3], [True, False, True])

    async def test_error_in_the_callback_does_not_stop_the_client(self):
        calls: list[dict] = []

        def broken(dps):
            calls.append(dps)
            raise RuntimeError("boom in Home Assistant")

        client = P.TuyaHeatPumpClient("127.0.0.1", KEY, broken, port=self.device.port, push_dps=PUSH_ONLY_DPS)
        await client.start()
        await client.wait_connected(5)
        for _ in range(100):
            if len(calls) >= 3:
                break
            await asyncio.sleep(0.02)
        self.assertTrue(client.connected)
        await client.stop()
        self.assertGreaterEqual(len(calls), 3, "query answer and both pushes still delivered")
        self.assertEqual(client.reconnects, 0)

    async def test_manual_reconnect_is_immediate(self):
        states: list[bool] = []
        client = P.TuyaHeatPumpClient("127.0.0.1", KEY, lambda d: None, states.append, port=self.device.port)
        await client.start()
        self.assertTrue(await client.wait_connected(5))
        self.assertIsNotNone(client.connected_since)
        await client.reconnect()
        for _ in range(100):
            if states == [True, False, True]:
                break
            await asyncio.sleep(0.02)
        await client.stop()
        self.assertEqual(states[:3], [True, False, True], "no 5 s backoff after a manual reconnect")
        self.assertEqual(client.reconnects, 1)

    async def test_auth_error_callback_once(self):
        calls: list[int] = []
        client = P.TuyaHeatPumpClient("127.0.0.1", "fedcba9876543210", lambda d: None, port=self.device.port,
                                      on_auth_error=lambda: calls.append(1))
        with mock.patch.object(P, "BACKOFF_MAX", 0.05):
            await client.start()
            await asyncio.sleep(0.4)
            await client.stop()
        self.assertEqual(calls, [1], "reported once, not on every retry")
        self.assertTrue(client.auth_failed)

    async def test_heartbeat(self):
        client = P.TuyaHeatPumpClient("127.0.0.1", KEY, lambda d: None, port=self.device.port)
        with mock.patch.object(P, "HEARTBEAT_INTERVAL", 0.05):
            await client.start()
            await client.wait_connected(5)
            await asyncio.sleep(0.3)
            await client.stop()
        self.assertGreaterEqual(self.device.heartbeats, 2)

    async def test_wrong_key_reports_auth_error(self):
        client = P.TuyaHeatPumpClient("127.0.0.1", "fedcba9876543210", lambda d: None, port=self.device.port)
        await client.start()
        self.assertFalse(await client.wait_connected(0.5))
        await client.stop()
        self.assertIn("key exchange failed", client.last_error or "")


if __name__ == "__main__":
    unittest.main()
