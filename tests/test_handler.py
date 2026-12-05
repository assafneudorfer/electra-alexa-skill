"""Unit tests for the Alexa Smart Home handler (Electra + AWS mocked)."""

from __future__ import annotations

import pytest

from electra_alexa import handler
from electra_alexa.electra import ElectraController, ElectraError

from conftest import FakeACFactory, FakeStatus


@pytest.fixture(autouse=True)
def _reset_handler(monkeypatch, fixed_clock):
    """Deterministic clock, no device map, clean controller cache per test."""
    handler.reset_controller()
    handler.set_clock(fixed_clock)
    monkeypatch.setattr(handler.config, "load_device_map", lambda ssm=None: {})
    yield
    handler.reset_controller()
    handler.set_clock(lambda: __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc))


def install_controller(status: FakeStatus | None = None) -> FakeACFactory:
    factory = FakeACFactory(status=status)
    controller = ElectraController("imei", "token", factory.as_factory())
    handler.set_controller(controller)
    return factory


def test_get_controller_uses_ssm_mode_memory(monkeypatch):
    monkeypatch.setattr(
        handler.config, "load_credentials", lambda ssm=None: ("imei", "token")
    )

    controller = handler.get_controller()

    assert isinstance(controller._mode_memory, handler.config.SsmModeMemory)


# --- Discovery --------------------------------------------------------------


def test_discovery_returns_endpoints_with_capabilities(discovery_directive):
    install_controller()
    resp = handler.lambda_handler(discovery_directive, None)

    header = resp["event"]["header"]
    assert header["namespace"] == "Alexa.Discovery"
    assert header["name"] == "Discover.Response"

    endpoints = resp["event"]["payload"]["endpoints"]
    # Two real devices plus the virtual "All ACs" endpoint.
    assert len(endpoints) == 3
    ep = endpoints[0]
    assert ep["endpointId"] == "123456"
    assert ep["displayCategories"] == ["THERMOSTAT", "AIR_CONDITIONER"]

    interfaces = {c["interface"] for c in ep["capabilities"]}
    assert interfaces == {
        "Alexa",
        "Alexa.PowerController",
        "Alexa.ThermostatController",
        "Alexa.TemperatureSensor",
        "Alexa.EndpointHealth",
    }
    thermostat = next(
        c for c in ep["capabilities"]
        if c["interface"] == "Alexa.ThermostatController"
    )
    assert thermostat["configuration"]["supportedModes"] == ["HEAT", "COOL", "AUTO"]
    assert thermostat["configuration"]["supportsScheduling"] is False


def test_discovery_uses_device_map_when_present(monkeypatch, discovery_directive):
    install_controller()
    monkeypatch.setattr(
        handler.config,
        "load_device_map",
        lambda ssm=None: {"999": {"name": "Guest AC"}},
    )
    resp = handler.lambda_handler(discovery_directive, None)
    endpoints = resp["event"]["payload"]["endpoints"]
    # One real device from the map plus the virtual "All ACs" endpoint.
    assert len(endpoints) == 2
    assert endpoints[0]["endpointId"] == "999"
    assert endpoints[0]["friendlyName"] == "Guest AC"
    assert endpoints[-1]["endpointId"] == handler.ALL_ACS_ENDPOINT_ID


# --- PowerController --------------------------------------------------------


def test_turn_on_produces_valid_response_and_calls_controller(turn_on_directive):
    factory = install_controller()
    resp = handler.lambda_handler(turn_on_directive, None)

    header = resp["event"]["header"]
    assert header["namespace"] == "Alexa"
    assert header["name"] == "Response"
    assert header["correlationToken"] == "corr-1"
    assert resp["event"]["endpoint"]["endpointId"] == "123456"

    # A modify_oper turn-on call happened.
    modify = [c for ac in factory.created for c in ac.calls if c[0] == "modify_oper"]
    assert any("ac_mode" in kwargs for _, kwargs in modify)

    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "ON"


def test_turn_on_resumes_last_mode_instead_of_cool(turn_on_directive):
    status = FakeStatus(
        is_on=False,
        ac_mode="STBY",
        raw_oper={"TURN_ON_OFF": "OFF", "AC_MODE": "HEAT", "SPT": 27},
    )
    factory = install_controller(status)

    handler.lambda_handler(turn_on_directive, None)

    modify = [kw for ac in factory.created for c, kw in ac.calls if c == "modify_oper"]
    assert modify == [{"ac_mode": "HEAT"}]


def test_turn_off_calls_turn_off(turn_off_directive):
    factory = install_controller(status=FakeStatus(is_on=False, ac_mode="STBY"))
    resp = handler.lambda_handler(turn_off_directive, None)

    assert any(c[0] == "turn_off" for ac in factory.created for c in ac.calls)
    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "OFF"
    assert props["thermostatMode"] == "OFF"


# --- ThermostatController ---------------------------------------------------


def test_set_target_temperature_celsius(set_temp_c_directive):
    factory = install_controller()
    resp = handler.lambda_handler(set_temp_c_directive, None)

    temps = [
        kwargs["temperature"]
        for ac in factory.created
        for name, kwargs in ac.calls
        if name == "modify_oper" and "temperature" in kwargs
    ]
    assert temps == [22]
    assert resp["event"]["header"]["name"] == "Response"


def test_set_target_temperature_fahrenheit_converts(set_temp_f_directive):
    factory = install_controller()
    handler.lambda_handler(set_temp_f_directive, None)

    temps = [
        kwargs["temperature"]
        for ac in factory.created
        for name, kwargs in ac.calls
        if name == "modify_oper" and "temperature" in kwargs
    ]
    # 72F -> 22.2C -> rounds to 22.
    assert temps == [22]


def test_adjust_target_temperature(monkeypatch):
    factory = install_controller(status=FakeStatus(spt=24))
    directive = {
        "directive": {
            "header": {
                "namespace": "Alexa.ThermostatController",
                "name": "AdjustTargetTemperature",
                "payloadVersion": "3",
                "messageId": "m",
                "correlationToken": "corr-1",
            },
            "endpoint": {"endpointId": "123456"},
            "payload": {"targetSetpointDelta": {"value": -2, "scale": "CELSIUS"}},
        }
    }
    handler.lambda_handler(directive, None)
    temps = [
        kwargs["temperature"]
        for ac in factory.created
        for name, kwargs in ac.calls
        if name == "modify_oper" and "temperature" in kwargs
    ]
    assert temps == [22]  # 24 + (-2)


def test_set_thermostat_mode_maps_to_electra():
    factory = install_controller()
    directive = {
        "directive": {
            "header": {
                "namespace": "Alexa.ThermostatController",
                "name": "SetThermostatMode",
                "payloadVersion": "3",
                "messageId": "m",
                "correlationToken": "corr-1",
            },
            "endpoint": {"endpointId": "123456"},
            "payload": {"thermostatMode": {"value": "HEAT"}},
        }
    }
    handler.lambda_handler(directive, None)
    modes = [
        kwargs["ac_mode"]
        for ac in factory.created
        for name, kwargs in ac.calls
        if name == "modify_oper" and "ac_mode" in kwargs
    ]
    assert "HEAT" in modes


def test_set_thermostat_mode_off_turns_off():
    factory = install_controller(status=FakeStatus(is_on=False, ac_mode="STBY"))
    directive = {
        "directive": {
            "header": {
                "namespace": "Alexa.ThermostatController",
                "name": "SetThermostatMode",
                "payloadVersion": "3",
                "messageId": "m",
            },
            "endpoint": {"endpointId": "123456"},
            "payload": {"thermostatMode": {"value": "OFF"}},
        }
    }
    handler.lambda_handler(directive, None)
    assert any(c[0] == "turn_off" for ac in factory.created for c in ac.calls)


# --- ReportState ------------------------------------------------------------


def test_report_state_returns_state_report(report_state_directive):
    install_controller(
        status=FakeStatus(is_on=True, ac_mode="COOL", spt=24, current_temp=26)
    )
    resp = handler.lambda_handler(report_state_directive, None)

    assert resp["event"]["header"]["name"] == "StateReport"
    assert resp["event"]["endpoint"]["endpointId"] == "123456"

    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "ON"
    assert props["thermostatMode"] == "COOL"
    assert props["targetSetpoint"] == {"value": 24, "scale": "CELSIUS"}
    assert props["temperature"] == {"value": 26, "scale": "CELSIUS"}
    assert props["connectivity"] == {"value": "OK"}

    # Timestamps are deterministic and ISO8601 Z.
    for p in resp["context"]["properties"]:
        assert p["timeOfSample"].endswith("Z")
        assert "uncertaintyInMilliseconds" in p


# --- Errors -----------------------------------------------------------------


def test_unknown_endpoint_returns_error_response():
    def boom_ac(imei, token, ac_id):
        class Broken:
            def renew_sid(self):
                raise RuntimeError("unknown endpoint")

        return Broken()

    factory_obj = FakeACFactory().as_factory()
    factory_obj.ac_cls = boom_ac
    handler.set_controller(ElectraController("imei", "token", factory_obj))

    directive = {
        "directive": {
            "header": {
                "namespace": "Alexa",
                "name": "ReportState",
                "payloadVersion": "3",
                "messageId": "m",
                "correlationToken": "corr-1",
            },
            "endpoint": {"endpointId": "does-not-exist"},
            "payload": {},
        }
    }
    resp = handler.lambda_handler(directive, None)
    assert resp["event"]["header"]["name"] == "ErrorResponse"
    assert resp["event"]["payload"]["type"] == "ENDPOINT_UNREACHABLE"


def test_malformed_directive_returns_invalid_directive():
    resp = handler.lambda_handler({}, None)
    assert resp["event"]["header"]["name"] == "ErrorResponse"
    assert resp["event"]["payload"]["type"] == "INVALID_DIRECTIVE"


def test_invalid_value_for_bad_mode():
    install_controller()
    directive = {
        "directive": {
            "header": {
                "namespace": "Alexa.ThermostatController",
                "name": "SetThermostatMode",
                "payloadVersion": "3",
                "messageId": "m",
                "correlationToken": "corr-1",
            },
            "endpoint": {"endpointId": "123456"},
            "payload": {"thermostatMode": {"value": "ECO"}},
        }
    }
    resp = handler.lambda_handler(directive, None)
    assert resp["event"]["payload"]["type"] == "INVALID_VALUE"


# --- Virtual "All ACs" endpoint ---------------------------------------------


def _all_acs_directive(namespace: str, name: str) -> dict:
    return {
        "directive": {
            "header": {
                "namespace": namespace,
                "name": name,
                "payloadVersion": "3",
                "messageId": "m",
                "correlationToken": "corr-1",
            },
            "endpoint": {"endpointId": handler.ALL_ACS_ENDPOINT_ID},
            "payload": {},
        }
    }


def test_discovery_includes_all_acs_endpoint(discovery_directive):
    install_controller()
    resp = handler.lambda_handler(discovery_directive, None)
    endpoints = resp["event"]["payload"]["endpoints"]

    virtual = next(
        e for e in endpoints if e["endpointId"] == handler.ALL_ACS_ENDPOINT_ID
    )
    assert virtual["friendlyName"] == handler.ALL_ACS_FRIENDLY_NAME
    assert virtual["manufacturerName"] == "Electra"
    assert virtual["description"] == "All Electra air conditioners"
    assert virtual["displayCategories"] == ["OTHER"]

    interfaces = {c["interface"] for c in virtual["capabilities"]}
    assert interfaces == {"Alexa", "Alexa.PowerController", "Alexa.EndpointHealth"}
    assert "Alexa.ThermostatController" not in interfaces
    assert "Alexa.TemperatureSensor" not in interfaces


def test_all_acs_turn_off_fans_out_to_every_device():
    factory = install_controller(status=FakeStatus(is_on=False, ac_mode="STBY"))
    resp = handler.lambda_handler(
        _all_acs_directive("Alexa.PowerController", "TurnOff"), None
    )

    # turn_off was invoked exactly once per real device id (from list_devices).
    turned_off_ids = {
        ac.ac_id
        for ac in factory.created
        if any(c[0] == "turn_off" for c in ac.calls)
    }
    assert turned_off_ids == {"123456", "789012"}

    assert resp["event"]["header"]["namespace"] == "Alexa"
    assert resp["event"]["header"]["name"] == "Response"
    assert resp["event"]["endpoint"]["endpointId"] == handler.ALL_ACS_ENDPOINT_ID
    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "OFF"
    assert props["connectivity"] == {"value": "OK"}
    # No thermostat/temperature properties on the aggregate endpoint.
    assert "thermostatMode" not in props
    assert "targetSetpoint" not in props
    assert "temperature" not in props


def test_all_acs_turn_on_fans_out_and_reports_on():
    factory = install_controller()
    resp = handler.lambda_handler(
        _all_acs_directive("Alexa.PowerController", "TurnOn"), None
    )

    turned_on_ids = {
        ac.ac_id
        for ac in factory.created
        if any(c[0] == "modify_oper" for c in ac.calls)
    }
    assert turned_on_ids == {"123456", "789012"}
    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "ON"


def test_all_acs_turn_off_partial_failure_still_succeeds(monkeypatch):
    factory = install_controller(status=FakeStatus(is_on=False, ac_mode="STBY"))
    controller = handler.get_controller()
    real_turn_off = controller.turn_off

    def flaky_turn_off(ac_id):
        if ac_id == "123456":
            raise ElectraError("boom")
        return real_turn_off(ac_id)

    monkeypatch.setattr(controller, "turn_off", flaky_turn_off)
    resp = handler.lambda_handler(
        _all_acs_directive("Alexa.PowerController", "TurnOff"), None
    )

    # One device failed, the other succeeded -> still a normal response.
    assert resp["event"]["header"]["name"] == "Response"
    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "OFF"


def test_all_acs_turn_off_all_fail_returns_unreachable(monkeypatch):
    install_controller(status=FakeStatus(is_on=False, ac_mode="STBY"))
    controller = handler.get_controller()

    def always_fail(ac_id):
        raise ElectraError("boom")

    monkeypatch.setattr(controller, "turn_off", always_fail)
    resp = handler.lambda_handler(
        _all_acs_directive("Alexa.PowerController", "TurnOff"), None
    )

    assert resp["event"]["header"]["name"] == "ErrorResponse"
    assert resp["event"]["payload"]["type"] == "ENDPOINT_UNREACHABLE"


def test_all_acs_report_state_on_when_any_device_on(monkeypatch):
    install_controller()
    controller = handler.get_controller()

    states = {"123456": {"is_on": False}, "789012": {"is_on": True}}
    monkeypatch.setattr(controller, "get_state", lambda ac_id: states[ac_id])

    resp = handler.lambda_handler(
        _all_acs_directive("Alexa", "ReportState"), None
    )
    assert resp["event"]["header"]["name"] == "StateReport"
    assert resp["event"]["endpoint"]["endpointId"] == handler.ALL_ACS_ENDPOINT_ID
    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "ON"
    assert props["connectivity"] == {"value": "OK"}


def test_all_acs_report_state_off_when_all_devices_off(monkeypatch):
    install_controller()
    controller = handler.get_controller()

    monkeypatch.setattr(controller, "get_state", lambda ac_id: {"is_on": False})

    resp = handler.lambda_handler(
        _all_acs_directive("Alexa", "ReportState"), None
    )
    props = {p["name"]: p["value"] for p in resp["context"]["properties"]}
    assert props["powerState"] == "OFF"
