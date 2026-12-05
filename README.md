# Electra → Alexa Smart Home Skill

Control **Electra Smart** Wi-Fi air conditioners (the models that talk to
`app.ecpiot.co.il`) with Alexa:

- "Alexa, turn on the bedroom AC"
- "Alexa, set the bedroom AC to 22 degrees"
- "Alexa, make the bedroom AC warmer / cooler"
- "Alexa, set the bedroom AC to heat / cool / auto"
- "Alexa, what's the temperature of the bedroom AC"
- "Alexa, turn off all ACs" (virtual `All ACs` group endpoint)

This is a **personal, single-user** Smart Home skill: you deploy it to your own
AWS account and create the Alexa skill under your own Amazon Developer account.
It is never published to the Alexa skill store.

It is built on the maintained
[`electrasmart`](https://pypi.org/project/electrasmart/) PyPI library, which
already implements the Electra cloud API and a clean SMS-OTP token flow — so
there is **no reverse-engineering, no Android emulator, no mitmproxy**. Getting
a token is just "enter your phone number, type the 4-digit SMS code".

See `SPEC.md` for the full architecture (API envelope, handler contract, Alexa
interface mapping).

**Cost:** everything used here (Lambda, SSM standard parameters, CloudWatch
logs) fits comfortably in the AWS free tier for personal voice-command volumes —
in practice effectively $0/month. The stack deploys 5 resources: the Lambda, its
IAM role, an Alexa invoke permission, the `/electra-alexa/devices` SSM parameter,
and the Lambda's CloudWatch log group (retention capped at 14 days via the
`LogRetentionInDays` parameter, so logs don't accumulate forever).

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

- An **Electra Smart account** — the Electra app works on your phone and your
  AC units appear in it.
- An **AWS account** with credentials configured locally
  (`aws sts get-caller-identity` works). The default config deploys to
  **us-east-1** (required for English (US) Alexa skills; use eu-west-1 /
  us-west-2 for other locales and adjust `infra/samconfig.toml`).
- **AWS SAM CLI** and **Python 3.11** installed (`sam --version`).
- A free **Amazon Developer account** (for the Alexa skill + Login with
  Amazon) — sign up at <https://developer.amazon.com>, using the **same Amazon
  account your Alexa devices are registered to**.
- The **phone number registered to the Electra app** (to receive the SMS OTP).
- [`uv`](https://docs.astral.sh/uv/) for running the token script.

## Deploying your own skill, step by step

### (a) Deploy the Lambda + IAM role + SSM devices param

```bash
git clone https://github.com/assafneudorfer/electra-alexa-skill.git
cd electra-alexa-skill/infra
sam build
sam deploy            # non-interactive; uses samconfig.toml defaults
```

`samconfig.toml` pins stack `electra-alexa-skill`, region `us-east-1`,
`CAPABILITY_IAM`, `resolve_s3`. Copy the **`FunctionArn`** output — you paste it
into the Alexa skill in step (d).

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
SecureString parameters `/electra-alexa/imei` and `/electra-alexa/token`. It then
offers to save a starter device map (your AC names) to `/electra-alexa/devices`.

> These SecureString params are **not** created by CloudFormation on purpose —
> secrets should not live in template/state. The token script pushes them.

### (c) Verify the SSM params

```bash
aws ssm get-parameter --name /electra-alexa/imei  --with-decryption --region us-east-1 --query 'Parameter.Value' --output text
aws ssm get-parameter --name /electra-alexa/token --with-decryption --region us-east-1 --query 'Parameter.Value' --output text
aws ssm get-parameter --name /electra-alexa/devices --region us-east-1 --query 'Parameter.Value' --output text
```

`devices` starts as `{}` (created by the stack). Leave it `{}` to auto-discover
your units live from the Electra cloud, or populate it to control friendly
names and temperature ranges, e.g.:

```bash
aws ssm put-parameter --name /electra-alexa/devices --type String --overwrite \
  --region us-east-1 \
  --value '{"123456":{"name":"Bedroom AC","min_temp":16,"max_temp":30}}'
```

The keys are Electra `ac_id`s — `scripts/get_token.py` prints them, or run a
live check:

```bash
uv run python -c "from electra_alexa.config import load_credentials; from electra_alexa.electra import ElectraController; i,t=load_credentials(); print(ElectraController(i,t).list_devices())"
```

### (d) Create the Alexa skill + account linking

Follow **`alexa-skill/README.md`**: create a **Smart Home** skill in the
Amazon Developer Console, and set the `FunctionArn` from step (a) as the
**Default endpoint**. Then follow **`alexa-skill/account-linking.md`** to set up
account linking with **Login with Amazon** (required by Alexa even for a
personal skill; the Lambda ignores the linked identity).

Once you have the skill id (`amzn1.ask.skill.xxxx`), lock the Lambda's invoke
permission to it:

```bash
cd infra && sam deploy --parameter-overrides AlexaSkillId=<your-skill-id>
```

### (e) Discover and use

In the Alexa app, enable the skill (More → Skills & Games → Your Skills → Dev),
**Link Account**, then say "Alexa, discover devices". Your ACs appear with the
names from the `devices` map (or their Electra app names). Then:

- **Power:** "Alexa, turn on/off the bedroom AC" (turning on resumes the AC's
  last mode, setpoint and fan speed; see below)
- **Set temperature:** "Alexa, set the bedroom AC to 22 degrees"
- **Adjust temperature:** "Alexa, make the bedroom AC warmer / cooler"
- **Mode:** "Alexa, set the bedroom AC to heat / cool / auto"
- **Read temperature:** "Alexa, what's the temperature of the bedroom AC"

**Power-on resumes the last mode.** Models with an on/off flag keep their mode
in the Electra cloud while off, so it is reused directly. On models without one,
turning off erases the mode, so the skill saves it when it turns the AC off (or
changes its mode) in the SSM parameter `/electra-alexa/last-mode/<ac_id>`. If no
mode is known (e.g. the AC was only ever switched off with the remote), it
falls back to COOL.

**Turn off (or on) every AC at once** via the virtual `All ACs` endpoint:

- "Alexa, turn off all ACs"  → turns off all units
- "Alexa, turn on all ACs"   → turns all on, each in its last mode

The `All ACs` endpoint is synthetic (`endpointId = ALL_ACS`, power-only). Its
discovery/power/report handling lives in `src/electra_alexa/handler.py`
(`ALL_ACS_ENDPOINT_ID`); a TurnOff/TurnOn fans out to every real device id (from
the SSM `devices` map, or a live `get_devices()` when the map is empty).

> Capabilities exposed today: Power, Thermostat (setpoint + HEAT/COOL/AUTO),
> current-temperature sensor, and the `All ACs` group. Fan speed and FAN/DRY
> modes are not exposed yet (see `SPEC.md`).

## Redeploying after code changes

```bash
cd infra && sam build && sam deploy --parameter-overrides AlexaSkillId=<your-skill-id>
```

## Development

```bash
uv sync          # install dev deps
uv run pytest    # unit tests — no AWS, no network (electrasmart and SSM mocked)
```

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

- Electra `token`/`imei` live **only** in SSM SecureString (KMS-encrypted). They
  are never committed to git and never placed in the CloudFormation template.
- The **LWA client secret** lives only in `alexa-skill/account-linking.json`,
  which is **git-ignored**. The repo tracks
  `alexa-skill/account-linking.json.example` (placeholders) instead — copy it to
  `account-linking.json` and fill in your client id/secret locally.
- The Lambda role is least-privilege: SSM get/put scoped to
  `parameter/electra-alexa/*` and `kms:Decrypt` restricted to the SSM service.
- Set the `AlexaSkillId` stack parameter (step d) so only **your** skill can
  invoke the Lambda.
- If you fork this repo, don't commit your AWS account id, Lambda ARN, skill id
  or LWA client id. They are identifiers rather than secrets, but there is no
  reason to publish them. Git-ignored so they never reach the repo: `.venv/`,
  `.aws-sam/`, `*.token`, `alexa-skill/account-linking.json`, `.skill_id`.

## Troubleshooting

- **Device not discovered.** Check the token is in SSM (`get-parameter
  --with-decryption`). If `devices` is `{}`, the handler does a live
  `get_devices()` — an empty/failed result means the token is missing or expired.
  Re-run discovery after fixing SSM. Check CloudWatch logs for the function.
- **`ENDPOINT_UNREACHABLE`.** The Lambda could not reach `app.ecpiot.co.il` or the
  Electra call failed. Usually a bad/expired token or a transient cloud error.
  Verify the token, then retry. Inspect CloudWatch logs
  (`/aws/lambda/electra-alexa-skill-ElectraAlexaFunction`).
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
```

## License

MIT — see `LICENSE`. Not affiliated with Electra Consumer Products or Amazon.
