"""The household seen by its members: who I am, the members, invitations, API tokens (docs/ARCHITECTURE.md §4).

    GET    api/me                                 the actor (session or token)
    GET    api/household                          what the page needs to show and score (ETag: revision)
    GET    api/household/members                  the members; e-mails only to an owner or to the member themself
    PATCH  api/household/members/{id}             own name, colour and language; role and disabled: owner (never no
                                                  active owner)
    GET    api/household/invitations              owner
    POST   api/household/invitations              owner: 201 {invitation, url} (the secret is shown once)
    DELETE api/household/invitations/{id}         owner
    GET    api/me/tokens, POST, DELETE {id}       a member's own API tokens (session only)
    GET    api/household/tokens, DELETE {id}      owner: every token

The policy of each route is in dash/auth.py (POLICY); the checks here are the finer ones (self or owner, last owner).
"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from appart import deploy as deploy_mod
from appart import household as household_mod
from appart import texts
from appart.texts import Bi

from . import adapter, auth, lang as lang_mod, userdb
from .auth import Actor

router = APIRouter()
COLORS = 8
DEST_JOB_KINDS = ("dest-features",)


class MemberPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    color: int | None = Field(default=None, ge=0, lt=COLORS)
    role: str | None = Field(default=None, pattern=r"^(owner|member|viewer)$")
    disabled: bool | None = None
    language: str | None = Field(default=None, pattern=r"^(fr|en|auto)$")    # auto: the browser's again


class InvitationIn(BaseModel):
    role: str = Field(default="member", pattern=r"^(member|viewer)$")
    email: str | None = Field(default=None, max_length=254)
    member_id: str | None = Field(default=None, max_length=20)
    expires_in_hours: int | None = Field(default=None, ge=1, le=720)


class TokenIn(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


def _db():
    return userdb.connect(adapter.dash_db_path())


def _is_owner(actor: Actor) -> bool:
    return actor.kind == "member" and actor.via == "session" and actor.role == "owner"


def _session_only(actor: Actor) -> None:
    """Tokens are managed with a session only: a token never creates nor lists tokens (§4.2)."""
    if actor.via != "session":
        raise auth.forbidden("session")


# ------------------------------------------------------------------------------------------------ api/me
@router.get("/api/me")
def get_me(request: Request, actor: Actor = Depends(auth.current_actor)):
    if actor.kind != "member" or not actor.member_id:
        raise auth.forbidden("member")
    conn = _db()
    try:
        m = auth.member_row(conn, actor.member_id)
        ident = None
        info = auth.actor_info(request)
        provider = (info.get("session") or {}).get("provider") if actor.via == "session" else None
        if provider and provider != "demo":
            ident = conn.execute("SELECT * FROM identities WHERE member_id = ? AND provider = ? "
                                 "ORDER BY last_login_at DESC LIMIT 1", (actor.member_id, provider)).fetchone()
    finally:
        conn.close()
    if m is None:
        raise auth.unauthorized()
    role = m["role"]
    write = auth.ROLE_RANK[role] >= auth.ROLE_RANK["member"]
    out = {"member": {"id": m["id"], "name": m["display_name"], "role": role, "color": m["color"],
                      "scoring": role != "viewer", "language": lang_mod.norm(m["language"])},
           "lang": lang_mod.for_request(request),
           "via": actor.via, "provider": provider if actor.via == "session" else None,
           "email": (ident["email"] if ident is not None else m["email"]) if actor.via == "session" else None,
           "capabilities": {"write": write and actor.via == "session", "score": write and actor.via == "session",
                            "settings": role == "owner" and actor.via == "session",
                            "invite": role == "owner" and actor.via == "session"},
           "token": (info.get("token") if actor.via == "token" else None)}
    return out


# ------------------------------------------------------------------------------------------------ api/household
def _jobs_state(conn) -> dict:
    """{destination id: "pending" | "failed"} from the latest job of each destination (kind dest-features)."""
    out: dict = {}
    rows = conn.execute("SELECT kind, payload, state FROM jobs WHERE kind IN (%s) ORDER BY id"
                        % ",".join("?" * len(DEST_JOB_KINDS)), DEST_JOB_KINDS).fetchall()
    for r in rows:
        try:
            payload = json.loads(r["payload"])
        except ValueError:
            continue
        dest = payload.get("destination") or payload.get("destination_id") if isinstance(payload, dict) else None
        if isinstance(dest, str):
            out[dest] = {"pending": "pending", "running": "pending", "failed": "failed"}.get(r["state"], "ready")
    return out


def _region(d: deploy_mod.Deploy, settings: dict) -> dict:
    reg = d.region()
    m = dict(reg.get("map") or {})
    m.setdefault("center", [2.35, 48.86])
    m.setdefault("zoom", 10)
    m.setdefault("emphasis_lines", [])
    for k, v in (settings.get("map") or {}).items():
        if v is not None:
            m[k] = v
    return {"id": reg.get("id"), "label": reg.get("label") or reg.get("name") or reg.get("id"),
            "timezone": reg.get("timezone"), "packs": reg.get("packs", []),
            "map": {"center": m["center"], "zoom": m["zoom"], "emphasis_lines": m["emphasis_lines"]}}


def _member_public(r, full: bool, idents: list | None = None) -> dict:
    out = {"id": r["id"], "name": r["display_name"], "role": r["role"], "color": r["color"],
           "scoring": r["role"] != "viewer", "active": r["disabled_at"] is None}
    if full:
        out["email"] = r["email"]
        out["identities"] = [{"provider": i["provider"], "email": i["email"], "last_login_at": i["last_login_at"]}
                             for i in idents or []]
    return out


@router.get("/api/household")
def get_household(request: Request, actor: Actor = Depends(auth.current_actor)):
    from appart import criteria, deal
    d = deploy_mod.get()
    h = household_mod.load(d)
    conn = _db()
    try:
        states = _jobs_state(conn)
        members = conn.execute("SELECT * FROM members ORDER BY created_at, id").fetchall()
    finally:
        conn.close()
    resolved = criteria.resolved(h, d)
    for c in resolved:                                         # the group is a code; its name in the page's language
        c["group_label"] = criteria.group_label(c.get("group"))
    dests = []
    for x in h.destinations:
        item = {k: x.get(k) for k in ("id", "label", "lat", "lon", "address", "mode", "members", "max_minutes", "role",
                                      "transit_stops", "position", "geo_rev")}
        item["state"] = states.get(x["id"], "ready")
        dests.append(item)
    s = h.settings
    missing = []
    if not h.destinations:
        missing.append("destination")
    if s["search"].get("zone") is None:
        missing.append("zone")
    missing += household_mod.setup_missing(h)                  # rent: budget; buy: budget, finance (§10.1)
    kind = h.kind
    enabled = set(d.raw.get("sources", {}).get("enabled") or [])
    sources = []
    for name in deploy_mod.SOURCES:                            # what collects in this kind (§10.3)
        item = {"id": name, "enabled": name in enabled, "supported": deal.source_supported(name, kind)}
        if not item["supported"]:
            item["reason"] = "rent_only"
        elif kind == "buy" and name in ("mail", "captures"):
            from appart import sale_rules             # the sites whose sale reading is a hypothesis (docs/SOURCES.md)
            item["sale_unvalidated"] = sale_rules.unvalidated(("leboncoin", "seloger", "pap"))
        sources.append(item)
    body = {"revision": h.revision, "name": s.get("name"),
            "members": [_member_public(r, False) for r in members],
            "destinations": dests,
            "thresholds": household_mod.thresholds("display", h),
            "criteria": resolved,
            "default_weights": {c["weight_key"]: c["weight"] for c in resolved
                                if c.get("enabled") and c.get("weight_key") and c.get("weight") is not None},
            "region": _region(d, s),
            "services": {k: d.service_enabled(k) for k in ("enrich", "routing", "journeys")},
            "setup": {"done": bool(s.get("setup", {}).get("done")), "missing": missing},
            "search": {"kind": kind}, "finance": s.get("finance"), "sources": sources}
    # the registry's labels and texts (appart.texts.Bi) in the language of the request
    body = texts.in_lang(body, lang_mod.for_request(request))
    return JSONResponse(body, headers={"ETag": f'"{h.revision}"', "Cache-Control": "no-cache",
                                       "Vary": "Cookie, Accept-Language"})


# ------------------------------------------------------------------------------------------------ members
@router.get("/api/household/members")
def get_members(actor: Actor = Depends(auth.current_actor)):
    conn = _db()
    try:
        rows = conn.execute("SELECT * FROM members ORDER BY created_at, id").fetchall()
        idents: dict = {}
        for i in conn.execute("SELECT * FROM identities ORDER BY created_at"):
            idents.setdefault(i["member_id"], []).append(i)
        seen = {r[0]: r[1] for r in conn.execute("SELECT member_id, MAX(last_seen_at) FROM sessions GROUP BY member_id")}
    finally:
        conn.close()
    out = []
    for r in rows:
        if actor.via != "session":                               # a token: the names and colours only
            out.append({"id": r["id"], "name": r["display_name"], "color": r["color"], "active": r["disabled_at"] is None})
            continue
        full = _is_owner(actor) or r["id"] == actor.member_id
        m = _member_public(r, full, idents.get(r["id"]))
        m["claimed"] = bool(idents.get(r["id"]))
        if full:
            m["last_seen_at"] = seen.get(r["id"])
        out.append(m)
    return {"members": out, "me": actor.member_id}


@router.patch("/api/household/members/{member_id}")
def patch_member(member_id: str, body: MemberPatch, response: Response, actor: Actor = Depends(auth.current_actor)):
    if actor.via != "session":
        raise auth.forbidden("session")
    if body.language is not None and member_id != actor.member_id:
        raise auth.forbidden("self")                             # a member's language is their own choice
    if body.role is not None or body.disabled is not None:
        if not _is_owner(actor):
            raise auth.forbidden("owner")
    elif member_id != actor.member_id and not _is_owner(actor):
        raise auth.forbidden("owner")
    if body.name is not None and not body.name.strip():
        raise HTTPException(422, Bi("nom vide", "empty name"))
    now = auth.iso(auth._now())
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            m = auth.member_row(conn, member_id)
            if m is None:
                conn.execute("ROLLBACK")
                raise HTTPException(404, Bi("membre introuvable", "member not found"))
            role = body.role if body.role is not None else m["role"]
            if body.disabled is None:
                disabled = m["disabled_at"]
            else:
                disabled = (m["disabled_at"] or now) if body.disabled else None
            if m["role"] == "owner" and not m["disabled_at"] and (role != "owner" or disabled):
                others = conn.execute("SELECT COUNT(*) FROM members WHERE role = 'owner' AND disabled_at IS NULL "
                                      "AND id != ?", (member_id,)).fetchone()[0]
                if others == 0:
                    conn.execute("ROLLBACK")
                    return JSONResponse({"detail": "last_owner"}, status_code=409)
            language = m["language"] if body.language is None else (None if body.language == "auto" else body.language)
            conn.execute("UPDATE members SET display_name = ?, color = ?, role = ?, disabled_at = ?, language = ?, "
                         "updated_at = ? WHERE id = ?",
                         ((body.name.strip() if body.name is not None else m["display_name"]),
                          (body.color if body.color is not None else m["color"]), role, disabled, language, now,
                          member_id))
            if disabled and not m["disabled_at"]:
                conn.execute("DELETE FROM sessions WHERE member_id = ?", (member_id,))
                conn.execute("UPDATE api_tokens SET revoked_at = ? WHERE member_id = ? AND revoked_at IS NULL",
                             (now, member_id))
            if role == "viewer" and m["role"] != "viewer":
                conn.execute("UPDATE api_tokens SET revoked_at = ? WHERE member_id = ? AND revoked_at IS NULL",
                             (now, member_id))
            conn.execute("COMMIT")
        except HTTPException:
            raise
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        r = auth.member_row(conn, member_id)
    finally:
        conn.close()
    if body.language is not None:
        # the login pages (no session) keep the choice too: the cookie of their own language switch
        d = auth._d()
        if body.language == "auto":
            response.delete_cookie(lang_mod.COOKIE, path=d.prefix)
        else:
            response.set_cookie(lang_mod.COOKIE, body.language, max_age=400 * 86400, path=d.prefix, secure=auth._https(),
                                samesite="lax")
    out = _member_public(r, True, [])
    out["language"] = lang_mod.norm(r["language"])
    return out


# ------------------------------------------------------------------------------------------------ invitations
@router.get("/api/household/invitations")
def list_invitations(actor: Actor = Depends(auth.require_role("owner"))):
    conn = _db()
    try:
        now = auth._now()
        return {"invitations": [auth.invitation_public(r, now) for r in
                                conn.execute("SELECT * FROM invitations ORDER BY created_at DESC, id")]}
    finally:
        conn.close()


_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{1,63}$")


@router.post("/api/household/invitations", status_code=201)
def create_invitation(body: InvitationIn, actor: Actor = Depends(auth.require_role("owner"))):
    email = body.email.strip().lower() if body.email else None
    if email is not None and not _EMAIL.match(email):
        raise HTTPException(422, Bi("adresse e-mail invalide", "invalid e-mail address"))
    ttl = body.expires_in_hours or int(deploy_mod.get().raw["auth"]["invitation_ttl_hours"])
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if body.member_id is not None and not any(c["id"] == body.member_id for c in auth.claimable(conn)):
                conn.execute("ROLLBACK")
                raise HTTPException(422, Bi("member_id : un membre actif sans identité attendu",
                                            "member_id: an active member without an identity expected"))
            inv, secret = auth.create_invitation(conn, body.role, actor.member_id, ttl, email, body.member_id)
            conn.execute("COMMIT")
        except HTTPException:
            raise
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return {"invitation": inv, "url": auth.invitation_url(secret)}


@router.delete("/api/household/invitations/{invitation_id}")
def revoke_invitation(invitation_id: str, actor: Actor = Depends(auth.require_role("owner"))):
    conn = _db()
    try:
        with conn:
            r = conn.execute("SELECT * FROM invitations WHERE id = ?", (invitation_id,)).fetchone()
            if r is None:
                raise HTTPException(404, Bi("invitation introuvable", "invitation not found"))
            if r["used_at"]:
                return JSONResponse({"detail": "invitation_used"}, status_code=409)
            if not r["revoked_at"]:
                conn.execute("UPDATE invitations SET revoked_at = ? WHERE id = ?", (auth.iso(auth._now()), invitation_id))
    finally:
        conn.close()
    return {"revoked": invitation_id}


# ------------------------------------------------------------------------------------------------ API tokens
@router.get("/api/me/tokens")
def my_tokens(actor: Actor = Depends(auth.current_member)):
    _session_only(actor)
    conn = _db()
    try:
        return {"tokens": [auth.token_public(r) for r in conn.execute(
            "SELECT * FROM api_tokens WHERE member_id = ? ORDER BY created_at DESC, id", (actor.member_id,))]}
    finally:
        conn.close()


@router.post("/api/me/tokens", status_code=201)
def create_token(body: TokenIn, actor: Actor = Depends(auth.current_member)):
    _session_only(actor)
    label = body.label.strip()
    if not label:
        raise HTTPException(422, Bi("libellé vide", "empty label"))
    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            now = auth._now()
            active = conn.execute("SELECT COUNT(*) FROM api_tokens WHERE member_id = ? AND revoked_at IS NULL AND "
                                  "(expires_at IS NULL OR expires_at > ?)", (actor.member_id, auth.iso(now))).fetchone()[0]
            if active >= auth.MAX_TOKENS_PER_MEMBER:
                conn.execute("ROLLBACK")
                return JSONResponse({"detail": "too_many_tokens"}, status_code=409)
            tok, secret = auth.create_token(conn, actor.member_id, label, body.expires_in_days, now)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return {"token": tok, "secret": secret}


def _revoke_token(token_id: str, member_id: str | None) -> dict:
    conn = _db()
    try:
        with conn:
            r = conn.execute("SELECT * FROM api_tokens WHERE id = ?", (token_id,)).fetchone()
            if r is None or (member_id is not None and r["member_id"] != member_id):
                raise HTTPException(404, Bi("jeton introuvable", "token not found"))
            if not r["revoked_at"]:
                conn.execute("UPDATE api_tokens SET revoked_at = ? WHERE id = ?", (auth.iso(auth._now()), token_id))
    finally:
        conn.close()
    return {"revoked": token_id}


@router.delete("/api/me/tokens/{token_id}")
def revoke_my_token(token_id: str, actor: Actor = Depends(auth.current_member)):
    _session_only(actor)
    return _revoke_token(token_id, actor.member_id)


@router.get("/api/household/tokens")
def household_tokens(actor: Actor = Depends(auth.require_role("owner"))):
    conn = _db()
    try:
        return {"tokens": [auth.token_public(r) for r in
                           conn.execute("SELECT * FROM api_tokens ORDER BY created_at DESC, id")]}
    finally:
        conn.close()


@router.delete("/api/household/tokens/{token_id}")
def revoke_household_token(token_id: str, actor: Actor = Depends(auth.require_role("owner"))):
    return _revoke_token(token_id, None)

