"""Tuya LAN protocol 3.4 client (asyncio).

Pure module: no Home Assistant imports, Python 3.9 compatible; needs
``cryptography`` (part of Home Assistant core).

Protocol 3.4 in short:
- frames ``000055aa | seq | cmd | len | payload | HMAC-SHA256 | 0000aa55``
- payload AES-128-ECB with PKCS#7 padding
- before anything else a session key is negotiated with the local key:
  client nonce → device nonce + HMAC → client HMAC; session key =
  AES-ECB(local key, client nonce XOR device nonce)
- the device pushes changed DPs (cmd 8) while the connection is open; raw
  packets like DP 101/140 are only sent that way, never in a DP query.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import struct
import time
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_LOGGER = logging.getLogger(__name__)

PORT = 6668
PREFIX = b"\x00\x00\x55\xaa"
SUFFIX = b"\x00\x00\xaa\x55"
HEADER_34 = b"3.4" + b"\x00" * 12

CMD_SESS_KEY_START = 3
CMD_SESS_KEY_RESP = 4
CMD_SESS_KEY_FINISH = 5
CMD_STATUS = 8
CMD_HEART_BEAT = 9
CMD_DP_QUERY = 10
CMD_CONTROL_NEW = 13
CMD_DP_QUERY_NEW = 16
CMD_UPDATEDPS = 18

#: Commands whose payload is sent without the "3.4" version header.
NO_HEADER_CMDS = frozenset(
    {
        CMD_SESS_KEY_START,
        CMD_SESS_KEY_RESP,
        CMD_SESS_KEY_FINISH,
        CMD_HEART_BEAT,
        CMD_DP_QUERY,
        CMD_DP_QUERY_NEW,
        CMD_UPDATEDPS,
    }
)

HEARTBEAT_INTERVAL = 10.0
READ_TIMEOUT = 3 * HEARTBEAT_INTERVAL
#: The heat pump pushes DP 101/140 every few seconds. If only heartbeats come
#: back for this long, the session is considered stuck and reconnected.
STALE_TIMEOUT = 180.0
CONNECT_TIMEOUT = 10.0
BACKOFF_MIN = 5.0
BACKOFF_MAX = 300.0


class TuyaError(Exception):
    """Communication with the device failed."""


class TuyaAuthError(TuyaError):
    """The local key does not fit the device."""


# --------------------------------------------------------------------------- crypto + framing


def _ecb(key: bytes, data: bytes, decrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.ECB())  # noqa: S305 – protocol requirement
    op = cipher.decryptor() if decrypt else cipher.encryptor()
    return op.update(data) + op.finalize()


def pad(data: bytes) -> bytes:
    n = 16 - len(data) % 16
    return data + bytes([n]) * n


def unpad(data: bytes) -> bytes:
    if not data:
        return data
    n = data[-1]
    if not 1 <= n <= 16 or data[-n:] != bytes([n]) * n:
        raise TuyaError("bad padding")
    return data[:-n]


def encode_frame(seq: int, cmd: int, payload: bytes, key: bytes) -> bytes:
    """Build a 3.4 frame (adds the version header where the protocol wants it)."""
    if cmd not in NO_HEADER_CMDS:
        payload = HEADER_34 + payload
    encrypted = _ecb(key, pad(payload), False)
    head = PREFIX + struct.pack(">III", seq, cmd, len(encrypted) + 32 + 4)
    mac = hmac.new(key, head + encrypted, hashlib.sha256).digest()
    return head + encrypted + mac + SUFFIX


def parse_header(header: bytes) -> Tuple[int, int, int]:
    """16-byte header → (seq, cmd, length of the rest)."""
    if len(header) != 16 or header[:4] != PREFIX:
        raise TuyaError(f"unexpected frame start {header[:4].hex()}")
    seq, cmd, length = struct.unpack(">III", header[4:])
    if not 36 <= length <= 65536:
        raise TuyaError(f"implausible frame length {length}")
    return seq, cmd, length


def decode_frame(header: bytes, body: bytes, key: bytes) -> Tuple[int, int, bytes]:
    """Check HMAC and decrypt one frame from the device → (seq, cmd, plaintext)."""
    seq, cmd, _ = parse_header(header)
    if body[-4:] != SUFFIX:
        raise TuyaError("missing frame suffix")
    data, mac = body[:-36], body[-36:-4]
    if not hmac.compare_digest(mac, hmac.new(key, header + data, hashlib.sha256).digest()):
        raise TuyaError("HMAC mismatch")
    if len(data) % 16 == 4:  # frames from the device start with a 4-byte return code
        data = data[4:]
    if len(data) % 16:
        raise TuyaError(f"payload of {len(data)} bytes is not AES blocks")
    plain = unpad(_ecb(key, data, True)) if data else b""
    if plain.startswith(b"3.4"):
        plain = plain[len(HEADER_34):]
    return seq, cmd, plain


def extract_dps(plain: bytes) -> Optional[Dict[str, Any]]:
    """DPs from a decrypted payload (``{"dps":…}`` or ``{"data":{"dps":…}}``)."""
    if not plain:
        return None
    try:
        message = json.loads(plain)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(message, dict):
        return None
    dps = message.get("dps")
    if dps is None and isinstance(message.get("data"), dict):
        dps = message["data"].get("dps")
    return {str(k): v for k, v in dps.items()} if isinstance(dps, dict) and dps else None


async def _read_frame(
    reader: asyncio.StreamReader, key: bytes, timeout: float
) -> Tuple[int, int, bytes]:
    header = await asyncio.wait_for(reader.readexactly(16), timeout)
    _, _, length = parse_header(header)
    body = await asyncio.wait_for(reader.readexactly(length), timeout)
    return decode_frame(header, body, key)


async def negotiate_session_key(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, local_key: bytes
) -> bytes:
    """Run the 3.4 key exchange; uses sequence numbers 1 and 2."""
    local_nonce = os.urandom(16)
    writer.write(encode_frame(1, CMD_SESS_KEY_START, local_nonce, local_key))
    await writer.drain()
    try:
        _, cmd, plain = await _read_frame(reader, local_key, CONNECT_TIMEOUT)
    except (TuyaError, asyncio.IncompleteReadError, ConnectionError) as err:
        # The heat pump resets the connection at once when the key is wrong
        # (several correct connections at the same time are accepted).
        raise TuyaAuthError(f"key exchange failed: {type(err).__name__}: {err}") from err
    if cmd != CMD_SESS_KEY_RESP or len(plain) < 48:
        raise TuyaAuthError(f"unexpected answer to key exchange (cmd {cmd})")
    remote_nonce, check = plain[:16], plain[16:48]
    expected = hmac.new(local_key, local_nonce, hashlib.sha256).digest()
    if not hmac.compare_digest(check, expected):
        raise TuyaAuthError("device did not confirm the local key")
    finish = hmac.new(local_key, remote_nonce, hashlib.sha256).digest()
    writer.write(encode_frame(2, CMD_SESS_KEY_FINISH, finish, local_key))
    await writer.drain()
    return _ecb(local_key, bytes(a ^ b for a, b in zip(local_nonce, remote_nonce)), False)


def _key_bytes(local_key: str) -> bytes:
    key = local_key.encode()
    if len(key) != 16:
        raise TuyaAuthError("the local key must have 16 characters")
    return key


# --------------------------------------------------------------------------- one-off query


async def probe(host: str, local_key: str, timeout: float = 10.0, port: int = PORT) -> Dict[str, Any]:
    """Connect once, negotiate and return the DPs of a DP query (checks host and key)."""
    key = _key_bytes(local_key)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    try:
        session = await negotiate_session_key(reader, writer, key)
        writer.write(encode_frame(3, CMD_DP_QUERY_NEW, b"{}", session))
        await writer.drain()
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            _, _, plain = await _read_frame(reader, session, max(0.1, end - loop.time()))
            dps = extract_dps(plain)
            if dps:
                return dps
        raise TuyaError("no data points received")
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, ConnectionError):
            pass


# --------------------------------------------------------------------------- persistent client


class TuyaHeatPumpClient:
    """Keeps one connection open, receives pushes, reconnects with backoff."""

    def __init__(
        self,
        host: str,
        local_key: str,
        on_dps: Callable[[Dict[str, Any]], None],
        on_connection: Optional[Callable[[bool], None]] = None,
        *,
        port: int = PORT,
        push_dps: Iterable[int] = (),
        on_auth_error: Optional[Callable[[], None]] = None,
    ) -> None:
        self.host = host
        self.port = port
        self._key = _key_bytes(local_key)
        self._on_dps = on_dps
        self._on_connection = on_connection
        self._on_auth_error = on_auth_error
        self._push_dps = list(push_dps)
        self._session: Optional[bytes] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._seq = 0
        self._send_lock = asyncio.Lock()
        self._connected = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.last_error: Optional[str] = None
        #: Sessions that had to be opened again after a lost one.
        self.reconnects = 0
        self._sessions = 0
        #: The last attempt failed because of the local key.
        self.auth_failed = False
        self.connected_since: Optional[float] = None  # time.time() of the current session
        self._wake = asyncio.Event()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await self._close()

    async def wait_connected(self, timeout: float) -> bool:
        try:
            await asyncio.wait_for(self._connected.wait(), timeout)
        except asyncio.TimeoutError:
            return False
        return True

    async def reconnect(self) -> None:
        """Drop the current session (if any) and connect again right away."""
        self._wake.set()
        writer = self._writer
        if writer is not None:
            writer.close()

    async def _sleep(self, seconds: float) -> None:
        """Wait before the next attempt; reconnect() cuts the wait short."""
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    async def set_dps(self, dps: Dict[Any, Any]) -> None:
        """Change DPs (CONTROL_NEW). The device confirms with a status push."""
        if not self.connected:
            raise TuyaError("not connected to the heat pump")
        payload = {"protocol": 5, "t": int(time.time()), "data": {"dps": {str(k): v for k, v in dps.items()}}}
        await self._send(CMD_CONTROL_NEW, json.dumps(payload, separators=(",", ":")).encode())

    # -- internals

    def _set_connected(self, value: bool) -> None:
        if value == self.connected:
            return
        if value:
            self._connected.set()
        else:
            self._connected.clear()
        if self._on_connection is not None:
            self._on_connection(value)

    async def _send(self, cmd: int, payload: bytes) -> None:
        async with self._send_lock:
            if self._writer is None or self._session is None:
                raise TuyaError("not connected to the heat pump")
            self._seq += 1
            self._writer.write(encode_frame(self._seq, cmd, payload, self._session))
            try:
                await self._writer.drain()
            except (OSError, ConnectionError) as err:
                raise TuyaError(f"send failed: {err}") from err

    async def _close(self) -> None:
        writer, self._writer, self._session = self._writer, None, None
        self.connected_since = None
        self._set_connected(False)
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):
                pass

    async def _run(self) -> None:
        """Keep a session open forever; nothing but cancellation ends this loop."""
        backoff = BACKOFF_MIN
        while True:
            had_session = False
            try:
                had_session = await self._session_loop()
            except asyncio.CancelledError:
                raise
            except TuyaAuthError as err:
                self.last_error = str(err)
                log = _LOGGER.debug if self.auth_failed else _LOGGER.error
                log("Heat pump at %s rejected the local key: %s", self.host, err)
                backoff = BACKOFF_MAX
                if not self.auth_failed and self._on_auth_error is not None:
                    self.auth_failed = True
                    try:
                        self._on_auth_error()
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Error in the auth error callback")
                self.auth_failed = True
            except Exception as err:  # noqa: BLE001 – any failure means: reconnect
                self.last_error = f"{type(err).__name__}: {err}"
                if self.connected:
                    _LOGGER.warning("Connection to heat pump at %s lost (%s), reconnecting", self.host, self.last_error)
                else:
                    _LOGGER.debug("Heat pump at %s not reachable: %s", self.host, self.last_error)
                had_session = had_session or self.connected
            finally:
                await self._close()
            if had_session:
                backoff = BACKOFF_MIN
            await self._sleep(backoff)
            if not had_session:
                backoff = min(backoff * 2, BACKOFF_MAX)

    async def _session_loop(self) -> bool:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), CONNECT_TIMEOUT
        )
        self._writer = writer
        self._session = await negotiate_session_key(reader, writer, self._key)
        self._seq = 2
        self._sessions += 1
        if self._sessions > 1:
            self.reconnects += 1
            _LOGGER.info("Reconnected to heat pump at %s (after: %s)", self.host, self.last_error)
        self.last_error = None
        self.auth_failed = False
        self.connected_since = time.time()
        self._set_connected(True)
        await self._send(CMD_DP_QUERY_NEW, b"{}")
        if self._push_dps:
            await self._send(CMD_UPDATEDPS, json.dumps({"dpId": self._push_dps}).encode())
        heartbeat = asyncio.ensure_future(self._heartbeat())
        loop = asyncio.get_running_loop()
        last_data = loop.time()
        try:
            while True:
                if heartbeat.done():
                    heartbeat.result()  # re-raises why sending failed
                    raise TuyaError("heartbeat stopped")
                _, cmd, plain = await _read_frame(reader, self._session, READ_TIMEOUT)
                dps = extract_dps(plain)
                if dps:
                    last_data = loop.time()
                    try:
                        self._on_dps(dps)
                    except Exception:  # noqa: BLE001 – a consumer bug must not stop the connection
                        _LOGGER.exception("Error while handling data from the heat pump")
                elif loop.time() - last_data > STALE_TIMEOUT:
                    raise TuyaError(f"no data from the heat pump for {STALE_TIMEOUT:.0f} s")
        finally:
            heartbeat.cancel()

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            await self._send(CMD_HEART_BEAT, b"{}")
