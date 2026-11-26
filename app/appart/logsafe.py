"""No credential in any log line: the Authorization header, bearer tokens, Affût's own tokens, OAuth codes in a URL,
JWTs, model API keys, and the values of the secret environment variables are replaced by `***`.

    from appart import logsafe
    logsafe.install()          # once per process: the web server (dash/app.py), the CLI (cli.main), the scheduler

`install()` wraps the LogRecord factory, so every record of every logger is cleaned when it is created, whatever its
handler (our own files, uvicorn's access and error logs, a handler added later): the message, each argument (the
access log keeps its tuple of arguments, only the strings in it are cleaned) and the text of an exception. Standard
library only: the web server imports it too.
"""
from __future__ import annotations

import logging
import os
import re
import traceback

MASK = "***"
SECRET_ENV = ("AFFUT_SECRET_KEY", "AFFUT_SERVICE_TOKEN", "AFFUT_LEGACY_PROXY_SECRET", "AFFUT_JINKA_TOKEN",
              "AFFUT_IMAP_PASSWORD", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")
SECRET_SUFFIXES = ("_SECRET", "_PASSWORD", "_TOKEN", "_API_KEY", "_PRIVATE_KEY")

_PATTERNS = [
    # Authorization / Proxy-Authorization header, in a "Name: value" line or a dict repr
    (re.compile(r"""(?i)((?:proxy-)?authorization["']?\s*[:=]\s*["']?)[^"'\r\n,}]+"""), r"\1" + MASK),
    (re.compile(r"(?i)\b(bearer|basic)\s+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MASK),
    # tokens of Affût (afs_ service, afm_ member, afi_ invitation, afb_ ...), JWTs, model API keys
    (re.compile(r"\baf[a-z]_[A-Za-z0-9_-]{16,}"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), MASK),
    # secrets carried in a URL: OAuth code and state, tokens, keys, passwords
    (re.compile(r"(?i)([?&#](?:code|state|token|t|access_token|id_token|refresh_token|key|api_key|password|secret)=)"
                r"[^&#\s\"']+"), r"\1" + MASK),
]

# The one link written on purpose (docs/INSTALL.md §6): the owner's bootstrap link, logged once at start-up, valid
# 24 h and single use. Its secret sits in the URL fragment, which a browser never sends: such a URL in a log line can
# only come from that deliberate line, never from a request.
_KEEP = re.compile(r"auth/bootstrap#t=afi_[A-Za-z0-9_-]{43}")

_installed = False
_env_values: tuple[tuple, tuple[str, ...]] = ((), ())


def _secret_values() -> tuple[str, ...]:
    """Values of the secret environment variables (4 characters or more), longest first; cached on the environment."""
    global _env_values
    key = tuple(sorted((n, v) for n, v in os.environ.items()
                       if n in SECRET_ENV or (n.startswith(("AFFUT_", "APPART_")) and n.endswith(SECRET_SUFFIXES))))
    if key != _env_values[0]:
        values = {v for _, v in key if len(v or "") >= 4}
        _env_values = (key, tuple(sorted(values, key=len, reverse=True)))
    return _env_values[1]


def redact(text: str) -> str:
    """`text` with every credential it holds replaced by ***."""
    if not text:
        return text
    kept = _KEEP.findall(text)
    for i, k in enumerate(kept):
        text = text.replace(k, f"\x00{i}\x00")
    for v in _secret_values():
        if v in text:
            text = text.replace(v, MASK)
    for rx, repl in _PATTERNS:
        text = rx.sub(repl, text)
    for i, k in enumerate(kept):
        text = text.replace(f"\x00{i}\x00", k)
    return text


def _clean_arg(a):
    if isinstance(a, str):
        return redact(a)
    if a is None or isinstance(a, (bool, int, float)):
        return a
    s = str(a)
    r = redact(s)
    return a if r == s else r


def clean(record: logging.LogRecord) -> logging.LogRecord:
    """The record cleaned in place (see the module's docstring)."""
    if isinstance(record.msg, str):
        record.msg = redact(record.msg)
    elif record.msg is not None and not isinstance(record.msg, (int, float)):
        s = str(record.msg)
        if redact(s) != s:
            record.msg = redact(s)
    if isinstance(record.args, tuple):
        record.args = tuple(_clean_arg(a) for a in record.args)
    elif isinstance(record.args, dict):
        record.args = {k: _clean_arg(v) for k, v in record.args.items()}
    if record.exc_info and record.exc_info[0] is not None and not record.exc_text:
        record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)).rstrip("\n"))
    elif record.exc_text:
        record.exc_text = redact(record.exc_text)
    if record.stack_info:
        record.stack_info = redact(record.stack_info)
    return record


class RedactFilter(logging.Filter):
    """The same cleaning as a filter, for a handler configured elsewhere (a logging dictConfig)."""

    def filter(self, record: logging.LogRecord) -> bool:
        clean(record)
        return True


def install() -> None:
    """Clean every log record of this process from now on. Idempotent."""
    global _installed
    if _installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        return clean(previous(*args, **kwargs))

    logging.setLogRecordFactory(factory)
    _installed = True
