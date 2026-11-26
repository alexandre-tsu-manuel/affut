"""The web server cleans every log record (appart/logsafe.py, installed by create_app): uvicorn's access log keeps no
OAuth code nor token of a URL, and an error logged with a request's Authorization header shows ***."""
import io
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from uvicorn.logging import AccessFormatter  # noqa: E402

from dash.app import create_app  # noqa: E402

SERVICE = "afs_" + "Z" * 43


def _emit(logger_name, formatter, *args, exc_info=None, msg='%s - "%s %s HTTP/%s" %d'):
    out = io.StringIO()
    h = logging.StreamHandler(out)
    h.setFormatter(formatter)
    lg = logging.getLogger(logger_name)
    lg.addHandler(h)
    old = lg.level
    lg.setLevel(logging.INFO)
    try:
        lg.info(msg, *args, exc_info=exc_info)
    finally:
        lg.removeHandler(h)
        lg.setLevel(old)
    return out.getvalue()


def test_uvicorn_access_log_has_no_code_nor_token():
    create_app()
    line = _emit("uvicorn.access", AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s',
                                                   use_colors=False),
                 "127.0.0.1:4000", "GET", f"/auth/callback/google?code=C0DE-xyz&state=St4te&x={SERVICE}", "1.1", 302)
    assert "C0DE-xyz" not in line and "St4te" not in line and SERVICE not in line
    assert '"GET /auth/callback/google?code=***' in line and "302" in line


def test_error_log_with_the_authorization_header_and_an_exception():
    create_app()
    try:
        raise ValueError(f"bad token {SERVICE}")
    except ValueError:
        text = _emit("affut.auth", logging.Formatter("%(message)s"), {"authorization": f"Bearer {SERVICE}"},
                     exc_info=True, msg="refused %s")
    assert SERVICE not in text and "ValueError" in text and "***" in text
