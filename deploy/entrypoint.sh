#!/bin/sh
# Entry point of the Affût image (deploy/Dockerfile). First argument:
#   web                    the web server (uvicorn), on 0.0.0.0:<server.port of affut.toml>
#   scheduler              the periodic commands (deploy/scheduler.py; schedule in $AFFUT_SCHEDULE)
#   appart <command> ...   one command of app/: collect, jobs, enrich, region build, config check...
#   dash <module> ...      a module of the web server, e.g. `dash auth bootstrap-token` (python -m dash.auth ...)
#   anything else          run as is (sh, python...)
set -eu

APP=/opt/affut/app
WEB=/opt/affut/web
PY_APP="$APP/.venv/bin/python"
PY_WEB="$WEB/.venv/bin/python"

# One value of the deployment configuration, read with the backend's own loader (fails on an invalid file).
conf() {
    cd "$APP" && "$PY_APP" -c "from appart import deploy; d = deploy.get(); print($1)"
}

cmd="${1:-web}"
[ $# -gt 0 ] && shift
case "$cmd" in
    web)
        conf "d.config_path" >/dev/null           # refuse to start on an invalid affut.toml, with its errors
        port="$(conf 'd.raw["server"]["port"]')"
        cd "$WEB"
        # --no-proxy-headers: X-Forwarded-For is read by the application itself, only from [server] trusted_proxies
        exec "$PY_WEB" -m uvicorn dash.app:app --host "${AFFUT_LISTEN_HOST:-0.0.0.0}" --port "$port" \
            --no-proxy-headers "$@"
        ;;
    scheduler)
        cd "$APP"
        exec "$PY_APP" /opt/affut/deploy/scheduler.py "$@"
        ;;
    appart)
        cd "$APP"
        exec "$PY_APP" -m appart "$@"
        ;;
    dash)
        mod="${1:?usage: dash <module> [args]}"
        shift
        cd "$WEB"
        exec "$PY_WEB" -m "dash.$mod" "$@"
        ;;
    *)
        exec "$cmd" "$@"
        ;;
esac
