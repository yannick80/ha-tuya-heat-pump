"""Tuya IoT platform (cloud project) – only used during setup to get the local key.

Pure module: no Home Assistant imports, Python 3.9 compatible. The HTTP
session (aiohttp) is passed in by the caller.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Dict, List, Optional

REGIONS = {
    "eu": "https://openapi.tuyaeu.com",
    "eu_west": "https://openapi-weaz.tuyaeu.com",
    "us": "https://openapi.tuyaus.com",
    "us_east": "https://openapi-ueaz.tuyaus.com",
    "cn": "https://openapi.tuyacn.com",
    "in": "https://openapi.tuyain.com",
}
HEAT_PUMP_CATEGORY = "znrb"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
AUTH_ERROR_CODES = {1004, 1010, 1011, 1106, 2009, 2017}


class CloudError(Exception):
    """The cloud request failed."""


class CloudAuthError(CloudError):
    """Access ID / secret / region do not fit."""


def canonical_url(path: str, params: Optional[Dict[str, Any]] = None) -> str:
    if not params:
        return path
    return path + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))


def sign(access_id: str, secret: str, t: str, method: str, url: str, token: str = "", body: bytes = b"") -> str:
    """Tuya OpenAPI signature (HMAC-SHA256, like the official SDK, no nonce)."""
    content_sha = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
    string_to_sign = f"{method}\n{content_sha}\n\n{url}"
    message = access_id + token + t + string_to_sign
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest().upper()


class TuyaCloud:
    def __init__(self, session: Any, access_id: str, secret: str, region: str) -> None:
        if region not in REGIONS:
            raise CloudError(f"unknown region {region}")
        self._session = session
        self._id = access_id.strip()
        self._secret = secret.strip()
        self._base = REGIONS[region]
        self._token = ""

    async def _request(self, path: str, params: Optional[Dict[str, Any]] = None, auth: bool = True) -> Any:
        if auth and not self._token:
            result = await self._request("/v1.0/token", {"grant_type": 1}, auth=False)
            self._token = result["access_token"]
        params = {k: v for k, v in (params or {}).items() if v is not None}
        url = canonical_url(path, params)
        t = str(int(time.time() * 1000))
        token = self._token if auth else ""
        headers = {
            "client_id": self._id,
            "t": t,
            "sign_method": "HMAC-SHA256",
            "sign": sign(self._id, self._secret, t, "GET", url, token),
        }
        if auth:
            headers["access_token"] = token
        try:
            async with self._session.get(self._base + url, headers=headers, timeout=15) as resp:
                data = json.loads(await resp.text())
        except Exception as err:  # noqa: BLE001 – network, timeout, broken JSON
            raise CloudError(f"{type(err).__name__}: {err}") from err
        if not data.get("success"):
            code, msg = data.get("code"), data.get("msg")
            if code in AUTH_ERROR_CODES:
                raise CloudAuthError(f"{code}: {msg}")
            raise CloudError(f"{code}: {msg}")
        return data.get("result")

    async def devices(self) -> List[Dict[str, Any]]:
        """Devices of the linked Smart Life account; heat pumps first."""
        devices: List[Dict[str, Any]] = []
        last_row_key = None
        for _ in range(20):
            result = await self._request(
                "/v1.0/iot-01/associated-users/devices", {"last_row_key": last_row_key, "size": 50}
            )
            devices.extend(result.get("devices", []))
            if not result.get("has_more"):
                break
            last_row_key = result.get("last_row_key")
        devices.sort(key=lambda d: (d.get("category") != HEAT_PUMP_CATEGORY, str(d.get("name", ""))))
        return devices

    async def local_key(self, device_id: str) -> str:
        result = await self._request(f"/v1.0/devices/{device_id}")
        key = result.get("local_key") if isinstance(result, dict) else None
        if not key:
            raise CloudError("no local key in the device data")
        return key
