"""Unit tests for ElectraController (electrasmart mocked, no network)."""

from __future__ import annotations

import pytest

from electra_alexa.electra import (
    ElectraController,
    ElectraError,
    InMemoryModeMemory,
)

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


# --- Power-on resumes the last mode -----------------------------------------


def _modify_calls(factory: FakeACFactory) -> list[dict]:
    return [kw for ac in factory.created for name, kw in ac.calls if name == "modify_oper"]


def test_turn_on_without_flag_and_no_memory_defaults_to_cool():
    factory = FakeACFactory(status=FakeStatus(is_on=False, ac_mode="STBY"))
    controller = make_controller(factory)

    controller.turn_on("123456")

    assert _modify_calls(factory) == [{"ac_mode": "COOL"}]


def test_turn_on_with_on_off_flag_resumes_device_mode():
    # Models with TURN_ON_OFF keep AC_MODE in the cloud while off.
    status = FakeStatus(
        is_on=False,
        ac_mode="STBY",
        raw_oper={"TURN_ON_OFF": "OFF", "AC_MODE": "HEAT", "SPT": 27},
    )
    factory = FakeACFactory(status=status)
    controller = make_controller(factory)

    controller.turn_on("123456")

    assert _modify_calls(factory) == [{"ac_mode": "HEAT"}]


def test_turn_on_without_flag_resumes_mode_remembered_at_turn_off():
    status = FakeStatus(is_on=True, ac_mode="HEAT")
    factory = FakeACFactory(status=status)
    controller = make_controller(factory)

    controller.turn_off("123456")
    # The cloud now reports standby: the previous mode is gone from the device.
    status.is_on, status.ac_mode = False, "STBY"
    controller.turn_on("123456")

    assert _modify_calls(factory) == [{"ac_mode": "HEAT"}]


def test_turn_on_keeps_current_mode_when_already_on():
    factory = FakeACFactory(status=FakeStatus(is_on=True, ac_mode="DRY"))
    controller = make_controller(factory)

    controller.turn_on("123456")

    assert _modify_calls(factory) == [{"ac_mode": "DRY"}]


def test_turn_off_when_already_off_keeps_remembered_mode():
    memory = InMemoryModeMemory()
    memory.set("123456", "HEAT")
    factory = FakeACFactory(status=FakeStatus(is_on=False, ac_mode="STBY"))
    controller = ElectraController("i", "t", factory.as_factory(), memory)

    controller.turn_off("123456")

    assert memory.get("123456") == "HEAT"


def test_set_mode_is_remembered_for_next_turn_on():
    memory = InMemoryModeMemory()
    factory = FakeACFactory()
    controller = ElectraController("i", "t", factory.as_factory(), memory)

    controller.set_mode("123456", "FAN")

    assert memory.get("123456") == "FAN"


def test_mode_memory_failures_do_not_break_power_commands():
    class BrokenMemory:
        def get(self, ac_id):
            raise RuntimeError("ssm down")

        def set(self, ac_id, mode):
            raise RuntimeError("ssm down")

    status = FakeStatus(is_on=True, ac_mode="HEAT")
    factory = FakeACFactory(status=status)
    controller = ElectraController("i", "t", factory.as_factory(), BrokenMemory())

    controller.turn_off("123456")
    status.is_on, status.ac_mode = False, "STBY"
    controller.turn_on("123456")

    assert ("turn_off", {}) in factory.created[0].calls
    assert _modify_calls(factory) == [{"ac_mode": "COOL"}]
