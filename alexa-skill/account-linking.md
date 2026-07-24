# Account Linking — Login with Amazon (LWA)

A Smart Home skill **must** have account linking enabled, even for a personal
single-user skill. We use **Login with Amazon (LWA)** as the OAuth 2.0 provider,
so there is no custom OAuth server to run. The Lambda ignores the caller
identity and uses the Electra credentials stored in SSM — LWA linking exists only
to satisfy Alexa's requirement and to let you enable the skill in the Alexa app.

Account linking is configured in the Amazon Developer Console UI, **not** in
`skill.json` (the manifest schema for smart-home LWA linking is entered through
the console form). The values you need are below.

## 1. Create a Login with Amazon Security Profile

1. Go to <https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html>
   (Developer Console -> Login with Amazon).
2. Create a new **Security Profile**:
   - Name: `Electra AC Skill`
   - Description: anything
   - Consent Privacy Notice URL: any valid URL (e.g. your privacy page)
3. After creating it, open **Web Settings** and note:
   - **Client ID** (`amzn1.application-oa2-client.xxxx`)
   - **Client Secret**

## 2. Configure Account Linking on the skill

In the Alexa skill (Developer Console -> your skill -> **Account Linking**), fill in:

| Field | Value |
| --- | --- |
| Auth Code Grant | Selected (authorization code grant) |
| Authorization URI | `https://www.amazon.com/ap/oa` |
| Access Token URI | `https://api.amazon.com/auth/o2/token` |
| Client ID | (from the LWA Security Profile) |
| Client Secret | (from the LWA Security Profile) |
| Client Authentication Scheme | HTTP Basic (default) |
| Scope | `profile` |
| Domain List | (leave empty) |
| Default Access Token Expiration | (leave empty) |

Save. The console will display one or more **Alexa Redirect URLs** (e.g.
`https://layla.amazon.com/api/skill/link/xxxx`,
`https://pitangui.amazon.com/api/skill/link/xxxx`,
`https://alexa.amazon.co.jp/api/skill/link/xxxx`).

## 3. Allow the redirect URLs back in the Security Profile

Return to the LWA Security Profile -> **Web Settings** -> **Allowed Return URLs**
and add every Alexa Redirect URL shown in step 2. Save.

## 4. Link the account

In the **Alexa app** on your phone: More -> Skills & Games -> Your Skills ->
Dev -> **Electra AC** -> **Enable / Settings** -> **Link Account**. Sign in with
your Amazon account. After linking, run device discovery.

## Notes

- Scope `profile` is the minimal LWA scope; the Lambda never reads the profile.
- If linking fails with a redirect error, the Allowed Return URLs (step 3) are
  almost always the cause — they must match exactly what the skill console shows.
