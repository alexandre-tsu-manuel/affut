"""JSON leaves the server in the language of the request.

The texts the server writes for the page are `appart.texts.Bi` (French string carrying its English version). Every
JSON response made through `JSONResponse` below (the default response class of the app, and the class to import
instead of fastapi's where a route builds its own response) and every HTTPException detail gets its Bi replaced by
the text of the language of the request (dash/lang.py: member's choice, cookie, Accept-Language, default). French
output is the object itself, untouched, and costs nothing: no walk of the payload.

`LangScope` (ASGI middleware, to add once) lets the response class find the request it renders for.
"""
from __future__ import annotations

from contextvars import ContextVar

from fastapi.responses import JSONResponse as _JSONResponse
from starlette.requests import Request

from appart import texts

from . import lang as lang_mod

_scope: ContextVar = ContextVar("affut_scope", default=None)


class LangScope:
    """Pure ASGI middleware: remembers the request being served, for `current_lang()`."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = _scope.set(scope)
        try:
            await self.app(scope, receive, send)
        finally:
            _scope.reset(token)


def request_lang(request: Request) -> str:
    """The language of the request, worked out once per request."""
    st = request.state
    known = getattr(st, "affut_lang", None)
    if known is None:
        try:
            known = lang_mod.for_request(request)
        except Exception:  # noqa: BLE001 (the language never makes a response fail)
            known = lang_mod.DEFAULT
        st.affut_lang = known
    return known


def current_lang() -> str:
    """The language of the request being served (French outside a request)."""
    scope = _scope.get()
    if scope is None:
        return lang_mod.DEFAULT
    return request_lang(Request(scope))


class JSONResponse(_JSONResponse):
    """fastapi's JSONResponse with the Bi of the content in the request's language."""

    def render(self, content) -> bytes:
        if _scope.get() is not None and current_lang() == "en":
            content = texts.in_lang(content, "en")
        return super().render(content)


async def http_exception_handler(request: Request, exc):
    """fastapi's handler of HTTPException, the detail in the request's language."""
    from fastapi.exception_handlers import http_exception_handler as default
    if request_lang(request) == "en":
        exc.detail = texts.in_lang(exc.detail, "en")
    return await default(request, exc)
