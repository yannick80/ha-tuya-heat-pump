"""A fake heat pump speaking Tuya protocol 3.4 on localhost (device side)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import struct

from custom_components.tuya_heat_pump import protocol as P

from .packets import DP101, DP140, QUERY_DPS

KEY = "0123456789abcdef"


def device_frame(seq: int, cmd: int, payload: bytes, key: bytes, header34: bool = False) -> bytes:
    """Frame as the device sends it: return code before the payload, optional 3.4 header."""
    if header34:
        payload = P.HEADER_34 + payload
    data = b"\x00\x00\x00\x00" + P._ecb(key, P.pad(payload), False)
    head = P.PREFIX + struct.pack(">III", seq, cmd, len(data) + 36)
    mac = hmac.new(key, head + data, hashlib.sha256).digest()
    return head + data + mac + P.SUFFIX


def raw_frame(seq: int, cmd: int, data: bytes, key: bytes) -> bytes:
    """Frame with a valid HMAC around arbitrary (not encrypted) data."""
    head = P.PREFIX + struct.pack(">III", seq, cmd, len(data) + 36)
    mac = hmac.new(key, head + data, hashlib.sha256).digest()
    return head + data + mac + P.SUFFIX


class FakeHeatPump:
    def __init__(self, key: str = KEY) -> None:
        self.key = key.encode()
        self.controls: list[dict] = []
        self.connections = 0
        #: Misbehaviour for the first n connections: "garbage" (a frame that
        #: cannot be decrypted) or "silent" (heartbeats answered, no data pushes).
        self.trouble: str | None = None
        self.trouble_connections = 1
        self.heartbeats = 0
        self.server: asyncio.AbstractServer | None = None
        self.port = 0
        self._writers: list[asyncio.StreamWriter] = []

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self.drop_connections()
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    def drop_connections(self) -> None:
        for writer in self._writers:
            writer.close()
        self._writers.clear()

    async def _read(self, reader, key):
        header = await reader.readexactly(16)
        _, _, length = P.parse_header(header)
        body = await reader.readexactly(length)
        return P.decode_frame(header, body, key)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        try:
            try:
                seq, cmd, nonce = await self._read(reader, self.key)
            except P.TuyaError:
                writer.transport.abort()  # like the real device on a wrong key
                return
            assert cmd == P.CMD_SESS_KEY_START
            remote = os.urandom(16)
            writer.write(device_frame(seq, P.CMD_SESS_KEY_RESP,
                                      remote + hmac.new(self.key, nonce, hashlib.sha256).digest(), self.key))
            _, cmd, finish = await self._read(reader, self.key)
            assert cmd == P.CMD_SESS_KEY_FINISH
            assert finish == hmac.new(self.key, remote, hashlib.sha256).digest()
            session = P._ecb(self.key, bytes(a ^ b for a, b in zip(nonce, remote, strict=True)), False)
            while True:
                seq, cmd, plain = await self._read(reader, session)
                if cmd == P.CMD_DP_QUERY_NEW:
                    writer.write(device_frame(seq, cmd, json.dumps({"dps": QUERY_DPS}).encode(), session))
                elif cmd == P.CMD_UPDATEDPS:
                    assert json.loads(plain)["dpId"] == [101, 102, 140]
                    writer.write(device_frame(seq, cmd, b"", session))
                    if self.trouble and self.connections <= self.trouble_connections:
                        if self.trouble == "garbage":
                            writer.write(raw_frame(0, P.CMD_STATUS, b"\x00" * 4 + b"not encrypted!!!" + b"xyz!", session))
                        await writer.drain()
                        continue
                    # two pushes in one write: the client must not lose the second
                    push101 = json.dumps({"dps": {"101": DP101}, "t": 1}).encode()
                    push140 = json.dumps({"protocol": 4, "t": 1, "data": {"dps": {"140": DP140}}}).encode()
                    writer.write(device_frame(0, P.CMD_STATUS, push101, session, header34=True)
                                 + device_frame(0, P.CMD_STATUS, push140, session, header34=True))
                elif cmd == P.CMD_CONTROL_NEW:
                    assert plain[:3] != b"3.4", "header must be stripped by decode_frame"
                    message = json.loads(plain)
                    self.controls.append(message)
                    writer.write(device_frame(seq, cmd, b"", session))
                    push = json.dumps({"dps": message["data"]["dps"]}).encode()
                    writer.write(device_frame(0, P.CMD_STATUS, push, session, header34=True))
                elif cmd == P.CMD_HEART_BEAT:
                    self.heartbeats += 1
                    writer.write(device_frame(seq, cmd, b"", session))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
