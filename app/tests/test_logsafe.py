"""No credential in a log line (appart/logsafe.py): the Authorization header, bearer tokens, Affût's tokens, OAuth
codes in a URL, JWTs, API keys and the secret environment values, in the message, its arguments and exceptions."""
import io
import logging

import pytest

from appart import logsafe

SERVICE = "afs_" + "Q" * 43
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJleHAiOjE4MDAwMDAwMDB9.c2lnbmF0dXJlLXZhbHVl"


@pytest.fixture
def capture(monkeypatch):
    monkeypatch.setenv("AFFUT_JINKA_TOKEN", "plain-secret-from-env-42")
    logsafe.install()
    out = io.StringIO()
    h = logging.StreamHandler(out)
    h.setFormatter(logging.Formatter("%(name)s %(message)s"))
    lg = logging.getLogger("affut.test.logsafe")
    lg.addHandler(h)
    lg.setLevel(logging.DEBUG)
    lg.propagate = False
    yield lg, out
    lg.removeHandler(h)


@pytest.mark.parametrize("text, secret", [
    ("Authorization: Bearer abc.def-123456", "abc.def-123456"),
    ("headers={'Authorization': 'Bearer zzz-999999'}", "zzz-999999"),
    ('{"authorization": "Basic YWxpY2U6c2VjcmV0MQ=="}', "YWxpY2U6c2VjcmV0MQ=="),
    (f"token {SERVICE} refused", SERVICE),
    (f"jinka said {JWT}", JWT),
    ("key sk-ant-api03-ABCDEFGHIJKLMNOPQRST", "sk-ant-api03-ABCDEFGHIJKLMNOPQRST"),
    ('"GET /auth/callback/google?code=4/0AbCdEf&state=s7at3 HTTP/1.1"', "4/0AbCdEf"),
    ("GET /x?token=xyz123&page=2", "xyz123"),
])
def test_redact(text, secret):
    out = logsafe.redact(text)
    assert secret not in out and logsafe.MASK in out


def test_ordinary_text_is_left_alone():
    for text in ("token expired or rejected (HTTP 401): renew AFFUT_JINKA_TOKEN", "basic access on api/capture",
                 "the Authorization header is checked", "GET /api/listings?page=2 HTTP/1.1"):
        assert logsafe.redact(text) == text


def test_every_record_is_cleaned_message_args_and_exception(capture):
    lg, out = capture
    lg.info("calling with %s", {"Authorization": f"Bearer {SERVICE}"})
    lg.warning("env value plain-secret-from-env-42 leaked")
    try:
        raise RuntimeError(f"upstream refused Authorization: Bearer {JWT}")
    except RuntimeError:
        lg.exception("request failed")
    text = out.getvalue()
    assert SERVICE not in text and JWT not in text and "plain-secret-from-env-42" not in text
    assert "request failed" in text and "RuntimeError" in text and text.count(logsafe.MASK) >= 3


def test_access_log_keeps_its_argument_tuple(capture):
    lg, out = capture
    # the shape of uvicorn's access record: (client, method, path, http version, status)
    lg.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", "/auth/callback/google?code=SECRETCODE1&state=ST4TE",
            "1.1", 302)
    line = out.getvalue()
    assert "SECRETCODE1" not in line and "ST4TE" not in line and line.rstrip().endswith("302")


def test_install_is_idempotent():
    logsafe.install()
    f = logging.getLogRecordFactory()
    logsafe.install()
    assert logging.getLogRecordFactory() is f


def test_the_bootstrap_link_is_the_one_kept():
    link = "https://affut.example.org/auth/bootstrap#t=afi_" + "b" * 43
    assert logsafe.redact(f"Affût: no owner yet. Open {link} (valid 24 h, single use)").count(link) == 1
    assert "afi_" + "c" * 43 not in logsafe.redact("invite https://h/auth/invite#t=afi_" + "c" * 43)
