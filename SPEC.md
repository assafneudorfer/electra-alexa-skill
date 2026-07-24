# Electra → Alexa Smart Home Skill — Architecture Spec

Personal-use Alexa Smart Home skill to control Electra Smart air conditioners
(the Wi-Fi models that talk to `app.ecpiot.co.il`).

## 0. Key decision: no reverse-engineering needed

The referenced blog reverse-engineers the app with an Android emulator + mitmproxy to
extract a token. **We do not need any of that.** The maintained `electrasmart` PyPI
library implements the same cloud API, including a clean SMS-OTP token flow. Token
acquisition = "enter your phone number, type the 4-digit SMS code". That is the whole
job. We build on `electrasmart` rather than re-deriving the protocol.

## 1. Electra cloud API (authoritative, from `electrasmart` client)

- Endpoint: `POST https://app.ecpiot.co.il/mobile/mobilecommand`
- Envelope: `{pvdid:1, id:<rand>, sid:<sid|null>, cmd:<CMD>, data:{...}}`
- Auth model: `imei` (random device id) + `token` (long-lived) → exchanged for a
  short-lived `sid` (renew every ~60s / on failure).

Token flow (library functions, module `electrasmart.client`):
- `send_otp_request(phone) -> imei`  — sends `SEND_OTP`; returns a generated imei.
- `get_otp_token(imei, phone, otp) -> (imei, token)` — sends `CHECK_OTP`; returns token.

Device ops:
- `get_devices(imei, token) -> [ {id, name, ...}, ... ]`
- `AC(imei, token, ac_id)`:
  - `.renew_sid()`, `.update_status()`
  - `.status` → `DeviceStatusAccessor`: `.is_on` (bool), `.ac_mode` (STBY/COOL/HEAT/FAN/DRY/AUTO),
    `.fan_speed` (LOW/MED/HIGH/AUTO/OFF), `.spt` (target setpoint °C), `.current_temp` (°C or None)
  - `.modify_oper(ac_mode=?, fan_speed=?, temperature=?)` — set desired state
  - `.turn_off()`
- Modes: `STBY, COOL, HEAT, FAN, DRY, AUTO`. Fan: `LOW, MED, HIGH, AUTO`.
- Turning on = call `modify_oper(ac_mode=<mode>)` (library sets TURN_ON_OFF/AC_MODE per model).
  Turning off = `turn_off()`.

## 2. Alexa skill type

**Smart Home Skill** (not custom) — gives native phrasing:
"Alexa, turn on the bedroom AC", "Alexa, set the bedroom AC to 22".

Interfaces implemented in the discovery response per AC endpoint:
- `Alexa.PowerController` — TurnOn / TurnOff
- `Alexa.ThermostatController` — SetTargetTemperature, AdjustTargetTemperature,
  SetThermostatMode; properties `targetSetpoint`, `thermostatMode`.
  - supportedModes: HEAT, COOL, AUTO, ECO(off→map to custom?), plus OFF handled by PowerController.
  - Map Alexa modes ↔ Electra: HEAT↔HEAT, COOL↔COOL, AUTO↔AUTO. FAN/DRY have no
    standard Alexa thermostat mode → expose via `Alexa.ModeController` instances
    (instance `AC.Mode` with FAN/DRY/COOL/HEAT/AUTO) AND `Alexa.RangeController` for fan speed.
    For v1 keep it focused: PowerController + ThermostatController (setpoint + HEAT/COOL/AUTO)
    + TemperatureSensor. Fan speed + FAN/DRY modes = ModeController/RangeController, additive.
- `Alexa.TemperatureSensor` — reports `temperature` (current_temp) in CELSIUS.
- `Alexa.EndpointHealth` — connectivity.
- `Alexa` (ReportState) — always.

Account linking: **Login with Amazon (LWA)**. Alexa supports it natively; no custom
OAuth server. The Lambda ignores the caller identity (single-user personal skill) and
uses the stored Electra credentials. Directives still carry a bearer token we don't need.

## 3. Config storage — AWS SSM Parameter Store

Prefix `/electra-alexa/`:
- `/electra-alexa/imei`  (SecureString)
- `/electra-alexa/token` (SecureString)
- `/electra-alexa/devices` (String, JSON): map of Electra `ac_id` → metadata
  ```json
  { "123456": { "name": "Bedroom AC", "min_temp": 16, "max_temp": 30 } }
  ```
  If `devices` is empty/missing, handler falls back to `get_devices()` live and uses each
  device's own `name`/`id` with default 16–30 range.

Chosen over Secrets Manager: SSM SecureString is free-tier, same security via KMS.

## 4. Lambda handler contract

- Entry: `electra_alexa.handler.lambda_handler(event, context)`
- Reads config once per cold start (module-level cache), refresh on demand.
- Dispatch on `event.directive.header.namespace` + `.name`:
  - `Alexa.Discovery` / `Discover` → build endpoints from device map.
  - `Alexa.PowerController` / `TurnOn|TurnOff`
  - `Alexa.ThermostatController` / `SetTargetTemperature|AdjustTargetTemperature|SetThermostatMode`
  - `Alexa` / `ReportState`
- Each control response includes a proper Alexa event + `context.properties` state report
  (targetSetpoint, thermostatMode, powerState, temperature, connectivity) with timestamps.
- Errors → `Alexa.ErrorResponse` (e.g. `ENDPOINT_UNREACHABLE`, `INVALID_VALUE`).
- Endpoint IDs = Electra `ac_id` (string). Round-trips back to us in every directive.

Design notes for correctness:
- Creating an `AC` requires a status fetch for model detection; wrap Electra calls in
  try/except → ENDPOINT_UNREACHABLE. Always `renew_sid()` then `update_status()`.
- Temperature values from Alexa arrive as `{value, scale}`; convert F→C if scale=FAHRENHEIT,
  round to int for Electra `SPT`.
- Keep Electra network I/O isolated in `electra.py` so `handler.py` is pure Alexa mapping
  and unit-testable with a fake Electra layer.

## 5. Module layout

```
src/electra_alexa/
  __init__.py
  electra.py     # ElectraController: load creds from SSM, wrap electrasmart AC ops
  config.py      # SSM get/put helpers, device-map parsing
  handler.py     # lambda_handler + Alexa directive builders/mappers
scripts/
  get_token.py   # interactive OTP flow → prints imei/token, optional --save-ssm
infra/
  template.yaml  # SAM: Lambda (python3.11) + IAM role (ssm:GetParameter, kms:Decrypt) + SSM params
  requirements.txt  # electrasmart (bundled into the Lambda by sam build)
alexa-skill/
  skill.json     # Smart Home manifest + LWA account-linking placeholders
tests/
  test_handler.py  # Discovery, TurnOn/Off, SetTargetTemperature, ReportState — Electra mocked
  test_electra.py  # credential load + op mapping — electrasmart mocked
  conftest.py
```

## 6. Testing

- Unit tests mock `electrasmart` and `boto3` SSM (moto or monkeypatch). No network, no AWS.
- Verify: discovery lists endpoints with correct capabilities; TurnOn calls
  `modify_oper`/`turn_off`; SetTargetTemperature maps value→SPT and returns a valid
  Alexa response envelope; ReportState returns context.properties.
- Fable then runs a synthetic Discovery + ReportState directive against the **deployed**
  Lambda to confirm wiring (will surface a graceful error until real token is in SSM).

## 7. What Fable can do autonomously vs user-only

Autonomous (Fable): all code, SAM deploy of Lambda+role+SSM to the user's AWS
(authenticated, us-east-1), unit tests, synthetic directive smoke test.

User-only (documented in handoff):
1. Run `scripts/get_token.py <phone>` and type the SMS OTP (needs the user's phone).
2. Push token/imei to SSM (script offers `--save-ssm`).
3. Create the Smart Home skill in the Amazon Developer Console, set the Lambda ARN as the
   default endpoint, configure LWA account linking, and link the account on the Alexa app.
   (Requires an Amazon Developer account + interactive login — cannot be scripted headless.)
