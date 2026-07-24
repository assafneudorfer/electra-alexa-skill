"""AWS SSM Parameter Store backed configuration for the Electra Alexa skill.

All parameters live under the ``/electra-alexa/`` prefix:

- ``/electra-alexa/imei``    (SecureString) - Electra device id
- ``/electra-alexa/token``   (SecureString) - Electra long-lived token
- ``/electra-alexa/devices`` (String, JSON) - map of ac_id -> metadata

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
