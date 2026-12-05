"""Shared pytest fixtures: fake Electra AC/factory, fake SSM, sample directives.

Everything here is network-free and AWS-free.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from electra_alexa.electra import ElectraFactory


# --- Fake Electra AC / factory ---------------------------------------------


class FakeStatus:
    """Mimic ``DeviceStatusAccessor`` for the fields the controller reads."""

    def __init__(
        self,
        *,
        is_on: bool = True,
        ac_mode: str = "COOL",
        fan_speed: str = "AUTO",
        spt: int | None = 24,
        current_temp: int | None = 26,
        raw_oper: dict[str, Any] | None = None,
    ) -> None:
        self.is_on = is_on
        self.ac_mode = ac_mode
        self.fan_speed = fan_speed
        self.spt = spt
        self.current_temp = current_temp
        # Raw cloud ``OPER`` dict. When omitted it is derived like a model
        # *without* an on/off flag: AC_MODE is "STBY" while the AC is off.
        self.raw_oper = raw_oper

    @property
    def raw(self) -> dict[str, Any]:
        oper = self.raw_oper
        if oper is None:
            oper = {
                "AC_MODE": self.ac_mode if self.is_on else "STBY",
                "SPT": self.spt,
                "FANSPD": self.fan_speed,
            }
        return {"OPER": {"OPER": oper}}


class FakeAC:
    """Records calls made against it so tests can assert behaviour."""

    def __init__(self, imei: str, token: str, ac_id: str) -> None:
        self.imei = imei
        self.token = token
        self.ac_id = ac_id
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # Mutable status the fake reports back.
        self._status = FakeStatus()

    def renew_sid(self) -> None:
        self.calls.append(("renew_sid", {}))

    def update_status(self) -> None:
        self.calls.append(("update_status", {}))

    @property
    def status(self) -> FakeStatus:
        return self._status

    def modify_oper(self, **kwargs: Any) -> None:
        self.calls.append(("modify_oper", kwargs))

    def turn_off(self) -> None:
        self.calls.append(("turn_off", {}))


class FakeACFactory:
    """Injectable factory that hands out (and remembers) ``FakeAC`` instances."""

    def __init__(
        self,
        devices: list[dict[str, Any]] | None = None,
        status: FakeStatus | None = None,
    ) -> None:
        self.devices = devices if devices is not None else [
            {"id": 123456, "name": "Bedroom AC"},
            {"id": 789012, "name": "Living Room AC"},
        ]
        self.status = status
        self.created: list[FakeAC] = []

    def ac_cls(self, imei: str, token: str, ac_id: str) -> FakeAC:
        ac = FakeAC(imei, token, ac_id)
        if self.status is not None:
            ac._status = self.status
        self.created.append(ac)
        return ac

    def get_devices(self, imei: str, token: str) -> list[dict[str, Any]]:
        return self.devices

    def as_factory(self) -> ElectraFactory:
        return ElectraFactory(ac_cls=self.ac_cls, get_devices=self.get_devices)


@pytest.fixture
def fake_factory() -> FakeACFactory:
    return FakeACFactory()


# --- Fake SSM ---------------------------------------------------------------


class _ParameterNotFound(Exception):
    pass


class _FakeSSMExceptions:
    ParameterNotFound = _ParameterNotFound


class FakeSSM:
    """A minimal in-memory stand-in for the boto3 SSM client."""

    def __init__(self, params: dict[str, str] | None = None) -> None:
        self.params: dict[str, str] = dict(params or {})
        self.exceptions = _FakeSSMExceptions()
        self.put_count = 0

    def get_parameter(self, Name: str, WithDecryption: bool = False):  # noqa: N803
        if Name not in self.params:
            raise self.exceptions.ParameterNotFound(Name)
        return {"Parameter": {"Name": Name, "Value": self.params[Name]}}

    def put_parameter(  # noqa: N803
        self, Name: str, Value: str, Type: str = "String", Overwrite: bool = False
    ):
        self.params[Name] = Value
        self.put_count += 1
        return {"Version": 1}


@pytest.fixture
def fake_ssm() -> FakeSSM:
    return FakeSSM()


# --- Deterministic clock ----------------------------------------------------


@pytest.fixture
def fixed_clock():
    return lambda: datetime(2026, 7, 24, 12, 0, 0, tzinfo=timezone.utc)


# --- Sample directives ------------------------------------------------------


def _directive(namespace: str, name: str, endpoint_id: str | None = "123456",
               payload: dict[str, Any] | None = None) -> dict[str, Any]:
    directive: dict[str, Any] = {
        "directive": {
            "header": {
                "namespace": namespace,
                "name": name,
                "payloadVersion": "3",
                "messageId": "msg-1",
                "correlationToken": "corr-1",
            },
            "payload": payload or {},
        }
    }
    if endpoint_id is not None:
        directive["directive"]["endpoint"] = {
            "endpointId": endpoint_id,
            "scope": {"type": "BearerToken", "token": "ignored"},
        }
    return directive


@pytest.fixture
def discovery_directive() -> dict[str, Any]:
    d = _directive("Alexa.Discovery", "Discover", endpoint_id=None)
    d["directive"]["payload"] = {"scope": {"type": "BearerToken", "token": "x"}}
    # Discovery has no correlationToken.
    d["directive"]["header"].pop("correlationToken", None)
    return d


@pytest.fixture
def turn_on_directive() -> dict[str, Any]:
    return _directive("Alexa.PowerController", "TurnOn")


@pytest.fixture
def turn_off_directive() -> dict[str, Any]:
    return _directive("Alexa.PowerController", "TurnOff")


@pytest.fixture
def set_temp_c_directive() -> dict[str, Any]:
    return _directive(
        "Alexa.ThermostatController",
        "SetTargetTemperature",
        payload={"targetSetpoint": {"value": 22, "scale": "CELSIUS"}},
    )


@pytest.fixture
def set_temp_f_directive() -> dict[str, Any]:
    return _directive(
        "Alexa.ThermostatController",
        "SetTargetTemperature",
        payload={"targetSetpoint": {"value": 72, "scale": "FAHRENHEIT"}},
    )


@pytest.fixture
def report_state_directive() -> dict[str, Any]:
    return _directive("Alexa", "ReportState")
