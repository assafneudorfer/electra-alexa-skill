"""AWS SSM Parameter Store backed configuration for the Electra Alexa skill.

All parameters live under the ``/electra-alexa/`` prefix:

- ``/electra-alexa/imei``    (SecureString) - Electra device id
- ``/electra-alexa/token``   (SecureString) - Electra long-lived token
- ``/electra-alexa/devices`` (String, JSON) - map of ac_id -> metadata
- ``/electra-alexa/last-mode/<ac_id>`` (String) - last operating mode, written
  at runtime so power-on can resume it (see :class:`SsmModeMemory`)

Every function accepts an injectable ``ssm`` client so the module can be unit
tested against an in-memory / moto double without touching real AWS.
"""

from __future__ import annotations

import json
from typing import Any, Optional

import boto3

PARAM_PREFIX = "/electra-alexa"

IMEI_PARAM = f"{PARAM_PREFIX}/imei"
TOKEN_PARAM = f"{PARAM_PREFIX}/token"
DEVICES_PARAM = f"{PARAM_PREFIX}/devices"
LAST_MODE_PARAM_PREFIX = f"{PARAM_PREFIX}/last-mode"


def _client(ssm: Optional[Any]) -> Any:
    """Return the provided SSM client or a freshly created default one."""
    return ssm if ssm is not None else boto3.client("ssm")


def _get_parameter(ssm: Any, name: str, *, decrypt: bool) -> Optional[str]:
    """Fetch a single parameter value, returning ``None`` if it is missing."""
    try:
        resp = ssm.get_parameter(Name=name, WithDecryption=decrypt)
    except ssm.exceptions.ParameterNotFound:
        return None
    return resp["Parameter"]["Value"]


def load_credentials(ssm: Optional[Any] = None) -> tuple[Optional[str], Optional[str]]:
    """Load ``(imei, token)`` from SSM SecureString parameters.

    Missing parameters come back as ``None`` rather than raising.
    """
    client = _client(ssm)
    imei = _get_parameter(client, IMEI_PARAM, decrypt=True)
    token = _get_parameter(client, TOKEN_PARAM, decrypt=True)
    return imei, token


def load_device_map(ssm: Optional[Any] = None) -> dict[str, Any]:
    """Load the device metadata map (JSON) from SSM. Returns ``{}`` if absent."""
    client = _client(ssm)
    raw = _get_parameter(client, DEVICES_PARAM, decrypt=False)
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def save_credentials(imei: str, token: str, ssm: Optional[Any] = None) -> None:
    """Persist ``imei`` and ``token`` as SecureString parameters (overwriting)."""
    client = _client(ssm)
    client.put_parameter(
        Name=IMEI_PARAM, Value=imei, Type="SecureString", Overwrite=True
    )
    client.put_parameter(
        Name=TOKEN_PARAM, Value=token, Type="SecureString", Overwrite=True
    )


def save_device_map(device_map: dict[str, Any], ssm: Optional[Any] = None) -> None:
    """Persist the device metadata map as a JSON String parameter (overwriting)."""
    client = _client(ssm)
    client.put_parameter(
        Name=DEVICES_PARAM,
        Value=json.dumps(device_map),
        Type="String",
        Overwrite=True,
    )


def _last_mode_param(ac_id: str) -> str:
    return f"{LAST_MODE_PARAM_PREFIX}/{ac_id}"


def load_last_mode(ac_id: str, ssm: Optional[Any] = None) -> Optional[str]:
    """Return the AC's remembered operating mode, or ``None`` if unknown."""
    return _get_parameter(_client(ssm), _last_mode_param(ac_id), decrypt=False)


def save_last_mode(ac_id: str, mode: str, ssm: Optional[Any] = None) -> None:
    """Persist the AC's last operating mode (overwriting)."""
    _client(ssm).put_parameter(
        Name=_last_mode_param(ac_id), Value=mode, Type="String", Overwrite=True
    )


class SsmModeMemory:
    """SSM-backed mode memory (satisfies ``electra.ModeMemory``).

    Values are cached per warm Lambda container, so repeated power cycles in the
    same mode cost no extra SSM writes.
    """

    def __init__(self, ssm: Optional[Any] = None) -> None:
        self._ssm = ssm
        self._cache: dict[str, Optional[str]] = {}

    def _client(self) -> Any:
        if self._ssm is None:
            self._ssm = _client(None)
        return self._ssm

    def get(self, ac_id: str) -> Optional[str]:
        ac_id = str(ac_id)
        if ac_id not in self._cache:
            self._cache[ac_id] = load_last_mode(ac_id, self._client())
        return self._cache[ac_id]

    def set(self, ac_id: str, mode: str) -> None:
        ac_id = str(ac_id)
        if self._cache.get(ac_id) == mode:
            return
        save_last_mode(ac_id, mode, self._client())
        self._cache[ac_id] = mode
