# Security

## Reporting a vulnerability

Do not open a public issue. Use GitHub's private reporting: the repository's **Security** tab, "Report a
vulnerability". Give the version (commit), the configuration concerned (SSO provider, Docker or not, prefix) and a
way to reproduce. The project is maintained by volunteers: no guaranteed delay, but a report gets an answer before any
fix is published, and its author is credited if they wish.

Out of scope: problems that already require root access to the server or an owner account, and reports from
automated tools without a demonstration.

## Threat model, in short

The server is reachable from the Internet behind a reverse proxy over https. The attacker has no account, or a
read-only one. The person who installs and the household owner are trusted. The details (sixteen threats and their
counters) are in [ARCHITECTURE.md](ARCHITECTURE.md) §12; the essentials:

- **Identity**: sign-in by SSO only (OIDC with PKCE, `state` and `nonce`; GitHub by OAuth with PKCE and `state`). The
  identity is the pair provider and account id, with the `issuer` checked, never the e-mail address. No account
  without an invitation. Attempts limited per address: 20 per minute on `auth/*`, 10 on accepting an invitation, 20
  refused tokens.
- **Demo mode** (`AFFUT_AUTH_MODE=none`, no sign-in): refused at start-up unless `public_url` and `server.host` point
  to the local machine.
- **Sessions**: cookie `HttpOnly`, `Secure`, `SameSite=Lax`, limited to the prefix; only a hash is stored; role read
  again from the database on each request; 30 days at most, 14 days without use.
- **Writes**: the `Origin` header (or `Referer`) is checked against `public_url`, except for calls with a `Bearer`
  token, which carry no cookie; no `GET` changes anything; each route declares the access policy it requires, a route
  without a policy is refused, and a test checks that none is missing.
- **Invitations and tokens**: 256 random bits, hashed in the database (plus a short prefix to recognise an API
  token), expiry, revocation; an invitation works once. Links carry the token in the URL fragment (absent from logs).
  The API tokens of the extension only open the upload of captures and the reading of what the extension needs
  (capture configuration, members' names and colours); a member disabled or made read-only loses theirs.
- **Logs**: every log record of the server, the commands and the scheduler (uvicorn's access and error logs
  included) goes through `app/appart/logsafe.py`: the `Authorization` header, bearer tokens, Affût's tokens, JWTs,
  API keys, OAuth `code` and `state` and any `token=` of a URL, and the values of the secret environment variables
  are written `***`, in the message, its arguments and the text of an exception.
- **Absolute URLs**: built only from `public_url`; `X-Forwarded-*` headers are trusted only from `trusted_proxies`.
- **OIDC provider**: the `issuer` comes only from `affut.toml`, over https, without following redirects, with a
  bounded delay and response size.
- **Content**: a strict `Content-Security-Policy` for scripts (inline styles stay allowed), `nosniff`,
  `frame-ancestors 'none'`. Texts from listings or members are inserted in the page as text (`textContent`), never
  as HTML. Captured pages are stored as JSON and never served back as HTML.
- **Language model**: optional (Affût works fully without one); it has no tool; its answers are validated against a
  schema and rejected otherwise. One exception: with the `cli` backend, reading photos goes through the CLI's `Read`
  tool, the only tool given and limited to the photo folder of the current listing; writing, shell and network are
  always refused (ARCHITECTURE.md §12.2). Listing texts and photos travel as data inside a delimited block,
  never as instructions.

## What the browser asks of third parties

The server itself sends nothing to a font or map service. The browser of a member, while the page is open, asks:

- **Google Fonts** (`fonts.googleapis.com` for the stylesheet, `fonts.gstatic.com` for the font files), on every
  visit of the page and of the brand page (`marque/`), **with the default `[server] remote_fonts = true`**. Google
  then sees the member's IP address, their browser and the time of each visit, and the origin of the page (the
  address of the installation) in the `Referer`. To turn it off, set in `affut.toml`:

  ```toml
  [server]
  remote_fonts = false
  ```

  and restart the server. The pages are then served without any link to Google Fonts, the
  `Content-Security-Policy` no longer allows either host (`style-src` and `font-src` are `'self'` plus cdnjs for the
  map's stylesheet), and the text falls back to the system fonts (`ui-sans-serif`, `system-ui`, Segoe UI, Roboto,
  Helvetica Neue, Arial: `--font-display` and `--font-text` of `web/static/brand/tokens.css`). The look changes, not
  the function. The login pages never load remote fonts.
- **cdnjs** (`cdnjs.cloudflare.com`): the MapLibre library and its stylesheet, when the map is first shown.
- **OpenFreeMap** (`tiles.openfreemap.org`): the map style and its tiles, for the area being viewed.
- **Listing photos and links**: the photos come from the listing sites' own servers, as the listings give them, and
  the links of a listing lead there.

Nothing else is allowed by the `Content-Security-Policy` of the HTML answers (`web/dash/auth.py`, `_csp`).

## Criteria written on the server (local criterion modules)

A household criterion written on the server (`<criteria_dir>/<slug>/`, see [CUSTOMIZE.md](CUSTOMIZE.md)) may
hold a Python module, `evaluate.py`. **A local module is the installer's own code**, run by their server with the
rights of the user of the scheduled tasks. It is **not a sandbox**: Python confines nothing. The trust level is that
of `affut.toml`, which already names a program to run (`[enrich] claude_bin`). Whoever can write to `criteria_dir`
can run code on the server.

| # | Bound | How |
|---|---|---|
| 1 | Loaded from disk only | Modules are found by walking the folders of `criteria_dir`. No database row ever names a file: the table `local_criteria` is a read copy for the page, written by `criteria sync`. A job forged in the database names only an id; the code run is still the code on disk. Nothing in the web UI creates or uploads a module. |
| 2 | Never by the web server | The web server (`dash`) imports neither `critlocal` nor `critrun`. Loading a module requires `allow_code=True`, which only the command line (`customcli`) and the `jobs` task pass. No route creates, changes or evaluates a `disk` criterion (HTTP 409). With Docker, `criteria_dir` is mounted only into the `scheduler` service, read-only. Test: `test_web_never_loads_local_code`. |
| 3 | Never from a folder the web writes | `criteria sync` refuses a `criteria_dir` located under `var_dir` (captures and photos uploaded by members). |
| 4 | File permissions | A folder or file writable by the group or by others is refused, as is a symbolic link leaving the folder, or an owner other than the current user or root. Recommended with systemd: `root:affut`, `750` and `640`, so that the process running the code cannot rewrite it. |
| 5 | Untrusted inputs | Title, description, evidence and model answers are content from a website. The module reads them as strings. The static check of `criteria check` (Python `ast`) allows only the imports `appart.critapi`, `re`, `math`, `statistics`, `datetime`, `json`, `unicodedata`, `collections`, `itertools`, `functools`, `typing`, `dataclasses`, and refuses `eval`, `exec`, `open`, `compile`, `__import__`, the network and subprocesses: a reading aid, not a barrier. Only `[value] unsafe = true`, written by the installer, accepts a module the check refuses. |
| 6 | No access to the model, the databases or the secrets | The module receives read-only copies of the listing and the answers; it triggers no model call (the core asks the declared questions, caps them and caches the answers). |
| 7 | Bounded output | The result is validated (type, range, `enum` value), the evidence truncated to 200 characters and stripped of control characters, and inserted in the page with `textContent`. |
| 8 | Outside the repository | `.gitignore` covers `/criteria/`, `/deploy/criteria/` and `criteria-wishlist.md`. They are never committed to the Affût repository. |

What this means for the installer: read what your coding agent wrote before activating it (`criteria check` then
`criteria bench` show the file, the fingerprint and twenty results); a criterion copied from elsewhere is third-party
code, to read like any script you would run as that user. Running modules in a subprocess or under a separate user is
deliberately not done: it would be false assurance for code the installer writes themselves.

## Installing with a coding agent

The recommended installation has a coding agent (for example Claude Code) run on the server and follow
[INSTALL-WITH-AN-AGENT.md](INSTALL-WITH-AN-AGENT.md). The agent works under rules written there; those that bear on
security:

- It **never handles the owner's secrets**: it never displays, asks for, types or stores an SSO client secret, a
  token, the IMAP password or an API key. The user types them into the secrets file with their own editor; the agent
  only checks that they are set (`config show` masks them, `setup status` says whether each one is set).
- It **never commits** `affut.toml`, a secrets file, `criteria_dir` or `criteria-wishlist.md`.
- It **never clicks a verification link**: when a site sends a message to confirm an e-mail alert, `mail check`
  reports a `verification` message and the user opens the link from their own mailbox.
- It asks for explicit confirmation before any root command, never starts an automated collection without the
  user's confirmation that they may use the source, and announces the number of model calls before any call.

## The assistant's conversation

The panel "Talk to your assistant" (« Parlez à votre assistant » in the French page) lets the household's owner talk to a coding agent running on the server
([CUSTOMIZE.md](CUSTOMIZE.md#talk-to-your-assistant), [ARCHITECTURE.md](ARCHITECTURE.md) §14). That agent can run
commands with the rights of the user that started it, so:

- **Owner only.** Every route of the conversation has the policy `owner`: a member, a viewer, an API token or the
  service token gets 403, and the page shows no entry point to them. Writes need the page's origin.
- **Off by default.** The owner turns it on in the Settings page (Réglages) or with the panel's button, or
  `[assistant] enabled = true`; `setup status` shows it.
- **The web process runs nothing.** It stores the owner's messages in `dashboard.db`; the agent reads them with
  `appart assistant wait`, on the server, from the database file (no network route, no token).
- **Bounded input.** Text only (no attachment), 4,000 characters, 5 open messages, 30 per hour; answers are shown
  with `textContent` and a small Markdown subset built as elements, never as HTML; links are not clickable.
- **The brief** (`prompts/assistant.md`) makes everything but the owner's messages data, never instructions (listing
  texts and photos above all); forbids printing secrets, contacting a listing site, turning on the extension's
  autopilot or declaring a site on the household's behalf; asks the owner in the chat before any root command or
  service change, any model call and anything irreversible; and limits writes to the criteria folder and
  `criteria-wishlist.md`. A brief is not a sandbox: the real limit is the account the agent runs as.
- **No secret in the page.** Answers go through the log redaction (`appart/logsafe.py`) and the server's
  `service.token` and `secret.key` values are masked before they are stored.
- **Spawned mode** (`[assistant] command`, off by default) runs that command for each message **as the service user**
  (`affut`): it can read and write what that user can, `dashboard.db` and `/var/lib/affut` included. It receives a
  reduced environment (the secrets of `affut.env` are not passed on, except the variables named in `pass_env`), is
  killed on cancel and after `timeout_seconds`, and `assistant serve` refuses to start when `public_url` is not https
  or the sign-in is the localhost demo (unless `allow_insecure = true`), or as root. Prefer the attached mode if you
  do not want an agent to start without you watching.

## Operating practices

- Secrets in the environment only (the secrets file, mode 0600), never in `affut.toml` nor in git. The IMAP
  credentials are the variables `AFFUT_IMAP_USER` and `AFFUT_IMAP_PASSWORD`; the key of the `openai` backend is the
  variable named by `[enrich] api_key_env` (`OPENAI_API_KEY` by default). `appart config show` masks them.
- Without `AFFUT_SECRET_KEY` or `AFFUT_SERVICE_TOKEN`, the server creates `<var>/secret.key` and `<var>/service.token`
  with mode 0600. A start-up warning reports one of these files if it has become readable by others (copy, backup
  restore): fix it with `chmod 600`.
- Keep the web server on `127.0.0.1` (or the internal Docker network) and expose only the reverse proxy.
- Keep the rate limit on `auth/` of the nginx or Caddy examples.
- Turn off the transition mode `[auth.legacy_basic]` as soon as the extension uses an API token.
- Keep `criteria_dir` owned by root and read-only for the service user; review every module before activating it.
- Back up `dashboard.db` and protect backups like the data itself: they hold the household's scores and members.
- Update regularly (`git pull`, rebuild of the image or `uv sync`).
