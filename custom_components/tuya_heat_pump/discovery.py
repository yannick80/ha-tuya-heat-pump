"""Find Tuya devices on the local network by their UDP broadcasts.

Pure module: no Home Assistant imports, Python 3.9 compatible.

Devices with protocol 3.3/3.4 broadcast a small JSON (gwId, ip, version,
productKey) every few seconds on UDP 6667, AES-ECB encrypted with a fixed,
publicly known key.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Dict, Optional

from .protocol import PREFIX, _ecb, unpad

_LOGGER = logging.getLogger(__name__)

UDP_KEY = hashlib.md5(b"yGAdlopoPVldABfn").digest()  # noqa: S324 – fixed protocol key
PORTS = (6666, 6667)


def decode_broadcast(data: bytes) -> Optional[Dict[str, Any]]:
    """One broadcast packet → its JSON content (None if it is not one)."""
    if not data.startswith(PREFIX) or len(data) < 28:
        return None
    payload = data[20:-8]  # header + return code … CRC + suffix
    try:
        if not payload.startswith(b"{"):
            payload = unpad(_ecb(UDP_KEY, payload, True))
        info = json.loads(payload)
    except Exception:  # noqa: BLE001 – foreign or broken packets are ignored
        return None
    return info if isinstance(info, dict) and info.get("gwId") else None


class _Listener(asyncio.DatagramProtocol):
    def __init__(self, found: Dict[str, Dict[str, Any]], wanted: Optional[str], done: asyncio.Event):
        self.found = found
        self.wanted = wanted
        self.done = done

    def datagram_received(self, data: bytes, addr: Any) -> None:
        info = decode_broadcast(data)
        if info is None:
            return
        info.setdefault("ip", addr[0])
        self.found[info["gwId"]] = info
        if self.wanted and info["gwId"] == self.wanted:
            self.done.set()


async def discover(device_id: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Dict[str, Any]]:
    """Listen for broadcasts; returns early once ``device_id`` was seen.

    Result: ``{device id: {"ip": …, "version": …, "productKey": …, …}}``.
    """
    loop = asyncio.get_running_loop()
    found: Dict[str, Dict[str, Any]] = {}
    done = asyncio.Event()
    transports = []
    for port in PORTS:
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _Listener(found, device_id, done),
                local_addr=("0.0.0.0", port),  # noqa: S104 – broadcasts arrive on all interfaces
                reuse_port=True,
                allow_broadcast=True,
            )
            transports.append(transport)
        except OSError as err:
            _LOGGER.debug("Cannot listen on UDP %s: %s", port, err)
    if not transports:
        return found
    try:
        await asyncio.wait_for(done.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    finally:
        for transport in transports:
            transport.close()
    return found
