#!/usr/bin/env bash
# Build the demo data in a throwaway directory and serve the web app on it, in demo mode, on localhost.
#
#   scripts/run_demo.sh            # port 8800
#   scripts/run_demo.sh 8810       # another port
#
# Environment: DEMO_LISTINGS (default 400), DEMO_SEED (default 2026), DEMO_KIND (rent, the default: a household that
# rents; buy: a household that buys, sale listings), DEMO_DIR (build there and keep it, instead of a temporary directory
# removed on exit). Needs uv; works offline once both environments are installed (app/, web/).
# Stop with Ctrl-C.
set -euo pipefail

PORT="${1:-8800}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1024 || PORT > 65535 )); then
    echo "port expected: a number from 1024 to 65535" >&2; exit 2
fi
if (( PORT == 8767 )); then
    echo "port 8767 is the default port of a real installation: choose another one" >&2; exit 2
fi
if [[ "${DEMO_KIND:-rent}" != rent && "${DEMO_KIND:-rent}" != buy ]]; then
    echo "DEMO_KIND expected: rent or buy" >&2; exit 2
fi
if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
    echo "port $PORT is already in use: scripts/run_demo.sh <port>" >&2; exit 1
fi

if [[ -n "${DEMO_DIR:-}" ]]; then
    OUT="$(mkdir -p "$DEMO_DIR" && cd "$DEMO_DIR" && pwd)"
else
    OUT="$(mktemp -d "${TMPDIR:-/tmp}/affut-demo.XXXXXX")"
    trap 'rm -rf "$OUT"' EXIT
fi

# only the demo's own configuration: no path or secret of another installation from the caller's environment
unset AFFUT_DB APPART_DB AFFUT_DASHBOARD_DB APPART_DASHBOARD_DB AFFUT_DATA_DIR APPART_DATA_DIR AFFUT_ROUTING_DIR \
      APPART_GEO_DIR AFFUT_CAPTURES_DIR APPART_CAPTURES_DIR AFFUT_CAPTURE_CONFIG APPART_CAPTURE_CONFIG \
      AFFUT_CRITERIA_DIR AFFUT_SECRET_KEY AFFUT_SERVICE_TOKEN
export AFFUT_CONFIG="$OUT/affut.toml" AFFUT_AUTH_MODE=none

echo "building the demo data in $OUT ..."
(cd "$REPO/app" && uv run --frozen --quiet python ../scripts/make_demo_data.py --out "$OUT" \
    --listings "${DEMO_LISTINGS:-400}" --seed "${DEMO_SEED:-2026}" --kind "${DEMO_KIND:-rent}" --port "$PORT")

COOKIES="$(cd "$REPO/web" && uv run --frozen --quiet python ../scripts/demo/sessions.py)"

URL="http://localhost:$PORT/"
echo
echo "Affût demo: $URL   (use exactly this address; Ctrl-C stops the server)"
echo "  You are Alice (owner) by default. To act as another member, run this in the browser console on that page,"
echo "  then reload; delete the cookie (or run the Alice line) to be Alice again:"
while read -r name role cookie; do
    echo "    $name ($role):  document.cookie = \"$cookie; path=/; SameSite=Lax\""
done <<< "$COOKIES"
COOKIE_NAME="$(head -n1 <<< "$COOKIES" | awk '{ split($3, a, "="); print a[1] }')"
echo "    Alice (owner):  document.cookie = \"$COOKIE_NAME=; path=/; max-age=0\""
echo

cd "$REPO/web"
uv run --frozen --quiet uvicorn dash.app:app --host 127.0.0.1 --port "$PORT"
