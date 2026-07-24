# Electra → Alexa Smart Home Skill

Control **Electra Smart** Wi-Fi air conditioners (the models that talk to
`app.ecpiot.co.il`) with Alexa: "Alexa, turn on the bedroom AC", "Alexa, set the
bedroom AC to 22".

This is a **personal, single-user** Smart Home skill. It is built on the
maintained [`electrasmart`](https://pypi.org/project/electrasmart/) PyPI library,
which already implements the Electra cloud API and a clean SMS-OTP token flow —
so there is **no reverse-engineering, no Android emulator, no mitmproxy**. Getting
a token is just "enter your phone number, type the 4-digit SMS code".

See `SPEC.md` for the full architecture (API envelope, handler contract, Alexa
interface mapping).

## Architecture

```
  "Alexa, turn on the bedroom AC"
            │
            ▼
   ┌─────────────────┐   Smart Home directive (JSON)   ┌──────────────────────┐
   │  Alexa cloud    │ ──────────────────────────────▶ │  AWS Lambda          │
   │ (Smart Home)    │ ◀────────────────────────────── │  electra_alexa       │
   └─────────────────┘        Alexa response            │  .handler            │
                                                        └──────────┬───────────┘
                                                                   │ imei + token
                                        ┌──────────────────────────┤ from SSM
                                        ▼                          ▼
                              ┌───────────────────┐     ┌────────────────────┐
                              │ SSM Parameter     │     │ electrasmart client│
                              │ Store             │     │ (bundled dep)      │
                              │ /electra-alexa/*  │     └─────────┬──────────┘
                              └───────────────────┘               │ HTTPS
                                                                  ▼
                                                    ┌──────────────────────────┐
                                                    │ app.ecpiot.co.il          │
                                                    │ (Electra cloud)           │
                                                    └─────────────┬─────────────┘
                                                                  ▼
                                                         Your AC unit(s)
```

## Deployment status

The skill is **live and in use**. The stack **`electra-alexa-skill`** is
**DEPLOYED** to **us-east-1** (AWS account `<AWS_ACCOUNT_ID>`).

- **Lambda ARN** (the Alexa skill **Default endpoint**):
  `arn:aws:lambda:us-east-1:<AWS_ACCOUNT_ID>:function:electra-alexa-skill-ElectraAlexaFunction`
- **Alexa skill** created (Smart Home, en-US) and **account-linked** via Login
  with Amazon; the Lambda invoke permission is scoped to the skill id.
- **SSM state:** `imei` + `token` set (SecureString); `devices` holds the four
  real units (`Study AC`, `Kids Room AC`, `Living Room AC`, `Bedroom AC`).
- **Verified end-to-end:** real voice commands work; Discovery returns the four
  ACs plus the `All ACs` group.

To redeploy after code changes:

```bash
cd infra && sam build && sam deploy --parameter-overrides AlexaSkillId=<your-skill-id>
```

## What runs where

| Component | Location | Purpose |
| --- | --- | --- |
| `electra_alexa.handler` | AWS Lambda (python3.11) | Maps Alexa directives ↔ Electra ops |
| `electrasmart` | Bundled into the Lambda | Electra cloud API client |
| `imei`, `token` | SSM SecureString `/electra-alexa/{imei,token}` | Electra credentials |
| `devices` | SSM String `/electra-alexa/devices` | ac_id → {name, min/max temp} map |
| Skill manifest + LWA linking | Amazon Developer Console | Voice model + account link |
| Token OTP flow | Your phone + `scripts/get_token.py` | One-time credential bootstrap |

## Prerequisites

- **AWS account** with credentials already configured locally (`aws sts
  get-caller-identity` works). Deploys go to **us-east-1**.
- **AWS SAM CLI** and **Python 3.11** installed (`sam --version`).
- **Amazon Developer account** (for the Alexa skill + Login with Amazon).
- The **phone number registered to the Electra app** (to receive the SMS OTP).
- [`uv`](https://docs.astral.sh/uv/) for running the token script.

> Throughout this repo, `<AWS_ACCOUNT_ID>` is a placeholder — substitute your own
> account id (`aws sts get-caller-identity --query Account --output text`) in
> `alexa-skill/skill.json`'s endpoint ARN before creating the skill.

## Step by step

### (a) Deploy the Lambda + IAM role + SSM devices param

```bash
cd infra
sam build
sam deploy            # non-interactive; uses samconfig.toml defaults
```

`samconfig.toml` pins stack `electra-alexa-skill`, region `us-east-1`,
`CAPABILITY_IAM`, `resolve_s3`. Copy the **`FunctionArn`** output — you paste it
into the Alexa skill later. The stack is **already deployed** (see
[Deployment status](#deployment-status)); these steps remain valid for redeploys.

> The build uses SAM's **standard Python builder**: `CodeUri: ../src`, so SAM's
> python3.11 PythonPipBuilder installs the deps from `src/requirements.txt`
> (`electrasmart`) alongside the `electra_alexa` package into the bundle, and
> `Handler: electra_alexa.handler.lambda_handler` imports cleanly. See
> "CodeUri / build approach" below.

### (b) Get the Electra token (needs an SMS to your phone)

```bash
# from the repo root
uv run scripts/get_token.py <your-phone-number> --save-ssm
```

This runs the OTP flow: it sends a `SEND_OTP`, you type the 4-digit SMS code, and
it prints (and with `--save-ssm`, writes) the `imei` and `token` to SSM as
SecureString parameters `/electra-alexa/imei` and `/electra-alexa/token`.

> These SecureString params are **not** created by CloudFormation on purpose —
> secrets should not live in template/state. The token script pushes them.

### (c) Push / verify the SSM params

```bash
aws ssm get-parameter --name /electra-alexa/imei  --with-decryption --region us-east-1 --query 'Parameter.Value' --output text
aws ssm get-parameter --name /electra-alexa/token --with-decryption --region us-east-1 --query 'Parameter.Value' --output text
aws ssm get-parameter --name /electra-alexa/devices --region us-east-1 --query 'Parameter.Value' --output text
```

`devices` starts as `{}` (created by the stack). Leave it `{}` to auto-discover
live, or populate it, e.g.:

```bash
aws ssm put-parameter --name /electra-alexa/devices --type String --overwrite \
  --region us-east-1 \
  --value '{"123456":{"name":"Bedroom AC","min_temp":16,"max_temp":30}}'
```

### (d) Create the Alexa skill + account linking

Follow **`alexa-skill/README.md`** (create the Smart Home skill, set the Lambda
ARN as the default endpoint) and **`alexa-skill/account-linking.md`** (Login with
Amazon setup). Optionally set the `AlexaSkillId` stack parameter and redeploy to
scope the Lambda invoke permission to your skill.

### (e) Discover and use

In the Alexa app or by voice: "Alexa, discover devices". Then, for any AC
(`Study AC`, `Kids Room AC`, `Living Room AC`, `Bedroom AC`):

- **Power:** "Alexa, turn on/off the bedroom AC"
- **Set temperature:** "Alexa, set the bedroom AC to 22 degrees"
- **Adjust temperature:** "Alexa, make the bedroom AC warmer / cooler"
- **Mode:** "Alexa, set the bedroom AC to heat / cool / auto"
- **Read temperature:** "Alexa, what's the temperature of the bedroom AC"

**Turn off (or on) every AC at once** via the virtual `All ACs` endpoint:

- "Alexa, turn off all ACs"  → turns off all units
- "Alexa, turn on all ACs"   → turns all on (default COOL mode)

The `All ACs` endpoint is synthetic (`endpointId = ALL_ACS`, power-only). Its
discovery/power/report handling lives in `src/electra_alexa/handler.py`
(`ALL_ACS_ENDPOINT_ID`); a TurnOff/TurnOn fans out to every real device id (from
the SSM `devices` map, or a live `get_devices()` when the map is empty).

> Capabilities exposed today: Power, Thermostat (setpoint + HEAT/COOL/AUTO),
> current-temperature sensor, and the `All ACs` group. Fan speed and FAN/DRY
> modes are not exposed yet (see `SPEC.md`).

## CodeUri / build approach (decision)

The Python package lives in `src/electra_alexa/` and must import as
`electra_alexa` (not `src.electra_alexa`) at the Lambda root.

**Chosen solution: SAM's standard Python builder.**

- `template.yaml` sets `CodeUri: ../src` with
  `Handler: electra_alexa.handler.lambda_handler` and **no** `Metadata.BuildMethod`.
- `sam build` runs the python3.11 `PythonPipBuilder`: it installs the deps from
  `src/requirements.txt` (`electrasmart` → `requests`) alongside the
  `electra_alexa` package into the bundle, so both the package and its deps sit
  at the bundle root and the handler imports cleanly. (`boto3` is provided by the
  Lambda runtime and is deliberately kept out of `requirements.txt`.)

Rejected: a makefile custom build (`Metadata.BuildMethod: makefile` with
`CodeUri: .`). It failed at deploy time because SAM copies the `CodeUri` dir into
a temp build dir and runs `make` there, so the target's `$(CURDIR)/../src` no
longer resolved.

## Security

- **Keep this repository PRIVATE.** It contains your AWS account id, Lambda ARN,
  Alexa skill id and LWA client id. These are identifiers (not secrets), but
  there is no reason to publish them.
- Electra `token`/`imei` live **only** in SSM SecureString (KMS-encrypted). They
  are never committed to git and never placed in the CloudFormation template.
- The **LWA client secret** lives only in `alexa-skill/account-linking.json`,
  which is **git-ignored**. The repo tracks
  `alexa-skill/account-linking.json.example` (placeholders) instead — copy it to
  `account-linking.json` and fill in your client id/secret locally.
- The Lambda role is least-privilege: SSM get/put scoped to
  `parameter/electra-alexa/*` and `kms:Decrypt` restricted to the SSM service.
- Git-ignored so they never reach the repo: `.venv/`, `.aws-sam/`, `*.token`,
  `alexa-skill/account-linking.json`, `.skill_id`, `.claude_session`.

## Troubleshooting

- **Device not discovered.** Check the token is in SSM (`get-parameter
  --with-decryption`). If `devices` is `{}`, the handler does a live
  `get_devices()` — an empty/failed result means the token is missing or expired.
  Re-run discovery after fixing SSM. Check CloudWatch logs for the function.
- **`ENDPOINT_UNREACHABLE`.** The Lambda could not reach `app.ecpiot.co.il` or the
  Electra call failed. Usually a bad/expired token or a transient cloud error.
  Verify the token, then retry. Inspect CloudWatch logs (`/aws/lambda/electra-alexa-skill-ElectraAlexaFunction`).
- **Token expired / auth errors.** Re-run `uv run scripts/get_token.py <phone>
  --save-ssm` to mint and store a fresh token.
- **Alexa can't invoke the Lambda.** Ensure the Alexa Smart Home trigger permission
  exists (created by the stack) and, if you set `AlexaSkillId`, that it matches the
  real skill id.
- **Account linking redirect error.** The LWA Security Profile's Allowed Return
  URLs must exactly match the skill's Alexa Redirect URLs — see
  `alexa-skill/account-linking.md`.

## Layout

```
infra/          SAM template + samconfig
alexa-skill/    Smart Home manifest (skill.json), account-linking docs,
                account-linking.json.example (copy to account-linking.json locally)
src/            electra_alexa package (app code)
src/requirements.txt  runtime deps bundled into the Lambda (electrasmart)
scripts/        get_token.py (OTP bootstrap), create_skill.sh (ASK CLI skill creation)
tests/          unit tests
SPEC.md         architecture spec (authoritative)
HANDOFF.md      Hebrew setup/handoff notes
```
