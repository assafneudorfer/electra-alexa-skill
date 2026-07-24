#!/usr/bin/env bash
# Create the Electra Smart Home skill via ASK CLI (SMAPI).
# Prereq: you have run `/usr/local/bin/ask configure` once (browser login to your
# Amazon Developer account). This script uses the full path to ASK CLI because
# `ask` is shell-aliased to web_search on this machine.
set -euo pipefail

ASK="/usr/local/bin/ask"
PROFILE="${ASK_PROFILE:-default}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MANIFEST="$ROOT/alexa-skill/skill.json"

echo "==> Using ASK profile: $PROFILE"
echo "==> Vendor id:"; "$ASK" util resolve-vendor-id -p "$PROFILE" 2>/dev/null || \
  "$ASK" smapi get-skill-credentials --help >/dev/null 2>&1 || true

echo "==> Creating skill from manifest..."
CREATE_OUT="$("$ASK" smapi create-skill-for-vendor --manifest "file://$MANIFEST" -p "$PROFILE")"
echo "$CREATE_OUT"
SKILL_ID="$(printf '%s' "$CREATE_OUT" | python3 -c 'import sys,json; print(json.load(sys.stdin)["skillId"])')"
echo "==> SKILL_ID=$SKILL_ID"
echo "$SKILL_ID" > "$ROOT/.skill_id"

echo "==> Polling build status (Ctrl-C to stop)..."
for i in $(seq 1 30); do
  ST="$("$ASK" smapi get-skill-status --skill-id "$SKILL_ID" -p "$PROFILE" 2>/dev/null || true)"
  SMART="$(printf '%s' "$ST" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d.get("manifest",{}).get("lastUpdateRequest",{}).get("status","?"))' 2>/dev/null || echo '?')"
  echo "   [$i] manifest status: $SMART"
  [ "$SMART" = "SUCCEEDED" ] && break
  [ "$SMART" = "FAILED" ] && { echo "build FAILED"; printf '%s' "$ST"; exit 1; }
  sleep 5
done

echo
echo "==> Skill created: $SKILL_ID"
echo "Next:"
echo "  1) Create a Login with Amazon Security Profile (console) -> get client id + secret."
echo "  2) Fill alexa-skill/account-linking.json, then run:"
echo "     $ASK smapi update-account-linking-info --skill-id $SKILL_ID --stage development \\"
echo "        --account-linking-request file://$ROOT/alexa-skill/account-linking.json -p $PROFILE"
echo "  3) Redeploy SAM to scope the Lambda permission to this skill id:"
echo "     (cd infra && sam deploy --parameter-overrides AlexaSkillId=$SKILL_ID)"
echo "  4) In the Alexa app: enable the skill, Link Account, then 'discover devices'."
