# Sign-in with SSO

Affût has no passwords: each member signs in with an account they already have at an identity provider. You create
an "application" at that provider, then declare its identifier in `affut.toml` and its secret in the environment
file.

## Common principle

1. Choose a **key** for the provider: `[a-z][a-z0-9_]`, 24 characters at most (`google`, `microsoft`, `sso`…). It
   appears in the callback URL and in the name of the secret's variable. Do not change it once members have signed
   in: their accounts are tied to that key, and they would have to be invited again.
2. The **callback URL** (redirect URI) to declare at the provider is exactly:

   ```
   <public_url>auth/callback/<key>
   ```

   With `public_url = "https://affut.example.org/"` and the key `google`:
   `https://affut.example.org/auth/callback/google`. Behind a prefix (`https://example.org/affut/`):
   `https://example.org/affut/auth/callback/google`. The command `appart config show` prints, for each provider, the
   `callback_url` value to copy.
3. In `affut.toml`:

   ```toml
   [auth.providers.google]
   preset = "google"                      # google | microsoft | apple | gitlab | github | oidc
   client_id = "…"
   # label = "Google"                     # button text
   ```

4. In the environment file: `AFFUT_AUTH_GOOGLE_CLIENT_SECRET=…` (the key in capitals).
5. Restart the server. The sign-in page shows one button per provider.

Which one to choose: by default, the provider every member of the household already has an account with; when there
is none in common, Google. You can declare several providers; each member uses the one they want. An account joins the household only through an
invitation (or the owner's bootstrap link): declaring a provider gives nobody access.

What Affût reads from the provider: the account's stable identifier (`sub`; the numeric identifier on GitHub), the
display name and the e-mail address. The account is recognised by the provider key and that identifier, never by the
address. The address is stored and visible to the owner and to the member themselves; it is used only for
invitations restricted to an address, and only if the provider declares it verified.

## Google

1. Open the Google Cloud console (console.cloud.google.com), create a project (or pick an existing one).
2. "APIs & Services", "OAuth consent screen" (Google Auth Platform): type **External**, application name, support
   address. Scopes: `openid`, `email`, `profile` (no sensitive scope). While the application is in "testing" mode,
   add the members' addresses as test users, or publish it.
3. "Credentials", "Create credentials", "OAuth client ID", type **Web application**.
4. "Authorized redirect URIs": `https://affut.example.org/auth/callback/google`.
5. Copy the client ID into `client_id` and the client secret into `AFFUT_AUTH_GOOGLE_CLIENT_SECRET`.

```toml
[auth.providers.google]
preset = "google"
client_id = "1234567890-example.apps.googleusercontent.com"
```

## Microsoft (Entra ID, personal and work accounts)

1. Open the Microsoft Entra admin centre (entra.microsoft.com), "App registrations", "New registration".
2. Supported account types: "Accounts in any organizational directory and personal Microsoft accounts" to accept
   both (matches `tenant = "common"`, the default).
3. Redirect URI: platform **Web**, `https://affut.example.org/auth/callback/microsoft`.
4. "Certificates & secrets", "New client secret": copy the **value** (not the secret ID) into
   `AFFUT_AUTH_MICROSOFT_CLIENT_SECRET`. Note its expiry date: it will have to be renewed.
5. The "Application (client) ID" from the Overview page goes into `client_id`.
6. For invitations restricted to an address with a work account: "Token configuration", add the optional claim
   `xms_edov` to the ID token. Without it, the address of a work account is not treated as verified (that of a
   personal account is).

```toml
[auth.providers.microsoft]
preset = "microsoft"
client_id = "00000000-0000-0000-0000-000000000000"
# tenant = "common"        # or "consumers", "organizations", or the identifier of your directory
```

## GitHub

1. On GitHub: Settings, Developer settings, **OAuth Apps**, "New OAuth App" (a GitHub App will not do).
2. Homepage URL: your `public_url`. Authorization callback URL:
   `https://affut.example.org/auth/callback/github` (GitHub accepts only one per application).
3. "Generate a new client secret": copy it into `AFFUT_AUTH_GITHUB_CLIENT_SECRET`; the "Client ID" goes into
   `client_id`.

GitHub is not an OIDC provider: Affût reads the account through the API (`/user`, `/user/emails`), with the scopes
`read:user` and `user:email`. The address kept is the primary, verified one.

```toml
[auth.providers.github]
preset = "github"
client_id = "Iv1.0123456789abcdef"
```

## GitLab (gitlab.com or self-hosted)

1. On GitLab: user preferences, **Applications** (or, for an instance, Admin, Applications).
2. Redirect URI: `https://affut.example.org/auth/callback/gitlab`. Tick "Confidential". Scopes: `openid`, `email`,
   `profile`.
3. "Application ID" into `client_id`, "Secret" into `AFFUT_AUTH_GITLAB_CLIENT_SECRET`.

```toml
[auth.providers.gitlab]
preset = "gitlab"
client_id = "…"
# base_url = "https://gitlab.affut.example.org"   # self-hosted instance (https required)
```

## Apple (untested)

**Untested**: this preset has only been tried against a fake provider in the tests, for lack of an Apple developer
account (a paid one). It follows the public documentation of "Sign in with Apple". Please report what does not work.

1. On developer.apple.com, "Certificates, Identifiers & Profiles": an **App ID** with the "Sign in with Apple"
   capability.
2. A **Services ID**: its identifier (for example `org.example.affut.web`) is the `client_id`. Configure "Sign in
   with Apple": domain `affut.example.org`, Return URL `https://affut.example.org/auth/callback/apple`. Apple requires
   https and refuses `localhost`.
3. A **Key** with "Sign in with Apple": download the `.p8` file (possible only once). Note its Key ID and your Team ID
   (top right of the account).
4. Apple answers with a `POST` form (`response_mode=form_post`): Affût expects this, nothing to set.

```toml
[auth.providers.apple]
preset = "apple"
client_id = "org.example.affut.web"
team_id = "ABCDE12345"
key_id = "FGHIJ67890"
private_key_file = "/etc/affut/apple-signin.p8"   # or the PEM content in AFFUT_AUTH_APPLE_PRIVATE_KEY
```

Apple's client secret is a token signed with that key; Affût builds it itself: there is no
`AFFUT_AUTH_APPLE_CLIENT_SECRET`. Apple gives the name only on the first sign-in and can hide the address
(`privaterelay.appleid.com` relay).

## Self-hosted OIDC provider (Keycloak, Authentik, Authelia, Zitadel, Kanidm…)

Any server that complies with OpenID Connect Discovery will do.

1. Create a **confidential** client (with a secret), "authorization code" flow, PKCE S256 accepted.
2. Redirect URI: `https://affut.example.org/auth/callback/sso` (if the key is `sso`).
3. Scopes: `openid`, `email`, `profile`.
4. Note the **issuer**: the URL at which `<issuer>/.well-known/openid-configuration` answers, and which that document
   itself declares in `issuer`. Examples: Keycloak `https://sso.example.org/realms/<realm>`, Authentik
   `https://sso.example.org/application/o/<slug>/`.

```toml
[auth.providers.sso]
preset = "oidc"
client_id = "affut"
issuer = "https://sso.affut.example.org/realms/household"
label = "SSO du foyer"        # button text, shown as written in the page, whatever its language
# trust_email = true          # if the server does not send email_verified and you trust its addresses
```

Secret: `AFFUT_AUTH_SSO_CLIENT_SECRET`. The issuer must use https (except `allow_http_issuer = true` towards
`localhost`, for trials). Affût follows no redirect to the issuer and accepts only https endpoints.

## Checking

1. `appart config check`: no error.
2. `appart config show`: each provider has its `callback_url` and `client_secret` appears masked (present).
3. Open `<public_url>auth/login`: one button per provider. A sign-in without an invitation must end on the page
   « Ce compte n'est pas invité dans ce foyer » ("This account is not invited to this household"): that is the
   expected behaviour.
