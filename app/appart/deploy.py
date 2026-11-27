"""Deployment configuration: affut.toml and the environment (docs/ARCHITECTURE.md §5.1 and §5.2).

Layers of the DEPLOYMENT only: environment variable > affut.toml > default. The parameters of the algorithms, the
region and the packs are merged into `Config.raw` by `appart.config.load_config()`; the household lives in
dashboard.db (`appart.household`).

    d = deploy.get()                  # cached for the process; deploy.reset() in tests
    d.path("dashboard_db")            # pathlib.Path
    d.service_token()                 # AFFUT_SERVICE_TOKEN, else <var>/service.token (created once, mode 0600)

`affut.toml` is looked for in $AFFUT_CONFIG, ./affut.toml, /etc/affut/affut.toml. Transition: a former config.toml
(recognised by its [scope] / [collect] sections) is still read, converted in memory by `legacy_to_affut`; without
any affut.toml, app/config.toml is used with a warning. Used by app/ and by web/ (web/dash/adapter.py).
"""
from __future__ import annotations

import copy
import csv
import json
import logging
import os
import re
import secrets
import stat
import threading
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

PKG_DIR = Path(__file__).resolve().parent              # app/appart
APP_DIR = PKG_DIR.parent                               # app/
REPO_ROOT = APP_DIR.parent
SCHEMA_DIR = PKG_DIR / "schema"
DEFAULTS_FILE = PKG_DIR / "defaults.toml"
REGIONS_DIR = REPO_ROOT / "regions"
PACKS_DIR = REPO_ROOT / "packs"
LEGACY_FILE = APP_DIR / "config.toml"                  # former local configuration (transition only)

CONFIG_ENV = "AFFUT_CONFIG"
SEARCH_PATHS = (Path("affut.toml"), Path("/etc/affut/affut.toml"))   # after $AFFUT_CONFIG; the first is cwd-relative

PATH_NAMES = ("var_dir", "data_dir", "routing_dir", "db", "dashboard_db", "captures_dir", "photos_dir", "mail_dir",
              "log_dir", "cache_dir", "backup_dir", "capture_config", "lock_file", "criteria_dir")
UNDER_VAR = {"db": "appart.db", "dashboard_db": "dashboard.db", "captures_dir": "captures", "photos_dir": "photos",
             "mail_dir": "mail", "log_dir": "log", "cache_dir": "cache", "backup_dir": "backup",
             "capture_config": "capture_config.json", "lock_file": "collect.lock"}
# environment variable of a path, then its former name (still accepted, with a warning)
PATH_ENV = {"db": ("AFFUT_DB", "APPART_DB"), "data_dir": ("AFFUT_DATA_DIR", "APPART_DATA_DIR"), "dashboard_db": ("AFFUT_DASHBOARD_DB", "APPART_DASHBOARD_DB"),
            "routing_dir": ("AFFUT_ROUTING_DIR", "APPART_GEO_DIR"),
            "captures_dir": ("AFFUT_CAPTURES_DIR", "APPART_CAPTURES_DIR"),
            "capture_config": ("AFFUT_CAPTURE_CONFIG", "APPART_CAPTURE_CONFIG"),
            "criteria_dir": ("AFFUT_CRITERIA_DIR",)}
SECRET_VARS = ("AFFUT_SECRET_KEY", "AFFUT_SERVICE_TOKEN", "AFFUT_LEGACY_PROXY_SECRET", "AFFUT_JINKA_TOKEN",
               "AFFUT_IMAP_USER", "AFFUT_IMAP_PASSWORD", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
SOURCES = ("bienici", "inli", "cdchabitat", "jinka", "mail", "captures")
SERVICES = ("enrich", "routing", "journeys", "context")
MIN_SECRET_KEY_BYTES = 32

DEFAULTS: dict = {
    "schema": 1,
    "server": {"public_url": "http://localhost:8767/", "host": "127.0.0.1", "port": 8767,
               "trusted_proxies": ["127.0.0.1"], "default_language": "fr",
               "remote_fonts": True},   # internal_url: http://<host>:<port>
    "paths": {"var_dir": "./var", "data_dir": "./data", "routing_dir": "./routing/data"},
    "auth": {"session_days": 30, "session_idle_days": 14, "bootstrap_ttl_hours": 24, "invitation_ttl_hours": 72,
             "providers": {}, "legacy_basic": {"enabled": False, "logins": {}}},
    "region": {"preset": "idf", "packs": ["fr"]},                      # timezone: the preset's
    "sources": {"enabled": ["bienici"]},
    "enrich": {"enabled": False, "backend": "cli", "claude_bin": "claude", "per_run_cap": 20,
               "timeout_seconds": 300, "max_photos": 6},              # model: "sonnet" with the cli backend
    "routing": {"enabled": True},
    "journeys": {"enabled": True},
    "assistant": {"enabled": False, "timeout_seconds": 900, "pass_env": [], "allow_insecure": False},
}
# defaults of [sources.mail]: the only source of them (mail.mail_conf reads them too)
MAIL_DEFAULTS = {"port": 993, "folders": ["INBOX"], "sites": ["leboncoin", "seloger", "pap"]}
PROVIDER_PRESETS: dict[str, dict] = {
    "google": {"label": "Google", "issuer": "https://accounts.google.com"},
    "microsoft": {"label": "Microsoft", "tenant": "common",
                  "issuer": "https://login.microsoftonline.com/{tenant}/v2.0"},
    "apple": {"label": "Apple", "issuer": "https://appleid.apple.com", "response_mode": "form_post"},
    "gitlab": {"label": "GitLab", "base_url": "https://gitlab.com", "issuer": "{base_url}"},
    "github": {"label": "GitHub", "issuer": None, "scopes": ["read:user", "user:email"],
               "authorize_url": "https://github.com/login/oauth/authorize",
               "token_url": "https://github.com/login/oauth/access_token", "api_url": "https://api.github.com"},
    "oidc": {"label": "OIDC", "issuer": None},
}
DEFAULT_SCOPES = ["openid", "email", "profile"]


class ConfigError(Exception):
    """Invalid configuration. `errors`: [{"path": "auth.providers.google.client_id", "message": "..."}]."""

    def __init__(self, errors: list[dict]):
        self.errors = list(errors)
        super().__init__("; ".join(f"{e['path'] or '(racine)'} : {e['message']}" for e in self.errors))


# ------------------------------------------------------------------------------------------------ small helpers
def deep_merge(base: dict, over: Mapping) -> dict:
    """`base` updated in place by `over`, table by table (a list or a scalar replaces). Returns `base`."""
    for k, v in over.items():
        if isinstance(v, Mapping) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


_toml_cache: dict[tuple, dict] = {}


def read_toml(path: Path) -> dict:
    """A TOML file, parsed once per (path, mtime); a deep copy is returned."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _toml_cache:
        with open(path, "rb") as f:
            _toml_cache[key] = tomllib.load(f)
    return copy.deepcopy(_toml_cache[key])


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_legacy(doc: Mapping) -> bool:
    """A former config.toml (one file for everything), not an affut.toml."""
    return any(k in doc for k in ("scope", "collect", "captures", "dedup")) or "workplace" in doc.get("paths", {})


_warned: set[str] = set()


def _warn_once(key: str, msg: str, *args) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning(msg, *args)


# ------------------------------------------------------------------------------------------------ validation
_schemas: dict[str, dict] = {}


def schema(name: str) -> dict:
    """app/appart/schema/<name>.schema.json (affut, household)."""
    if name not in _schemas:
        _schemas[name] = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))
    return _schemas[name]


_TYPE_WORDS = {"string": "texte", "integer": "entier", "number": "nombre", "boolean": "booléen", "object": "table",
               "array": "liste", "null": "vide"}
_TYPE_WORDS_EN = {"string": "text", "integer": "integer", "number": "number", "boolean": "boolean", "object": "table",
                  "array": "list", "null": "empty"}


def _err(path: list, message: str) -> dict:
    return {"path": ".".join(str(p) for p in path), "message": message}


def _message(kind: str, value) -> str:
    """The French message of a JSON Schema error, carrying its English version (appart.texts.Bi: the Réglages page
    shows it in the member's language)."""
    from .texts import Bi
    if kind == "type":
        types = value if isinstance(value, list) else [value]
        return Bi("doit être de type " + " ou ".join(_TYPE_WORDS.get(t, t) for t in types),
                  "must be of type " + " or ".join(_TYPE_WORDS_EN.get(t, t) for t in types))
    if kind == "enum":
        listed = ", ".join(json.dumps(v, ensure_ascii=False) for v in value)
        return Bi("doit valoir l'une de ces valeurs : " + listed, "must be one of these values: " + listed)
    v = json.dumps(value, ensure_ascii=False) if kind == "const" else value
    fr, en = {
        "const": lambda: (f"doit valoir {v}", f"must be {v}"),
        "pattern": lambda: ("format invalide", "invalid format"),
        "minLength": lambda: (("ne doit pas être vide", "must not be empty") if value == 1
                              else (f"au moins {value} caractères", f"at least {value} characters")),
        "maxLength": lambda: (f"au plus {value} caractères", f"at most {value} characters"),
        "minimum": lambda: (f"doit être supérieur ou égal à {value}", f"must be greater than or equal to {value}"),
        "maximum": lambda: (f"doit être inférieur ou égal à {value}", f"must be less than or equal to {value}"),
        "exclusiveMinimum": lambda: (f"doit être strictement supérieur à {value}", f"must be greater than {value}"),
        "minItems": lambda: (f"au moins {value} élément(s)", f"at least {value} item(s)"),
        "maxItems": lambda: (f"au plus {value} élément(s)", f"at most {value} item(s)"),
        "uniqueItems": lambda: ("éléments en double", "duplicate items"),
        "minProperties": lambda: ("au moins une entrée", "at least one entry"),
        "required": lambda: ("clé obligatoire absente", "required key missing"),
        "additionalProperties": lambda: ("clé inconnue", "unknown key"),
        "propertyNames": lambda: ("nom de clé invalide", "invalid key name"),
    }.get(kind, lambda: ("valeur invalide", "invalid value"))()
    return Bi(fr, en)


def _extra_keys(instance: Mapping, sch: Mapping) -> list[str]:
    props, pats = sch.get("properties", {}), sch.get("patternProperties", {})
    return [k for k in instance if k not in props and not any(re.search(p, k) for p in pats)]


def _jsonschema_errors(doc, sch: dict) -> list[dict]:
    import jsonschema
    out = []
    for e in jsonschema.Draft202012Validator(sch).iter_errors(doc):
        path = list(e.absolute_path)
        if "propertyNames" in list(e.absolute_schema_path):       # reported on the object, about one of its keys
            out.append(_err(path + [e.instance], _message("propertyNames", None)))
        elif e.validator == "required":
            out += [_err(path + [k], _message("required", None)) for k in e.validator_value if k not in e.instance]
        elif e.validator == "additionalProperties" and e.validator_value is False:
            out += [_err(path + [k], _message("additionalProperties", None)) for k in _extra_keys(e.instance, e.schema)]
        else:
            out.append(_err(path, _message(e.validator, e.validator_value)))
    return out


def _is_type(v, t) -> bool:
    if isinstance(t, list):
        return any(_is_type(v, x) for x in t)
    if t == "null":
        return v is None
    if t == "boolean":
        return isinstance(v, bool)
    if isinstance(v, bool):
        return False
    if t == "integer":
        return isinstance(v, int) or (isinstance(v, float) and v.is_integer())
    if t == "number":
        return isinstance(v, (int, float))
    return isinstance(v, {"string": str, "object": Mapping, "array": list}[t])


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def _mini_errors(v, sch: Mapping, path: list, root: Mapping, out: list) -> None:
    """The subset of JSON Schema that the two schemas use, for a process without the jsonschema package (web/)."""
    if "$ref" in sch:
        target = root
        for part in sch["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        _mini_errors(v, target, path, root, out)
        return
    if "type" in sch and not _is_type(v, sch["type"]):
        out.append(_err(path, _message("type", sch["type"])))
        return
    if "const" in sch and not _same(v, sch["const"]):
        out.append(_err(path, _message("const", sch["const"])))
    if "enum" in sch and not any(_same(v, x) for x in sch["enum"]):
        out.append(_err(path, _message("enum", sch["enum"])))
    for kw in ("oneOf", "anyOf"):
        if kw in sch:
            ok = 0
            for sub in sch[kw]:
                tmp: list = []
                _mini_errors(v, sub, path, root, tmp)
                ok += not tmp
            if (kw == "oneOf" and ok != 1) or (kw == "anyOf" and ok == 0):
                out.append(_err(path, _message(kw, None)))
    if isinstance(v, str):
        if "pattern" in sch and not re.search(sch["pattern"], v):
            out.append(_err(path, _message("pattern", sch["pattern"])))
        if "minLength" in sch and len(v) < sch["minLength"]:
            out.append(_err(path, _message("minLength", sch["minLength"])))
        if "maxLength" in sch and len(v) > sch["maxLength"]:
            out.append(_err(path, _message("maxLength", sch["maxLength"])))
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in sch and v < sch["minimum"]:
            out.append(_err(path, _message("minimum", sch["minimum"])))
        if "maximum" in sch and v > sch["maximum"]:
            out.append(_err(path, _message("maximum", sch["maximum"])))
        if "exclusiveMinimum" in sch and v <= sch["exclusiveMinimum"]:
            out.append(_err(path, _message("exclusiveMinimum", sch["exclusiveMinimum"])))
    if isinstance(v, list):
        if "minItems" in sch and len(v) < sch["minItems"]:
            out.append(_err(path, _message("minItems", sch["minItems"])))
        if "maxItems" in sch and len(v) > sch["maxItems"]:
            out.append(_err(path, _message("maxItems", sch["maxItems"])))
        if sch.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in v}) != len(v):
            out.append(_err(path, _message("uniqueItems", True)))
        if "items" in sch:
            for i, x in enumerate(v):
                _mini_errors(x, sch["items"], path + [i], root, out)
    if isinstance(v, Mapping):
        for k in sch.get("required", ()):
            if k not in v:
                out.append(_err(path + [k], _message("required", None)))
        if "minProperties" in sch and len(v) < sch["minProperties"]:
            out.append(_err(path, _message("minProperties", sch["minProperties"])))
        if "propertyNames" in sch:
            for k in v:
                tmp = []
                _mini_errors(k, sch["propertyNames"], path + [k], root, tmp)
                if tmp:
                    out.append(_err(path + [k], _message("propertyNames", None)))
        props, pats = sch.get("properties", {}), sch.get("patternProperties", {})
        for k, x in v.items():
            if k in props:
                _mini_errors(x, props[k], path + [k], root, out)
            matched = [p for p in pats if re.search(p, k)]
            for p in matched:
                _mini_errors(x, pats[p], path + [k], root, out)
            if k not in props and not matched:
                extra = sch.get("additionalProperties", True)
                if extra is False:
                    out.append(_err(path + [k], _message("additionalProperties", None)))
                elif isinstance(extra, Mapping):
                    _mini_errors(x, extra, path + [k], root, out)


def schema_errors(doc, sch: dict, use_jsonschema: bool | None = None) -> list[dict]:
    """Errors of `doc` against a JSON Schema, [{"path", "message"}] in French, sorted by path. The jsonschema package
    when it is installed (app/), else the built-in subset (same paths, same messages)."""
    if use_jsonschema is None:
        try:
            import jsonschema  # noqa: F401
            use_jsonschema = True
        except ImportError:
            use_jsonschema = False
    if use_jsonschema:
        out = _jsonschema_errors(doc, sch)
    else:
        out = []
        _mini_errors(doc, sch, [], sch, out)
    uniq = {(e["path"], e["message"]): e for e in out}
    return sorted(uniq.values(), key=lambda e: (e["path"], e["message"]))


def _is_local(url: str) -> bool:
    return (urlsplit(url).hostname or "") in LOCAL_HOSTS


def advanced_sections() -> set[str]:
    """Sections that `[advanced.<section>]` may override: those of layers 1 to 3 in Config.raw."""
    out = set(read_toml(DEFAULTS_FILE)) | {"transit", "features", "sources", "journeys"}
    if PACKS_DIR.is_dir():
        for p in PACKS_DIR.glob("*/pack.toml"):
            out |= set(read_toml(p)) - {"pack"}
    return out


def _semantic_errors(doc: Mapping, use_jsonschema: bool | None = None) -> list[dict]:
    errs: list[dict] = []
    srv = doc.get("server", {})
    pu = srv.get("public_url")
    if pu and urlsplit(pu).scheme != "https" and not _is_local(pu):
        errs.append(_err(["server", "public_url"], "https required except on localhost"))
    for key, p in doc.get("auth", {}).get("providers", {}).items():
        base = ["auth", "providers", key]
        if p.get("preset") == "oidc" and not p.get("issuer"):
            errs.append(_err(base + ["issuer"], "key required with the oidc preset"))
        for k in ("issuer", "base_url"):
            url = p.get(k)
            if url and urlsplit(url).scheme != "https" and not (p.get("allow_http_issuer") and _is_local(url)):
                errs.append(_err(base + [k], "https required (allow_http_issuer: localhost only)"))
        if p.get("preset") == "apple":
            errs += [_err(base + [k], "key required with the apple preset") for k in ("team_id", "key_id")
                     if not p.get(k)]
        if "tenant" in p and p.get("preset") != "microsoft":
            errs.append(_err(base + ["tenant"], "only for the microsoft preset"))
    enr = doc.get("enrich", {})
    if enr.get("backend") in ("api", "openai", "openai_compatible") and not enr.get("model"):
        errs.append(_err(["enrich", "model"],
                         f"required with backend = \"{enr['backend']}\" (full model identifier)"))
    reg = doc.get("region", {})
    preset = reg.get("preset", DEFAULTS["region"]["preset"])
    if preset == "custom":
        if not isinstance(reg.get("custom"), Mapping):
            errs.append(_err(["region", "custom"], "table required with preset = \"custom\""))
        else:                                    # §5.2: [region.custom] has the keys of a region.toml (§6.4)
            from . import region as region_mod
            for e in region_mod.validate(dict(reg["custom"])):
                errs.append({"path": "region.custom." + e["path"] if e["path"] else "region.custom",
                             "message": e["message"]})
    elif not (REGIONS_DIR / preset / "region.toml").is_file():
        errs.append(_err(["region", "preset"], f"unknown preset (no regions/{preset}/region.toml)"))
    for i, pack in enumerate(reg.get("packs", [])):
        if not (PACKS_DIR / pack / "pack.toml").is_file():
            errs.append(_err(["region", "packs", i], f"unknown pack (no packs/{pack}/pack.toml)"))
    src = doc.get("sources", {})
    if "mail" in src.get("enabled", []) and "mail" not in src:
        errs.append(_err(["sources", "mail"], "table required when the mail source is enabled"))
    allowed = advanced_sections()
    for k in doc.get("advanced", {}):
        if k not in allowed:
            errs.append(_err(["advanced", k], "unknown section of the algorithm parameters"))
    if "household" in doc:
        from . import household
        packs = reg.get("packs", DEFAULTS["region"]["packs"])
        for e in household.seed_errors(doc["household"], pack_fr="fr" in packs, use_jsonschema=use_jsonschema):
            errs.append({"path": "household." + e["path"] if e["path"] else "household", "message": e["message"]})
    return errs


def validate(doc: Mapping, use_jsonschema: bool | None = None) -> list[dict]:
    """Every error of an affut.toml document (already parsed): schema first, then the cross-key rules."""
    errs = schema_errors(doc, schema("affut"), use_jsonschema)
    if not errs:
        errs = _semantic_errors(doc, use_jsonschema)
    return errs


# ------------------------------------------------------------------------------------------------ the object
@dataclass(frozen=True)
class Deploy:
    raw: dict                  # affut.toml with every default filled in (household and advanced as written)
    public_url: str            # ends with "/"
    prefix: str                # path of public_url, e.g. "/appart/"
    origin: str                # scheme + host + port of public_url
    internal_url: str
    base_dir: Path = field(default=REPO_ROOT, compare=False)          # relative paths of the file start here
    config_path: Path | None = field(default=None, compare=False)     # None: no file, every default
    legacy: bool = field(default=False, compare=False)                # read from a former config.toml
    env: Mapping[str, str] = field(default_factory=dict, compare=False, repr=False)

    # ---- paths
    def path(self, name: str) -> Path:
        """db | dashboard_db | var_dir | data_dir | routing_dir | captures_dir | photos_dir | mail_dir | log_dir |
        cache_dir | backup_dir | capture_config | lock_file | criteria_dir. Variable, then affut.toml, then the default
        (criteria_dir: the folder `criteria/` next to affut.toml, docs/ARCHITECTURE.md §8.4)."""
        if name not in PATH_NAMES:
            raise KeyError(name)
        for i, var in enumerate(PATH_ENV.get(name, ())):
            value = self.env.get(var)
            if value:
                if i:
                    _warn_once(var, "%s is deprecated: use %s", var, PATH_ENV[name][0])
                return Path(value).expanduser()
        value = self.raw["paths"].get(name)
        if value:
            p = Path(value).expanduser()
            return p if p.is_absolute() else (self.base_dir / p).resolve()
        if name == "criteria_dir":
            return (self.base_dir / "criteria").resolve()
        return self.path("var_dir") / UNDER_VAR[name]

    # ---- secrets (environment only, or the two files the server creates)
    def secret(self, name: str) -> str | None:
        value = self.env.get(name)
        return value or None

    def _generated(self, name: str, make) -> str:
        p = self.path("var_dir") / name
        try:
            return p.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            pass
        p.parent.mkdir(parents=True, exist_ok=True)
        value = make()
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:                       # written meanwhile by another process
            return p.read_text(encoding="utf-8").strip()
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value + "\n")
        return value

    def secret_key(self) -> bytes:
        """AFFUT_SECRET_KEY (32 bytes at least), else <var>/secret.key, created once (mode 0600)."""
        value = self.secret("AFFUT_SECRET_KEY")
        if value is not None:
            key = value.encode("utf-8")
            if len(key) < MIN_SECRET_KEY_BYTES:
                raise ConfigError([{"path": "AFFUT_SECRET_KEY",
                                    "message": f"at least {MIN_SECRET_KEY_BYTES} bytes"}])
            return key
        try:
            key = self._generated("secret.key", lambda: secrets.token_urlsafe(48)).encode("utf-8")
        except UnicodeDecodeError:
            key = b""
        if len(key) < MIN_SECRET_KEY_BYTES:          # emptied, cut or corrupt: never sign with it
            raise ConfigError([{"path": str(self.path("var_dir") / "secret.key"),
                                "message": f"at least {MIN_SECRET_KEY_BYTES} bytes (delete the file: "
                                           "a new key will be created, open sessions will be closed)"}])
        return key

    def loose_secret_files(self) -> list[tuple[Path, int]]:
        """The two secret files the server creates (secret.key, service.token) that exist and that someone other than
        their owner can read or write (mode wider than 0600): [(path, mode)]. A secret given by the environment is
        not read from its file, so its file is not reported. Only a warning (§12): the start is never refused."""
        out = []
        for name, var in (("secret.key", "AFFUT_SECRET_KEY"), ("service.token", "AFFUT_SERVICE_TOKEN")):
            if self.secret(var) is not None:
                continue
            p = self.path("var_dir") / name
            try:
                mode = stat.S_IMODE(p.stat().st_mode)
            except OSError:
                continue
            if mode & 0o077:
                out.append((p, mode))
        return out

    def service_token(self) -> str:
        """AFFUT_SERVICE_TOKEN, else <var>/service.token: "afs_" + 43 base64url characters, created once (0600)."""
        return self.secret("AFFUT_SERVICE_TOKEN") or self._generated(
            "service.token", lambda: "afs_" + secrets.token_urlsafe(32))

    # ---- providers, packs, services, region
    def provider(self, key: str) -> dict:
        """The resolved provider `key`: its preset's values, then affut.toml, plus `client_secret` and `private_key`
        from the environment (None when absent) and the `callback_url` to declare at the provider."""
        conf = self.raw["auth"]["providers"][key]
        out = {"key": key, "scopes": list(DEFAULT_SCOPES), "trust_email": False, "allow_http_issuer": False}
        out.update(copy.deepcopy(PROVIDER_PRESETS[conf["preset"]]))
        out.update(copy.deepcopy(conf))
        if isinstance(out.get("issuer"), str):
            out["issuer"] = out["issuer"].format(tenant=out.get("tenant", "common"),
                                                 base_url=str(out.get("base_url", "")).rstrip("/"))
        var = "AFFUT_AUTH_" + key.upper()
        out["client_secret"] = self.secret(var + "_CLIENT_SECRET")
        out["private_key"] = self.secret(var + "_PRIVATE_KEY")
        if out["private_key"] is None and conf.get("private_key_file"):
            p = Path(conf["private_key_file"]).expanduser()
            out["private_key_file"] = str(p if p.is_absolute() else (self.base_dir / p).resolve())
        out["callback_url"] = f"{self.public_url}auth/callback/{key}"
        return out

    def pack_enabled(self, pack: str) -> bool:
        return pack in self.raw["region"]["packs"]

    def service_enabled(self, name: str) -> bool:
        """enrich | routing | journeys | context (the context files: always, when they are built)."""
        if name in ("enrich", "routing", "journeys"):
            return bool(self.raw[name]["enabled"])
        if name == "context":
            return True
        raise KeyError(name)

    def region(self) -> dict:
        """The region description (regions/<preset>/region.toml, or [region.custom]); `packs` and `timezone` are
        those of affut.toml."""
        reg = self.raw["region"]
        if reg["preset"] == "custom":
            out = copy.deepcopy(reg["custom"])
            out.setdefault("id", "custom")
        else:
            out = read_toml(REGIONS_DIR / reg["preset"] / "region.toml")
        out["packs"] = list(reg["packs"])
        out["timezone"] = reg.get("timezone") or out.get("timezone") or "Europe/Paris"
        return out


def local_url(host: str, port: int) -> str:
    """The URL at which a process on this machine reaches a server listening on host:port (a wildcard address is
    reached through the loopback)."""
    host = str(host or "127.0.0.1").strip("[]")
    if host in ("0.0.0.0", "", "*"):
        host = "127.0.0.1"
    elif host == "::":
        host = "::1"
    return f"http://[{host}]:{int(port)}" if ":" in host else f"http://{host}:{int(port)}"


def _resolved(doc: Mapping) -> dict:
    """affut.toml with every default filled in."""
    raw = copy.deepcopy(DEFAULTS)
    rest = {k: v for k, v in doc.items() if k not in ("household", "advanced")}
    deep_merge(raw, rest)
    srv = raw["server"]
    if not srv["public_url"].endswith("/"):
        srv["public_url"] += "/"
    srv.setdefault("internal_url", local_url(srv["host"], srv["port"]))
    srv["internal_url"] = srv["internal_url"].rstrip("/")
    if raw["enrich"]["backend"] == "cli":
        raw["enrich"].setdefault("model", "sonnet")
    if "mail" in raw["sources"]:
        raw["sources"]["mail"] = {**MAIL_DEFAULTS, **raw["sources"]["mail"]}
    if "household" in doc:
        raw["household"] = copy.deepcopy(doc["household"])
    raw["advanced"] = copy.deepcopy(doc.get("advanced", {}))
    return raw


def from_doc(doc: Mapping, base_dir: Path = REPO_ROOT, env: Mapping[str, str] | None = None,
             config_path: Path | None = None, legacy: bool = False) -> Deploy:
    """A Deploy from an affut.toml document already parsed. Raises ConfigError."""
    errors = validate(doc)
    if errors:
        raise ConfigError(errors)
    raw = _resolved(doc)
    pu = raw["server"]["public_url"]
    u = urlsplit(pu)
    return Deploy(raw=raw, public_url=pu, prefix=u.path or "/", origin=f"{u.scheme}://{u.netloc}",
                  internal_url=raw["server"]["internal_url"], base_dir=Path(base_dir), config_path=config_path,
                  legacy=legacy, env=dict(os.environ if env is None else env))


def find_config(env: Mapping[str, str] | None = None) -> Path | None:
    """$AFFUT_CONFIG, ./affut.toml, /etc/affut/affut.toml; then, for the transition, app/config.toml (warning)."""
    env = os.environ if env is None else env
    if env.get(CONFIG_ENV):
        return Path(env[CONFIG_ENV]).expanduser()
    for p in SEARCH_PATHS:
        if p.is_file():
            return p
    if LEGACY_FILE.is_file():
        _warn_once("legacy-file", "no affut.toml: reading the former %s (python -m appart migrate-config)", LEGACY_FILE)
        return LEGACY_FILE
    return None


def load(path: str | Path | None = None, env: Mapping[str, str] | None = None) -> Deploy:
    """The deployment configuration. `path` None: looked for (find_config). Raises ConfigError."""
    env = dict(os.environ if env is None else env)
    p = Path(path).expanduser() if path else find_config(env)
    if p is None:
        return from_doc({}, REPO_ROOT, env)
    try:
        with open(p, "rb") as f:
            doc = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError([{"path": "", "message": f"file not found: {p}"}]) from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError([{"path": "", "message": f"invalid TOML in {p}: {e}"}]) from None
    base = p.resolve().parent
    if is_legacy(doc):
        doc, notes = legacy_to_affut(doc, base)
        for n in notes:
            log.debug("legacy configuration %s: %s", p, n)
        try:
            return from_doc(doc, base, env, p, legacy=True)
        except ConfigError as e:
            # the former file is read as it is (Config.raw); only its converted seed is refused: no seed then
            if not all(x["path"].startswith("household") for x in e.errors):
                raise
            _warn_once(f"legacy-seed:{p}", "legacy configuration %s: household seed ignored (%s)", p, e)
            doc.pop("household")
            return from_doc(doc, base, env, p, legacy=True)
    return from_doc(doc, base, env, p)


_cache: tuple | None = None
_lock = threading.Lock()


def _fingerprint(env: Mapping[str, str]) -> tuple:
    p = find_config(env)
    try:
        stamp = p.stat().st_mtime_ns if p else None
    except OSError:
        stamp = None
    keys = tuple(sorted((k, v) for k, v in env.items()
                        if k.startswith(("AFFUT_", "APPART_")) or k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")))
    return (str(p) if p else None, str(p.resolve()) if p else None, stamp, keys)


def get() -> Deploy:
    """The process's Deploy, loaded again when the environment or the file changed."""
    global _cache
    fp = _fingerprint(os.environ)
    with _lock:
        if _cache is None or _cache[0] != fp:
            _cache = (fp, load())
        return _cache[1]


def reset() -> None:
    global _cache
    with _lock:
        _cache = None


# ------------------------------------------------------------------------------------------------ display
def show(d: Deploy) -> dict:
    """The resolved configuration for `config show`: secrets are never printed, only "set" / "absent"."""
    raw = copy.deepcopy(d.raw)
    providers = {}
    for key in raw["auth"]["providers"]:
        p = d.provider(key)
        for k in ("client_secret", "private_key"):
            p[k] = "***" if p[k] else None
        providers[key] = p
    raw["auth"]["providers"] = providers
    raw["paths"] = {name: str(d.path(name)) for name in PATH_NAMES}
    if "household" in raw:
        raw["household"] = {"destinations": len(raw["household"].get("destinations", [])),
                            "note": "seed copied into the database at the first start, ignored afterwards"}
    names = list(SECRET_VARS) + [f"AFFUT_AUTH_{k.upper()}_{s}" for k in providers
                                 for s in ("CLIENT_SECRET", "PRIVATE_KEY")]
    key_env = (d.raw.get("enrich") or {}).get("api_key_env")         # [enrich] backend openai: the key's variable
    if key_env and key_env not in names:
        names.append(key_env)
    return {"file": str(d.config_path) if d.config_path else None, "legacy": d.legacy,
            "public_url": d.public_url, "prefix": d.prefix, "origin": d.origin, "internal_url": d.internal_url,
            "config": raw, "secrets": {n: "set" if d.secret(n) else "absent" for n in names}}


# ------------------------------------------------------------------------------------------------ TOML output
_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _tkey(k: str) -> str:
    return k if _BARE.match(k) else json.dumps(k, ensure_ascii=False)


def _tval(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("no NaN or infinity in TOML output")
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_tval(x) for x in v if x is not None) + "]"
    if isinstance(v, Mapping):
        return "{ " + ", ".join(f"{_tkey(k)} = {_tval(x)}" for k, x in v.items() if x is not None) + " }"
    raise TypeError(f"cannot write {type(v).__name__} in TOML")


def dump_toml(doc: Mapping, header: str = "") -> str:
    """`doc` as TOML text (None values left out: TOML has no null; the key then takes its default)."""
    lines = [f"# {line}".rstrip() for line in header.splitlines()] if header else []

    def is_aot(v):
        return isinstance(v, list) and v and all(isinstance(x, Mapping) for x in v)

    def table(d: Mapping, name: str, aot: bool = False):
        scalars = [(k, v) for k, v in d.items() if v is not None and not isinstance(v, Mapping) and not is_aot(v)]
        subs = [(k, v) for k, v in d.items() if isinstance(v, Mapping)]
        arrays = [(k, v) for k, v in d.items() if is_aot(v)]
        if name and (aot or scalars or not (subs or arrays)):
            if lines:
                lines.append("")
            lines.append(f"[[{name}]]" if aot else f"[{name}]")
        for k, v in scalars:
            lines.append(f"{_tkey(k)} = {_tval(v)}")
        for k, v in subs:
            table(v, f"{name}.{_tkey(k)}" if name else _tkey(k))
        for k, v in arrays:
            for item in v:
                table(item, f"{name}.{_tkey(k)}" if name else _tkey(k), aot=True)

    table(doc, "")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------ former config.toml
# Display cuts of the former page are not in config.toml: the collection kept 5 m² under the page's surface cut
# (scoring.js DEFAULTS.cuts.surface, capture.CUTS), and the page cut at the enrichment's rent. Migration only.
LEGACY_SURFACE_MARGIN = -5
LEGACY_DEST_WEIGHTS = {"drive": 17, "paris": 18}         # scoring.js DEFAULTS.weights of the two journeys
LEGACY_MAP = {"center": [2.2, 48.94], "zoom": 11, "emphasis_lines": ["RER A", "Transilien J"]}   # page and adapter
LEGACY_DRIVE_MEMBERS = ["p1"]


def absolute(base: Path, value) -> str:
    """`value` made absolute against `base` without following symbolic links (os.path.abspath: `..` and `.` are
    folded as text). Never Path.resolve(): the interpreter of a venv (`.venv/bin/python`) is a link to the system
    interpreter, and running the link's target loses the venv and its packages."""
    p = Path(value).expanduser()
    return os.path.abspath(p if p.is_absolute() else Path(base) / p)


def _abs(base: Path, value) -> str | None:
    return absolute(base, value) if value else None


def _stops_point(gtfs_dir: Path | None, stations: Path | None, parents: list[str], label: str) -> tuple | None:
    """Barycentre of the platforms of `parents` in the GTFS (stops.txt), else of the stations.json entries named
    like `label`. None when neither is readable."""
    if gtfs_dir and (gtfs_dir / "stops.txt").is_file():
        want, pts, tops = set(parents), [], []
        with open(gtfs_dir / "stops.txt", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    pt = (float(r["stop_lat"]), float(r["stop_lon"]))
                except (KeyError, TypeError, ValueError):
                    continue
                if r.get("parent_station") in want and r.get("location_type", "0") in ("", "0"):
                    pts.append(pt)
                elif r.get("stop_id") in want:
                    tops.append(pt)
        pts = pts or tops
        if pts:
            return (round(sum(p[0] for p in pts) / len(pts), 6), round(sum(p[1] for p in pts) / len(pts), 6))
    if stations and stations.is_file() and label:
        try:
            rows = json.loads(stations.read_text(encoding="utf-8")).get("stations", [])
        except (OSError, ValueError):
            rows = []
        pts = [(float(s["lat"]), float(s["lon"])) for s in rows
               if isinstance(s, dict) and label.lower() in str(s.get("name", "")).lower()
               and s.get("lat") is not None and s.get("lon") is not None]
        if pts:
            return (round(sum(p[0] for p in pts) / len(pts), 6), round(sum(p[1] for p in pts) / len(pts), 6))
    return None


def legacy_household(legacy: Mapping, base: Path, notes: list[str]) -> dict:
    """The [household] seed of a former config.toml and of the work-place file of its [paths] (§2.4)."""
    from . import criteria
    scope, enr = legacy.get("scope", {}), legacy.get("enrich", {})
    paths, tr, jr = legacy.get("paths", {}), legacy.get("transit", {}), legacy.get("journeys", {})
    rent_collect, rent_enrich = scope.get("rent_max"), enr.get("rent_max", scope.get("rent_max"))
    surf_collect = scope.get("surface_min")
    surf_enrich = enr.get("surface_min", surf_collect)
    rooms = scope.get("rooms_min")
    budget = {"rent_max": rent_enrich, "rooms_min": rooms,
              "surface_min": None if surf_collect is None else surf_collect - LEGACY_SURFACE_MARGIN}
    collect, enrich = {}, {}
    if rent_collect is not None and rent_enrich is not None:
        collect["rent_max"] = rent_collect - rent_enrich
    if budget["surface_min"] is not None:
        collect["surface_min"] = surf_collect - budget["surface_min"]
        if surf_enrich is not None and surf_enrich != budget["surface_min"]:
            enrich["surface_min"] = surf_enrich - budget["surface_min"]
    if enr.get("rooms_min") is not None and rooms is not None and enr["rooms_min"] != rooms:
        enrich["rooms_min"] = enr["rooms_min"] - rooms
    minutes = tr.get("coverage_iso_minutes")
    if minutes is not None and scope.get("drive_max_store_min") is not None:
        collect["max_minutes"] = scope["drive_max_store_min"] - minutes
    dests = []
    wp_file = _abs(base, paths.get("workplace"))
    w = None
    try:
        w = json.loads(Path(wp_file).read_text(encoding="utf-8")) if wp_file else None
    except FileNotFoundError:
        notes.append(f"no file {wp_file}: no drive destination")
    except (OSError, ValueError) as e:
        notes.append(f"{wp_file} unreadable ({e}): no drive destination")
    if isinstance(w, dict) and w.get("lat") is not None and w.get("lon") is not None:
        dests.append({"id": "drive", "label": str(w.get("commune") or "Travail"), "lat": float(w["lat"]),
                      "lon": float(w["lon"]), "mode": "drive", "members": list(LEGACY_DRIVE_MEMBERS),
                      "max_minutes": minutes, "role": "score"})
    elif w is not None:
        notes.append(f"{wp_file} has no lat / lon: no drive destination")
    parents = list(jr.get("target_parents") or [])
    if parents:
        label = str(jr.get("target_label") or "Transports")
        gtfs = Path(_abs(base, jr["gtfs_dir"])) if jr.get("gtfs_dir") else None
        stations = Path(_abs(base, paths["stations"])) if paths.get("stations") else None
        pt = _stops_point(gtfs, stations, parents, label)
        if pt:
            dests.append({"id": "paris", "label": label, "lat": pt[0], "lon": pt[1], "mode": "transit",
                          "members": [], "max_minutes": None, "role": "score", "transit_stops": parents})
        else:
            notes.append("stops of [journeys] target_parents not found (GTFS and stations.json): "
                         "no paris destination")
    packs = ["fr"] if "energy" in legacy else []
    optional = [c["id"] for c in criteria.registry() if c["kind"] == "optional" and (not c["pack"] or c["pack"] in packs)]
    weights = dict(LEGACY_DEST_WEIGHTS)
    weights.update({c["weight_key"]: c["default_weight"] for c in criteria.registry() if c["weight_key"]})
    zone = ({"kind": "isochrone", "destination": "drive", "minutes": minutes}
            if minutes is not None and any(d["id"] == "drive" for d in dests) else None)
    seed = {
        "schema": 1, "name": "Notre foyer",
        "search": {"zone": zone, "exclude_departments": list(scope.get("exclude_departments", [])),
                   "furnished": bool(scope.get("furnished", False)), "shared": bool(scope.get("shared", False))},
        "budget": budget,
        "margins": {"collect": collect, "enrich": enrich},
        "criteria": {"enabled": optional,
                     "params": {"employer_reserved": {"eligible": False}} if "employer_reserved" in optional else {}},
        "default_weights": weights,
        "map": copy.deepcopy(LEGACY_MAP),
        "prompt_context": "",
        "capture": {"autopilot_sites": []},
        "setup": {"done": True, "done_at": now_utc()},
        "destinations": dests,
    }
    return seed


def legacy_server(url, notes: list[str]) -> dict:
    """[server] from the former [dashboard] url (where the former server listened): host and port, so that the new
    server takes its place and server.internal_url is derived from them; a non-local URL is kept as internal_url."""
    if not url:
        notes.append("set [server] public_url (the address members open) and check [server] host / port")
        return {}
    u = urlsplit(str(url))
    try:
        port = u.port
    except ValueError:
        port = None
    if u.hostname in LOCAL_HOSTS and u.path in ("", "/"):
        out = {"host": u.hostname if u.hostname != "localhost" else "127.0.0.1"}
        if port:
            out["port"] = port
        notes.append(f"[server] host / port taken from the former [dashboard] url {url}: the new server listens where "
                     "the former one did (stop it first), and internal_url is derived from them; to run both side "
                     "by side, change [server] port. Set [server] public_url (the address members open)")
        return out
    notes.append(f"former [dashboard] url {url} is not a local address: kept as [server] internal_url; set [server] "
                 "host / port / public_url")
    return {"internal_url": str(url)}


def legacy_to_affut(legacy: Mapping, base: Path) -> tuple[dict, list[str]]:
    """A former config.toml (paths relative to `base`) as an affut.toml document, every path absolute, without
    [advanced.*] (appart.config.migrate_legacy adds them). Returns (document, notes)."""
    notes: list[str] = []
    P = lambda v: _abs(base, v)  # noqa: E731
    paths, cap, mail, enr = (legacy.get(k, {}) for k in ("paths", "captures", "mail", "enrich"))
    tr, jr = legacy.get("transit", {}), legacy.get("journeys", {})
    out_paths = {}
    if paths.get("db"):
        out_paths["var_dir"] = str(Path(P(paths["db"])).parent)
    if paths.get("stations"):
        out_paths["data_dir"] = str(Path(P(paths["stations"])).parent)
    if tr.get("coverage_iso_file"):
        out_paths["routing_dir"] = str(Path(P(tr["coverage_iso_file"])).parent)
    for k in ("db", "log_dir", "cache_dir", "lock_file"):
        if paths.get(k):
            out_paths[k] = P(paths[k])
    for k, v in (("captures_dir", cap.get("dir")), ("dashboard_db", cap.get("dashboard_db")),
                 ("capture_config", cap.get("capture_config")), ("photos_dir", enr.get("photo_dir")),
                 ("mail_dir", mail.get("dir"))):
        if v:
            out_paths[k] = P(v)
    doc: dict = {"schema": 1, "paths": out_paths}
    server = legacy_server(legacy.get("dashboard", {}).get("url"), notes)
    if server:
        doc["server"] = server
    sources: dict = {"enabled": [s for s in legacy.get("collect", {}).get("sources", []) if s in SOURCES]}
    dropped = [s for s in legacy.get("collect", {}).get("sources", []) if s not in SOURCES]
    if dropped:
        notes.append(f"unknown sources ignored: {', '.join(dropped)}")
    jk = legacy.get("sources", {}).get("jinka", {})
    if jk.get("token_file"):
        sources["jinka"] = {"token_file": P(jk["token_file"])}
    if mail.get("host"):
        m = {k: mail[k] for k in ("host", "port", "tls_hostname", "authserv_id", "folders", "sites") if k in mail}
        if mail.get("env_file"):
            m["env_file"] = P(mail["env_file"])
        sources["mail"] = m
    doc["sources"] = sources
    if enr:
        doc["enrich"] = {"enabled": True, "backend": "cli",
                         **{k: enr[k] for k in ("model", "claude_bin", "per_run_cap", "timeout_seconds", "max_photos")
                            if k in enr}}
    if "enabled" in legacy.get("routing", {}):
        doc["routing"] = {"enabled": bool(legacy["routing"]["enabled"])}
    if "enabled" in jr:
        doc["journeys"] = {"enabled": bool(jr["enabled"])}
    doc["region"] = {"preset": "idf", "packs": ["fr"] if "energy" in legacy else []}
    doc["household"] = legacy_household(legacy, base, notes)
    return doc, notes
