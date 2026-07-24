"""Thin, network-isolated wrapper around the ``electrasmart`` library.

``ElectraController`` is the single place that performs Electra cloud I/O. Every
public method wraps the underlying library calls and raises a clean
:class:`ElectraError` on any failure, so the Alexa handler never has to reason
about ``requests`` exceptions, assertion errors, or ``RenewSidAndRetryException``.

The library entry points (the ``AC`` class and ``get_devices``) are injected via
a factory so unit tests can supply fakes without any network access.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

import electrasmart.client as electra_client


class ElectraError(Exception):
    """Raised for any failure talking to the Electra cloud service."""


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
    ) -> None:
        self.imei = imei
        self.token = token
        self._factory = factory or ElectraFactory()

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

    def turn_on(self, ac_id: str, mode: str = "COOL") -> None:
        ac = self._make_ac(ac_id)
        try:
            ac.modify_oper(ac_mode=mode)
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to turn on Electra device {ac_id}: {exc}"
            ) from exc

    def turn_off(self, ac_id: str) -> None:
        ac = self._make_ac(ac_id)
        try:
            ac.turn_off()
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to turn off Electra device {ac_id}: {exc}"
            ) from exc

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

    def set_fan(self, ac_id: str, fan_speed: str) -> None:
        ac = self._make_ac(ac_id)
        try:
            ac.modify_oper(fan_speed=fan_speed)
        except Exception as exc:  # noqa: BLE001
            raise ElectraError(
                f"Failed to set fan speed on Electra device {ac_id}: {exc}"
            ) from exc
