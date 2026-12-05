"""Alexa Smart Home directive handling for the Electra AC skill.

The Lambda entry point is :func:`lambda_handler`. All Electra network I/O is
delegated to :class:`~electra_alexa.electra.ElectraController`; everything in
this module is pure Alexa envelope construction and state mapping, kept in small
helpers so tests can assert structure without any network or AWS access.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import config
from .electra import ElectraController, ElectraError

PAYLOAD_VERSION = "3"

# Virtual "All ACs" endpoint --------------------------------------------------
# A synthetic power-only endpoint that fans out to every real Electra AC so the
# user can say "Alexa, turn off all ACs". It advertises no thermostat/
# temperature capabilities, so Alexa never queries a setpoint on it.
ALL_ACS_ENDPOINT_ID = "ALL_ACS"
ALL_ACS_FRIENDLY_NAME = "All ACs"

# Mode mapping ---------------------------------------------------------------
# Alexa thermostat modes we advertise as directly settable.
ALEXA_TO_ELECTRA_MODE: dict[str, str] = {
    "HEAT": "HEAT",
    "COOL": "COOL",
    "AUTO": "AUTO",
}
SUPPORTED_ALEXA_MODES: list[str] = ["HEAT", "COOL", "AUTO"]


def electra_mode_to_alexa(electra_mode: str) -> str:
    """Map an Electra AC mode to the closest Alexa thermostat mode."""
    mapping = {
        "COOL": "COOL",
        "HEAT": "HEAT",
        "AUTO": "AUTO",
        "FAN": "AUTO",
        "DRY": "AUTO",
        "STBY": "OFF",
    }
    return mapping.get(electra_mode, "AUTO")


# Controller cache -----------------------------------------------------------
_CONTROLLER: Optional[ElectraController] = None
# Injectable clock so tests get deterministic timestamps.
_now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


def set_controller(controller: Optional[ElectraController]) -> None:
    """Override the cached controller (used by tests)."""
    global _CONTROLLER
    _CONTROLLER = controller


def reset_controller() -> None:
    """Clear the cached controller so it is rebuilt on next use."""
    global _CONTROLLER
    _CONTROLLER = None


def set_clock(clock: Callable[[], datetime]) -> None:
    """Override the timestamp source (used by tests for determinism)."""
    global _now
    _now = clock


def get_controller() -> ElectraController:
    """Return the cached controller, building it from SSM credentials once."""
    global _CONTROLLER
    if _CONTROLLER is None:
        imei, token = config.load_credentials()
        if not imei or not token:
            raise ElectraError("Electra credentials are not configured in SSM")
        _CONTROLLER = ElectraController(
            imei, token, mode_memory=config.SsmModeMemory()
        )
    return _CONTROLLER


# Envelope helpers -----------------------------------------------------------


def _message_id() -> str:
    return str(uuid.uuid4())


def _iso_timestamp() -> str:
    return _now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _header(
    namespace: str,
    name: str,
    correlation_token: Optional[str] = None,
) -> dict[str, Any]:
    header: dict[str, Any] = {
        "namespace": namespace,
        "name": name,
        "payloadVersion": PAYLOAD_VERSION,
        "messageId": _message_id(),
    }
    if correlation_token is not None:
        header["correlationToken"] = correlation_token
    return header


def _property(
    namespace: str,
    name: str,
    value: Any,
    *,
    uncertainty_ms: int = 500,
) -> dict[str, Any]:
    return {
        "namespace": namespace,
        "name": name,
        "value": value,
        "timeOfSample": _iso_timestamp(),
        "uncertaintyInMilliseconds": uncertainty_ms,
    }


def build_properties(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the ``context.properties`` list from a controller state dict."""
    is_on = bool(state.get("is_on"))
    props: list[dict[str, Any]] = []

    props.append(
        _property(
            "Alexa.PowerController",
            "powerState",
            "ON" if is_on else "OFF",
        )
    )

    thermostat_mode = "OFF" if not is_on else electra_mode_to_alexa(state.get("mode", "STBY"))
    props.append(
        _property("Alexa.ThermostatController", "thermostatMode", thermostat_mode)
    )

    target = state.get("target_temp")
    if target is not None:
        props.append(
            _property(
                "Alexa.ThermostatController",
                "targetSetpoint",
                {"value": int(target), "scale": "CELSIUS"},
            )
        )

    current = state.get("current_temp")
    if current is not None:
        props.append(
            _property(
                "Alexa.TemperatureSensor",
                "temperature",
                {"value": int(current), "scale": "CELSIUS"},
            )
        )

    props.append(
        _property("Alexa.EndpointHealth", "connectivity", {"value": "OK"})
    )
    return props


def build_all_acs_properties(any_on: bool) -> list[dict[str, Any]]:
    """Build the ``context.properties`` list for the virtual "All ACs" endpoint.

    Power-only: just ``powerState`` and ``connectivity`` (no thermostat/
    temperature), so Alexa never asks the aggregate endpoint for a setpoint.
    """
    return [
        _property(
            "Alexa.PowerController",
            "powerState",
            "ON" if any_on else "OFF",
        ),
        _property("Alexa.EndpointHealth", "connectivity", {"value": "OK"}),
    ]


def _state_response(
    name: str,
    endpoint_id: str,
    correlation_token: Optional[str],
    properties: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build an Alexa.Response / Alexa.StateReport envelope with context."""
    return {
        "event": {
            "header": _header("Alexa", name, correlation_token),
            "endpoint": {"endpointId": endpoint_id},
            "payload": {},
        },
        "context": {"properties": properties},
    }


def _error_response(
    endpoint_id: Optional[str],
    correlation_token: Optional[str],
    error_type: str,
    message: str,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "header": _header("Alexa", "ErrorResponse", correlation_token),
        "payload": {"type": error_type, "message": message},
    }
    if endpoint_id is not None:
        event["endpoint"] = {"endpointId": endpoint_id}
    return {"event": event}


# Capability helpers ---------------------------------------------------------


def _capability(interface: str, *, properties: Optional[list[str]] = None,
                configuration: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    cap: dict[str, Any] = {"type": "AlexaInterface", "interface": interface,
                           "version": "3"}
    if properties is not None:
        cap["properties"] = {
            "supported": [{"name": name} for name in properties],
            "proactivelyReported": False,
            "retrievable": True,
        }
    if configuration is not None:
        cap["configuration"] = configuration
    return cap


def _endpoint(ac_id: str, friendly_name: str) -> dict[str, Any]:
    return {
        "endpointId": str(ac_id),
        "manufacturerName": "Electra",
        "friendlyName": friendly_name,
        "description": "Electra Smart air conditioner",
        "displayCategories": ["THERMOSTAT", "AIR_CONDITIONER"],
        "capabilities": [
            _capability("Alexa"),
            _capability("Alexa.PowerController", properties=["powerState"]),
            _capability(
                "Alexa.ThermostatController",
                properties=["targetSetpoint", "thermostatMode"],
                configuration={
                    "supportsScheduling": False,
                    "supportedModes": SUPPORTED_ALEXA_MODES,
                },
            ),
            _capability("Alexa.TemperatureSensor", properties=["temperature"]),
            _capability("Alexa.EndpointHealth", properties=["connectivity"]),
        ],
    }


def _all_acs_endpoint() -> dict[str, Any]:
    """Build the virtual power-only "All ACs" discovery endpoint.

    Advertises only PowerController + Alexa (ReportState) + EndpointHealth so
    Alexa treats it as a simple switch and never queries a setpoint on it.
    """
    return {
        "endpointId": ALL_ACS_ENDPOINT_ID,
        "manufacturerName": "Electra",
        "friendlyName": ALL_ACS_FRIENDLY_NAME,
        "description": "All Electra air conditioners",
        "displayCategories": ["OTHER"],
        "capabilities": [
            _capability("Alexa"),
            _capability("Alexa.PowerController", properties=["powerState"]),
            _capability("Alexa.EndpointHealth", properties=["connectivity"]),
        ],
    }


# Temperature helpers --------------------------------------------------------


def _to_celsius(value: float, scale: str) -> float:
    """Convert an absolute temperature reading to Celsius."""
    if scale and scale.upper() == "FAHRENHEIT":
        return (value - 32.0) * 5.0 / 9.0
    return value


def _delta_to_celsius(value: float, scale: str) -> float:
    """Convert a temperature *delta* to Celsius (no offset)."""
    if scale and scale.upper() == "FAHRENHEIT":
        return value * 5.0 / 9.0
    return value


# Directive dispatch ---------------------------------------------------------


def _directive_parts(event: dict[str, Any]) -> tuple[dict[str, Any], str, str,
                                                     Optional[str], Optional[str],
                                                     dict[str, Any]]:
    directive = event["directive"]
    header = directive["header"]
    namespace = header["namespace"]
    name = header["name"]
    correlation_token = header.get("correlationToken")
    endpoint_id = directive.get("endpoint", {}).get("endpointId")
    payload = directive.get("payload", {})
    return directive, namespace, name, correlation_token, endpoint_id, payload


def _real_device_ids(controller: ElectraController) -> list[str]:
    """Return the real Electra device ids the virtual endpoint fans out to.

    Prefers ``config.load_device_map()`` keys (the same source discovery uses)
    and falls back to ``controller.list_devices()`` when the map is empty, so
    behaviour stays consistent with discovery. The virtual id is excluded.
    """
    device_map = config.load_device_map()
    if device_map:
        ids = [str(ac_id) for ac_id in device_map.keys()]
    else:
        ids = [str(device["id"]) for device in controller.list_devices()]
    return [ac_id for ac_id in ids if ac_id != ALL_ACS_ENDPOINT_ID]


def _handle_discovery(correlation_token: Optional[str]) -> dict[str, Any]:
    controller = get_controller()
    device_map = config.load_device_map()

    endpoints: list[dict[str, Any]] = []
    if device_map:
        for ac_id, meta in device_map.items():
            name = (meta or {}).get("name") or f"AC {ac_id}"
            endpoints.append(_endpoint(str(ac_id), name))
    else:
        for device in controller.list_devices():
            endpoints.append(_endpoint(str(device["id"]), device["name"]))

    # Append the single virtual "All ACs" endpoint after the real devices.
    endpoints.append(_all_acs_endpoint())

    return {
        "event": {
            "header": _header("Alexa.Discovery", "Discover.Response"),
            "payload": {"endpoints": endpoints},
        }
    }


def _report_after_action(
    controller: ElectraController,
    endpoint_id: str,
    correlation_token: Optional[str],
    response_name: str = "Response",
) -> dict[str, Any]:
    state = controller.get_state(endpoint_id)
    return _state_response(
        response_name, endpoint_id, correlation_token, build_properties(state)
    )


def _handle_power(
    controller: ElectraController,
    name: str,
    endpoint_id: str,
    correlation_token: Optional[str],
) -> dict[str, Any]:
    if endpoint_id == ALL_ACS_ENDPOINT_ID:
        return _handle_all_acs_power(controller, name, correlation_token)
    if name == "TurnOn":
        controller.turn_on(endpoint_id)
    elif name == "TurnOff":
        controller.turn_off(endpoint_id)
    else:
        raise _InvalidDirective(f"Unsupported PowerController directive: {name}")
    return _report_after_action(controller, endpoint_id, correlation_token)


def _handle_all_acs_power(
    controller: ElectraController,
    name: str,
    correlation_token: Optional[str],
) -> dict[str, Any]:
    """Fan a PowerController directive out to every real Electra AC.

    Best-effort: per-device failures are collected. If every device fails the
    result is ENDPOINT_UNREACHABLE; if at least one succeeds a normal
    Alexa.Response is returned with the aggregate powerState.
    """
    if name == "TurnOn":
        action = controller.turn_on
        power_on = True
    elif name == "TurnOff":
        action = controller.turn_off
        power_on = False
    else:
        raise _InvalidDirective(f"Unsupported PowerController directive: {name}")

    device_ids = _real_device_ids(controller)
    successes = 0
    errors: list[Exception] = []
    for ac_id in device_ids:
        try:
            action(ac_id)
            successes += 1
        except Exception as exc:  # noqa: BLE001 - best-effort fan-out
            errors.append(exc)

    if successes == 0:
        raise ElectraError(
            "Failed to reach any Electra device for the 'All ACs' endpoint"
        )

    return _state_response(
        "Response",
        ALL_ACS_ENDPOINT_ID,
        correlation_token,
        build_all_acs_properties(power_on),
    )


def _handle_thermostat(
    controller: ElectraController,
    name: str,
    endpoint_id: str,
    correlation_token: Optional[str],
    payload: dict[str, Any],
) -> dict[str, Any]:
    if name == "SetTargetTemperature":
        setpoint = payload.get("targetSetpoint", {})
        value = setpoint.get("value")
        scale = setpoint.get("scale", "CELSIUS")
        if value is None:
            raise _InvalidValue("Missing targetSetpoint value")
        celsius = round(_to_celsius(float(value), scale))
        controller.set_temperature(endpoint_id, int(celsius))
    elif name == "AdjustTargetTemperature":
        delta = payload.get("targetSetpointDelta", {})
        value = delta.get("value")
        scale = delta.get("scale", "CELSIUS")
        if value is None:
            raise _InvalidValue("Missing targetSetpointDelta value")
        current = controller.get_state(endpoint_id).get("target_temp")
        if current is None:
            raise _InvalidValue("Device has no current setpoint to adjust")
        celsius = round(current + _delta_to_celsius(float(value), scale))
        controller.set_temperature(endpoint_id, int(celsius))
    elif name == "SetThermostatMode":
        mode_value = payload.get("thermostatMode", {}).get("value")
        if mode_value == "OFF":
            controller.turn_off(endpoint_id)
        elif mode_value in ALEXA_TO_ELECTRA_MODE:
            controller.set_mode(endpoint_id, ALEXA_TO_ELECTRA_MODE[mode_value])
        else:
            raise _InvalidValue(f"Unsupported thermostat mode: {mode_value}")
    else:
        raise _InvalidDirective(f"Unsupported ThermostatController directive: {name}")
    return _report_after_action(controller, endpoint_id, correlation_token)


def _handle_report_state(
    controller: ElectraController,
    endpoint_id: str,
    correlation_token: Optional[str],
) -> dict[str, Any]:
    if endpoint_id == ALL_ACS_ENDPOINT_ID:
        return _handle_all_acs_report_state(controller, correlation_token)
    state = controller.get_state(endpoint_id)
    return _state_response(
        "StateReport", endpoint_id, correlation_token, build_properties(state)
    )


def _handle_all_acs_report_state(
    controller: ElectraController,
    correlation_token: Optional[str],
) -> dict[str, Any]:
    """Aggregate ReportState for the virtual "All ACs" endpoint.

    ``powerState`` is ON if any real AC is on, else OFF. Individual read
    failures are ignored; if every read fails the endpoint is unreachable.
    """
    device_ids = _real_device_ids(controller)
    any_on = False
    successes = 0
    for ac_id in device_ids:
        try:
            state = controller.get_state(ac_id)
        except Exception:  # noqa: BLE001 - best-effort aggregation
            continue
        successes += 1
        if bool(state.get("is_on")):
            any_on = True

    if successes == 0:
        raise ElectraError(
            "Failed to reach any Electra device for the 'All ACs' endpoint"
        )

    return _state_response(
        "StateReport",
        ALL_ACS_ENDPOINT_ID,
        correlation_token,
        build_all_acs_properties(any_on),
    )


# Internal control-flow exceptions mapped to Alexa error types ---------------


class _InvalidDirective(Exception):
    pass


class _InvalidValue(Exception):
    pass


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """AWS Lambda entry point for Alexa Smart Home directives."""
    try:
        _, namespace, name, correlation_token, endpoint_id, payload = _directive_parts(
            event
        )
    except (KeyError, TypeError):
        return _error_response(
            None, None, "INVALID_DIRECTIVE", "Malformed Alexa directive"
        )

    try:
        if namespace == "Alexa.Discovery" and name == "Discover":
            return _handle_discovery(correlation_token)

        controller = get_controller()

        if endpoint_id is None:
            return _error_response(
                None,
                correlation_token,
                "INVALID_DIRECTIVE",
                "Directive missing endpoint",
            )

        if namespace == "Alexa.PowerController":
            return _handle_power(controller, name, endpoint_id, correlation_token)
        if namespace == "Alexa.ThermostatController":
            return _handle_thermostat(
                controller, name, endpoint_id, correlation_token, payload
            )
        if namespace == "Alexa" and name == "ReportState":
            return _handle_report_state(controller, endpoint_id, correlation_token)

        return _error_response(
            endpoint_id,
            correlation_token,
            "INVALID_DIRECTIVE",
            f"Unsupported directive: {namespace}/{name}",
        )
    except _InvalidValue as exc:
        return _error_response(
            endpoint_id, correlation_token, "INVALID_VALUE", str(exc)
        )
    except _InvalidDirective as exc:
        return _error_response(
            endpoint_id, correlation_token, "INVALID_DIRECTIVE", str(exc)
        )
    except ElectraError as exc:
        return _error_response(
            endpoint_id, correlation_token, "ENDPOINT_UNREACHABLE", str(exc)
        )
