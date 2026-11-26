"""Session cookies of the demo members other than Alice, so the demo web app can be seen as each of them.

In demo mode (AFFUT_AUTH_MODE=none) a visitor without a session acts as the oldest active owner (web/dash/auth.py
`_demo_actor`): Alice. A valid session cookie comes first (auth.resolve), so setting the cookie printed here for
Bruno or Chloé shows the app as that member; deleting it goes back to Alice.

Runs in the environment of web/ (it uses the dashboard's own session code and the demo's var/secret.key):

    cd web && AFFUT_CONFIG=<demo dir>/affut.toml uv run python ../scripts/demo/sessions.py

Prints one line per member: <name> <role> <cookie name>=<cookie value>.
"""
from __future__ import annotations

import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
sys.path.insert(0, str(WEB))

from dash import auth  # noqa: E402

DEMO_MEMBERS = ("m_dembbbbbbb", "m_demccccccc")         # Bruno, Chloé (scripts/make_demo_data.py DEMO_MEMBERS)


def main() -> int:
    conn = auth._db()
    try:
        for mid in DEMO_MEMBERS:
            row = conn.execute("SELECT display_name, role FROM members WHERE id = ?", (mid,)).fetchone()
            if row is None:
                print(f"member {mid} missing: build the demo with scripts/make_demo_data.py", file=sys.stderr)
                return 1
            with conn:
                sid = auth.create_session(conn, mid, "demo", "demo session (scripts/demo/sessions.py)")
            print(f"{row['display_name']} {row['role']} {auth.session_cookie_name()}={auth.session_cookie_value(sid)}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
