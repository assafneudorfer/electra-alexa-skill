#!/usr/bin/env python3
"""Interactive Electra SMS-OTP token acquisition.

Usage:
    uv run scripts/get_token.py <phone> [--save-ssm]

    <phone>       10-digit phone number registered with the Electra account
                  (e.g. 0524001234).
    --save-ssm    After authenticating, store imei+token in AWS SSM under
                  /electra-alexa/ and optionally save a starter device map.

NOTE: This flow sends a real SMS one-time-password to the phone number you
provide. You must have that phone in hand to read the code and type it in.
It cannot be automated.
"""

from __future__ import annotations

import argparse
import re
import sys

from electrasmart.client import get_devices, get_otp_token, send_otp_request

# Allow running as a plain script (`python scripts/get_token.py`) by making the
# package importable from the src/ layout without installation.
try:
    from electra_alexa import config
except ModuleNotFoundError:  # pragma: no cover - convenience for direct runs
    import os

    sys.path.insert(
        0, os.path.join(os.path.dirname(__file__), "..", "src")
    )
    from electra_alexa import config


PHONE_RE = re.compile(r"^[0-9]{10}$")
OTP_RE = re.compile(r"^[0-9]{4}$")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Acquire an Electra imei/token via SMS OTP."
    )
    parser.add_argument(
        "phone",
        help="10-digit phone number registered with Electra (e.g. 0524001234)",
    )
    parser.add_argument(
        "--save-ssm",
        action="store_true",
        help="Store the resulting imei/token in AWS SSM (/electra-alexa/).",
    )
    args = parser.parse_args(argv)

    if not PHONE_RE.match(args.phone):
        parser.error(f"phone number {args.phone!r} must be exactly 10 digits")

    print(f"Sending an OTP SMS to {args.phone} ...")
    print("(You need this phone in hand to read the SMS code.)")
    imei = send_otp_request(args.phone)

    otp = input(f"Enter the OTP code received at {args.phone}: ").strip()
    if not OTP_RE.match(otp):
        print(f"OTP code {otp!r} is invalid (expected 4 digits).", file=sys.stderr)
        return 1

    imei, token = get_otp_token(imei, args.phone, otp)

    print()
    print("Authentication successful. Electra credentials:")
    print(f"  imei:  {imei}")
    print(f"  token: {token}")
    print()

    if args.save_ssm:
        config.save_credentials(imei, token)
        print("Saved imei/token to SSM under /electra-alexa/.")
        _maybe_save_device_map(imei, token)

    return 0


def _maybe_save_device_map(imei: str, token: str) -> None:
    """Fetch devices and, on confirmation, save a starter device map to SSM."""
    try:
        devices = get_devices(imei, token)
    except Exception as exc:  # noqa: BLE001 - best-effort convenience step
        print(f"Could not fetch devices ({exc}); skipping device map.")
        return

    print("\nDiscovered devices:")
    device_map: dict[str, dict[str, object]] = {}
    for device in devices:
        ac_id = str(device.get("id"))
        name = device.get("name") or f"AC {ac_id}"
        print(f"  {ac_id}: {name}")
        device_map[ac_id] = {"name": name, "min_temp": 16, "max_temp": 30}

    answer = input(
        "\nSave this as the starter device map in SSM? [y/N]: "
    ).strip().lower()
    if answer in ("y", "yes"):
        config.save_device_map(device_map)
        print("Saved device map to /electra-alexa/devices.")
    else:
        print("Skipped saving device map.")


if __name__ == "__main__":
    raise SystemExit(main())
