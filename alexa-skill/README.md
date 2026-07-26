# Alexa Smart Home Skill

This folder holds the Alexa skill artifacts:

- `skill.json` — the Smart Home skill **manifest** (ASK v2 `manifest` schema).
  It declares a `SMART_HOME` skill whose endpoint is your Lambda ARN.
- `account-linking.md` — Login with Amazon (LWA) account-linking setup, done in
  the console (not in the manifest).

The skill is **personal**: it stays in the **Development** stage under your own
Amazon Developer account and is never submitted for certification or published
to the Alexa skill store. You enable and use it from the same Amazon account
(via the "Dev" section of Skills & Games in the Alexa app).

## Before you start

Deploy the Lambda first (see the repo root `README.md`) and copy the
`FunctionArn` stack output — you paste it as the skill endpoint below.

## Option A — Amazon Developer Console (manual, recommended)

Checklist:

- [ ] Go to <https://developer.amazon.com/alexa/console/ask> -> **Create Skill**.
- [ ] Name `Electra AC`, default language **English (US)**.
- [ ] Model: choose **Smart Home**. Hosting: **Provision your own**.
- [ ] Create the skill.
- [ ] In the **Smart Home** section, set the **Default endpoint** to your Lambda
      ARN (the `FunctionArn` output, e.g.
      `arn:aws:lambda:us-east-1:<ACCOUNT_ID>:function:electra-alexa-skill-ElectraAlexaFunction`).
- [ ] Copy the **Your Skill ID** value (`amzn1.ask.skill.xxxx`). Optionally set it
      as the `AlexaSkillId` parameter and redeploy the stack to lock down the
      Lambda invoke permission.
- [ ] Configure **Account Linking** with LWA — follow `account-linking.md`.
- [ ] In the **Alexa app**, enable the skill and **Link Account**.
- [ ] Say "Alexa, discover devices" (or use the app's Add Device -> discover).
- [ ] Try "Alexa, turn on the bedroom AC".

## Option B — ASK CLI

If you use the [ASK CLI](https://developer.amazon.com/en-US/docs/alexa/smapi/quick-start-alexa-skills-kit-command-line-interface.html):

```bash
# One-time
ask configure

# In skill.json, replace <AWS_ACCOUNT_ID> in the endpoint URIs with your AWS account id
# (or the full FunctionArn from the deploy output), then:
ask smapi create-skill-for-vendor --manifest "file://skill.json"
```

Account linking still has to be configured via the console form or a SMAPI
`update-account-linking-info` call (see `account-linking.md` for the values).

## Editing the endpoint

`skill.json` ships with a placeholder account id:

```
arn:aws:lambda:us-east-1:<AWS_ACCOUNT_ID>:function:electra-alexa-skill-ElectraAlexaFunction
```

Replace `<AWS_ACCOUNT_ID>` with your 12-digit AWS account id (both occurrences), or
just paste the `FunctionArn` output directly when using the console.
