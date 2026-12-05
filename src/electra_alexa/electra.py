"""Thin, network-isolated wrapper around the ``electrasmart`` library.

``ElectraController`` is the single place that performs Electra cloud I/O. Every
public method wraps the underlying library calls and raises a clean
:class:`ElectraError` on any failure, so the Alexa handler never has to reason
about ``requests`` exceptions, assertion errors, or ``RenewSidAndRetryException``.

The library entry points (the ``AC`` class and ``get_devices``) are injected via
a factory so unit tests can supply fakes without any network access.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol

import electrasmart.client as electra_client

logger = logging.getLogger(__name__)

# Electra operating modes that can be restored on power-on ("STBY" is off).
RESTORABLE_MODES = frozenset({"COOL", "HEAT", "AUTO", "FAN", "DRY"})
# Used only when neither the device nor the mode memory knows a previous mode.
DEFAULT_ON_MODE = "COOL"


class ElectraError(Exception):
    """Raised for any failure talking to the Electra cloud service."""


class ModeMemory(Protocol):
    """Remembers each AC's last operating mode across power cycles.

    Needed for models without an on/off flag: turning those off overwrites
    ``AC_MODE`` with ``STBY`` in the cloud, so the previous mode is lost.
    """

    def get(self, ac_id: str) -> Optional[str]: ...

    def set(self, ac_id: str, mode: str) -> None: ...


class InMemoryModeMemory:
    """Process-local :class:`ModeMemory` (the default; used by tests)."""

    def __init__(self) -> None:
        self._modes: dict[str, str] = {}

    def get(self, ac_id: str) -> Optional[str]:
        return self._modes.get(str(ac_id))

    def set(self, ac_id: str, mode: str) -> None:
        self._modes[str(ac_id)] = mode


def _oper(ac: Any) -> dict[str, Any]:
    """Return the raw ``OPER`` dict from an AC's last fetched status."""
    raw = getattr(ac.status, "raw", None) or {}
    return (raw.get("OPER") or {}).get("OPER") or {}


@dataclass
class ElectraFactory:
    """Injectable set of ``electrasmart`` entry points used by the controller.

    Defaults bind to the real library; tests pass fakes to avoid the network.
    """

    ac_cls: Callable[..., Any] = electra_client.AC
    get_devices: Callable[[str, str], list[dict[str, Any]]] = electra_client.get_devices


class ElectraController:
    """Control an Electra account's air conditioners via ``electrasmart``."""

    def __init__(
        self,
        imei: str,
        token: str,
        factory: Optional[ElectraFactory] = None,
        mode_memory: Optional[ModeMemory] = None,
    ) -> None:
        self.imei = imei
        self.token = token
        self._factory = factory or ElectraFactory()
        self._mode_memory: ModeMemory = mode_memory or InMemoryModeMemory()

    # -- helpers ---------------------------------------------------------

    def _make_ac(self, ac_id: str) -> Any:
        """Instantiate an ``AC`` and renew its sid, wrapping failures."""
        try:
            ac = self._factory.ac_cls(self.imei, self.token, ac_id)
            ac.renew_sid()
            return ac
        except ElectraError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalise any library error
            raise ElectraError(
                f"Failed to connect to Electra device {ac_id}: {exc}"
            ) from exc

    def _remember_mode(self, ac_id: str, mode: Optional[str]) -> None:
        """Best-effort: record ``mode`` as the AC's last mode. Never raises."""
        if mode not in RESTORABLE_MODES:
            return
        try:
            self._mode_memory.set(str(ac_id), mode)
        except Exception:  # noqa: BLE001 - memory must not break the command
            logger.warning("Could not remember mode for AC %s", ac_id, exc_info=True)

    def _mode_to_restore(self, ac_id: str, ac: Any) -> str:
        """Pick the mode to power on in, given ``ac``'s freshly fetched status.

        The device's own ``AC_MODE`` wins when it is a real mode: models with an
        on/off flag keep it while off, and any model keeps it while on. Otherwise
        (an off model without the flag reports ``STBY``) fall back to the mode
        memory, then to :data:`DEFAULT_ON_MODE`.
        """
        device_mode = _oper(ac).get("AC_MODE")
        if device_mode in RESTORABLE_MODES:
            return device_mode
        try:
            remembered = self._mode_memory.get(str(ac_id))
        except Exception:  # noqa: BLE001 - memory must not break the command
            logger.warning("Could not recall mode for AC %s", ac_id, exc_info=True)
            remembered = None
        if remembered in RESTORABLE_MODES:
            return remembered
        return DEFAULT_ON_MODE

    # -- read ------------------------------------------------------------

    def list_devices(self) -> list[dict[str, Any]]:
        """Return ``[{'id': ..., 'name': ...}, ...]`` for the account."""
        try:
            devices = self._factory.get_devices(self.imei, self.token)
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(f"Failed to list Electra devices: {exc}") from exc
        return [
            {"id": str(d.get("id")), "name": d.get("name") or f"AC {d.get('id')}"}
            for d in devices
        ]

    def get_state(self, ac_id: str) -> dict[str, Any]:
        """Fetch and normalise the current state of a single AC."""
        ac = self._make_ac(ac_id)
        try:
            ac.update_status()
            status = ac.status
            target = status.spt
            current = status.current_temp
            return {
                "is_on": bool(status.is_on),
                "mode": status.ac_mode,
                "fan_speed": status.fan_speed,
                "target_temp": int(target) if target is not None else None,
                "current_temp": int(current) if current is not None else None,
            }
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to read state for Electra device {ac_id}: {exc}"
            ) from exc

    # -- write -----------------------------------------------------------

    def turn_on(self, ac_id: str, mode: Optional[str] = None) -> None:
        """Power the AC on.

        With no ``mode``, resume the last mode the AC was in (see
        :meth:`_mode_to_restore`). Setpoint and fan speed are untouched:
        ``modify_oper`` resends the device's current settings.
        """
        ac = self._make_ac(ac_id)
        try:
            if mode is None:
                ac.update_status()
                mode = self._mode_to_restore(ac_id, ac)
            ac.modify_oper(ac_mode=mode)
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to turn on Electra device {ac_id}: {exc}"
            ) from exc
        self._remember_mode(ac_id, mode)

    def turn_off(self, ac_id: str) -> None:
        """Power the AC off, remembering the mode it was running in."""
        ac = self._make_ac(ac_id)
        try:
            ac.update_status()
            running_mode = ac.status.ac_mode  # "STBY" if already off
            ac.turn_off()
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to turn off Electra device {ac_id}: {exc}"
            ) from exc
        self._remember_mode(ac_id, running_mode)

    def set_temperature(self, ac_id: str, celsius: int) -> None:
        ac = self._make_ac(ac_id)
        try:
            ac.modify_oper(temperature=int(celsius))
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to set temperature on Electra device {ac_id}: {exc}"
            ) from exc

    def set_mode(self, ac_id: str, electra_mode: str) -> None:
        ac = self._make_ac(ac_id)
        try:
            ac.modify_oper(ac_mode=electra_mode)
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to set mode on Electra device {ac_id}: {exc}"
            ) from exc
        self._remember_mode(ac_id, electra_mode)

    def set_fan(self, ac_id: str, fan_speed: str) -> None:
        ac = self._make_ac(ac_id)
        try:
            ac.modify_oper(fan_speed=fan_speed)
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to set fan speed on Electra device {ac_id}: {exc}"
            ) from exc
