"""The language of the page (fr or en) for a request.

In this order: the signed-in member's own choice (members.language, set from the account menu), the cookie
`affut_lang` (set by the language switch of the login pages, readable by the page), the browser's `Accept-Language`
when it names a supported language, then `[server] default_language` of affut.toml (default "fr").

The server writes it in `<html lang>` of the page and of the login pages; web/static/js/i18n.js reads it there and
loads the matching catalogue. Server texts that cannot be codes (advice, labels of the registry...) are given in this
language too (`pick`).
"""
from __future__ import annotations

import re

SUPPORTED = ("fr", "en")
DEFAULT = "fr"
COOKIE = "affut_lang"
_HTML_LANG = re.compile(r'<html lang="[a-z]{2}">')


def norm(value) -> str | None:
    """'en', 'en-GB', 'EN_us' -> 'en'; anything unsupported -> None."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower()[:2]
    return v if v in SUPPORTED else None


def from_accept(header: str | None) -> str | None:
    """The first supported language of an Accept-Language header, by decreasing quality (ties: in the order given)."""
    if not header:
        return None
    items = []
    for i, part in enumerate(header.split(",")):
        tag, _, params = part.strip().partition(";")
        q = 1.0
        m = re.search(r"q\s*=\s*([0-9.]+)", params)
        if m:
            try:
                q = float(m.group(1))
            except ValueError:
                q = 0.0
        if q > 0:
            items.append((-q, i, tag.strip()))
    for _, _, tag in sorted(items):
        lang = norm(tag)
        if lang:
            return lang
    return None


def installation_default() -> str:
    try:
        from appart import deploy as deploy_mod
        return norm(deploy_mod.get().raw.get("server", {}).get("default_language")) or DEFAULT
    except Exception:  # noqa: BLE001 (a configuration problem is reported elsewhere; the page stays readable)
        return DEFAULT


def member_language(member_id: str | None) -> str | None:
    if not member_id:
        return None
    from . import adapter, userdb
    conn = userdb.connect(adapter.dash_db_path())
    try:
        r = conn.execute("SELECT language FROM members WHERE id = ?", (member_id,)).fetchone()
    finally:
        conn.close()
    return norm(r["language"]) if r is not None else None


def for_request(request) -> str:
    """The language of the page for this request (see the module docstring)."""
    from . import auth
    try:
        actor = auth.resolve(request)
    except Exception:  # noqa: BLE001 (a bad token on a public page: no member, the other rules apply)
        actor = None
    if actor is not None and getattr(actor, "kind", None) == "member":
        chosen = member_language(actor.member_id)
        if chosen:
            return chosen
    return (norm(request.cookies.get(COOKIE)) or from_accept(request.headers.get("accept-language"))
            or installation_default())


def html(text: str, lang: str) -> str:
    """The page with its <html lang> set to `lang`."""
    return _HTML_LANG.sub(f'<html lang="{lang if lang in SUPPORTED else DEFAULT}">', text, count=1)


def pick(texts, lang: str):
    """One language of a text given in both ({"fr": ..., "en": ...}); a plain string is returned as it is."""
    if isinstance(texts, dict):
        return texts.get(lang) or texts.get(DEFAULT) or next(iter(texts.values()), "")
    return texts
