"""Unit tests for ElectraController (electrasmart mocked, no network)."""

from __future__ import annotations

import pytest

from electra_alexa.electra import ElectraController, ElectraError

from conftest import FakeACFactory, FakeStatus


def make_controller(factory: FakeACFactory) -> ElectraController:
    return ElectraController("imei-x", "token-y", factory.as_factory())


def test_get_state_maps_status_fields():
    status = FakeStatus(
        is_on=True, ac_mode="COOL", fan_speed="HIGH", spt=23, current_temp=27
    )
    factory = FakeACFactory(status=status)
    controller = make_controller(factory)

    state = controller.get_state("123456")

    assert state == {
        "is_on": True,
        "mode": "COOL",
        "fan_speed": "HIGH",
        "target_temp": 23,
        "current_temp": 27,
    }
    # renew_sid must happen before update_status.
    ac = factory.created[-1]
    names = [c[0] for c in ac.calls]
    assert names == ["renew_sid", "update_status"]


def test_get_state_handles_missing_current_temp():
    status = FakeStatus(spt=None, current_temp=None)
    factory = FakeACFactory(status=status)
    controller = make_controller(factory)

    state = controller.get_state("123456")
    assert state["target_temp"] is None
    assert state["current_temp"] is None


def test_turn_on_calls_modify_oper_with_mode():
    factory = FakeACFactory()
    controller = make_controller(factory)

    controller.turn_on("123456", mode="COOL")

    ac = factory.created[-1]
    assert ("renew_sid", {}) == ac.calls[0]
    assert ("modify_oper", {"ac_mode": "COOL"}) in ac.calls


def test_turn_off_calls_turn_off():
    factory = FakeACFactory()
    controller = make_controller(factory)

    controller.turn_off("123456")

    ac = factory.created[-1]
    assert ("turn_off", {}) in ac.calls


def test_set_temperature_calls_modify_oper_with_temperature():
    factory = FakeACFactory()
    controller = make_controller(factory)

    controller.set_temperature("123456", 21)

    ac = factory.created[-1]
    assert ("modify_oper", {"temperature": 21}) in ac.calls


def test_set_mode_and_set_fan():
    factory = FakeACFactory()
    controller = make_controller(factory)

    controller.set_mode("123456", "HEAT")
    controller.set_fan("123456", "LOW")

    modify_calls = [c[1] for c in factory.created[-2].calls if c[0] == "modify_oper"]
    assert {"ac_mode": "HEAT"} in modify_calls
    fan_calls = [c[1] for c in factory.created[-1].calls if c[0] == "modify_oper"]
    assert {"fan_speed": "LOW"} in fan_calls


def test_list_devices_normalises_ids_and_names():
    factory = FakeACFactory(
        devices=[{"id": 5, "name": "Office"}, {"id": 6, "name": None}]
    )
    controller = make_controller(factory)

    devices = controller.list_devices()
    assert devices[0] == {"id": "5", "name": "Office"}
    assert devices[1]["id"] == "6"
    assert devices[1]["name"]  # a fallback name was produced


def test_errors_are_wrapped_as_electra_error():
    def boom_ac(imei, token, ac_id):
        class Broken:
            def renew_sid(self):
                raise RuntimeError("network down")

        return Broken()

    factory = FakeACFactory()
    factory_obj = factory.as_factory()
    factory_obj.ac_cls = boom_ac
    controller = ElectraController("imei", "token", factory_obj)

    with pytest.raises(ElectraError):
        controller.turn_on("123456")


def test_list_devices_error_wrapped():
    def boom_get_devices(imei, token):
        raise RuntimeError("no account")

    factory_obj = FakeACFactory().as_factory()
    factory_obj.get_devices = boom_get_devices
    controller = ElectraController("imei", "token", factory_obj)

    with pytest.raises(ElectraError):
        controller.list_devices()
