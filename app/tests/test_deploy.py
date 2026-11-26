"""affut.toml loader (appart/deploy.py), layered Config.raw (appart/config.py), `config` and `migrate-config` commands.
docs/ARCHITECTURE.md §5.1, §5.2 and §2.4."""
from __future__ import annotations

import json
import logging
import stat
import tomllib
from pathlib import Path

import pytest

from appart import config, deploy
from appart.cli import main

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent

VALID = """
schema = 1
[server]
public_url = "https://affut.example.org/affut"
[paths]
var_dir = "var"
[auth.providers.google]
preset = "google"
client_id = "abc.apps.example"
[region]
preset = "idf"
packs = ["fr"]
[sources]
enabled = ["bienici", "captures"]
"""


def write(tmp_path: Path, text: str, name: str = "affut.toml") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def errors_of(text: str, tmp_path: Path, **kw) -> list[dict]:
    with pytest.raises(deploy.ConfigError) as e:
        deploy.load(write(tmp_path, text), env={}, **kw)
    return e.value.errors


def paths_of(errs) -> set[str]:
    return {e["path"] for e in errs}


# ------------------------------------------------------------------------------------------------ loading
def test_valid_file_loads(tmp_path):
    d = deploy.load(write(tmp_path, VALID), env={})
    assert d.public_url == "https://affut.example.org/affut/"
    assert d.prefix == "/affut/" and d.origin == "https://affut.example.org"
    assert d.internal_url == "http://127.0.0.1:8767"
    assert d.path("var_dir") == tmp_path / "var"                     # relative to the file
    assert d.path("dashboard_db") == tmp_path / "var" / "dashboard.db"
    assert d.path("routing_dir") == (tmp_path / "routing" / "data").resolve()
    assert d.pack_enabled("fr") and not d.pack_enabled("de")
    assert d.raw["auth"]["session_days"] == 30                       # defaults filled in
    assert d.service_enabled("routing") and not d.service_enabled("enrich")
    assert d.region()["id"] == "idf" and d.region()["timezone"] == "Europe/Paris"


def test_repository_example_is_valid():
    d = deploy.load(REPO / "affut.example.toml", env={})
    assert d.provider("google")["issuer"] == "https://accounts.google.com"
    assert "household" not in d.raw


def test_no_file_gives_the_defaults():
    d = deploy.from_doc({}, env={})
    assert d.public_url == "http://localhost:8767/" and d.prefix == "/"
    assert d.raw["sources"]["enabled"] == ["bienici"]


def test_unknown_key(tmp_path):
    errs = errors_of(VALID + '\n[routing]\nenabled = true\ncolour = "blue"\n', tmp_path)
    assert paths_of(errs) == {"routing.colour"}
    assert errs[0]["message"] == "clé inconnue"
    assert paths_of(errors_of('schema = 1\nservre = 1\n', tmp_path)) == {"servre"}


@pytest.mark.parametrize("url,ok", [("http://affut.example.org/", False), ("https://affut.example.org/", True),
                                    ("http://localhost:8767/", True), ("http://127.0.0.1/", True)])
def test_public_url_https_outside_localhost(tmp_path, url, ok):
    text = f'[server]\npublic_url = "{url}"\n'
    if ok:
        deploy.load(write(tmp_path, text), env={})
    else:
        assert paths_of(errors_of(text, tmp_path)) == {"server.public_url"}


def test_provider_without_client_id(tmp_path):
    errs = errors_of('[auth.providers.google]\npreset = "google"\n', tmp_path)
    assert paths_of(errs) == {"auth.providers.google.client_id"}
    assert errs[0]["message"] == "clé obligatoire absente"


def test_cross_key_rules(tmp_path):
    oidc = '[auth.providers.sso]\npreset = "oidc"\nclient_id = "x"\n'
    assert paths_of(errors_of(oidc, tmp_path)) == {"auth.providers.sso.issuer"}
    http_issuer = oidc + 'issuer = "http://sso.affut.example.org"\n'
    assert paths_of(errors_of(http_issuer, tmp_path)) == {"auth.providers.sso.issuer"}
    local = oidc + 'issuer = "http://localhost:9000"\nallow_http_issuer = true\n'
    deploy.load(write(tmp_path, local), env={})
    apple = '[auth.providers.apple]\npreset = "apple"\nclient_id = "x"\n'
    assert paths_of(errors_of(apple, tmp_path)) == {"auth.providers.apple.team_id", "auth.providers.apple.key_id"}
    assert paths_of(errors_of('[enrich]\nbackend = "api"\n', tmp_path)) == {"enrich.model"}
    assert paths_of(errors_of('[region]\npreset = "atlantis"\n', tmp_path)) == {"region.preset"}
    assert paths_of(errors_of('[region]\npacks = ["zz"]\n', tmp_path)) == {"region.packs.0"}
    assert paths_of(errors_of('[advanced.nothing]\nx = 1\n', tmp_path)) == {"advanced.nothing"}
    assert paths_of(errors_of('[sources]\nenabled = ["mail"]\n', tmp_path)) == {"sources.mail"}
    assert paths_of(errors_of('[auth]\nproviders = {}\n', tmp_path)) == {"auth.providers"}


def test_household_seed_is_validated(tmp_path):
    seed = '[household.budget]\nrent_max = "cher"\n'
    assert paths_of(errors_of(seed, tmp_path)) == {"household.budget.rent_max"}
    dest = ('[household.search]\nzone = { kind = "isochrone", destination = "drive", minutes = 45 }\n'
            '[[household.destinations]]\nid = "drive"\nlabel = "Bureau"\nlat = 48.8\nlon = 2.3\nmode = "car"\nrole = "score"\n')
    assert paths_of(errors_of(dest, tmp_path)) == {"household.destinations.0.mode"}
    nodest = '[household.search]\nzone = { kind = "isochrone", destination = "drive", minutes = 45 }\n'
    assert paths_of(errors_of(nodest, tmp_path)) == {"household.search.zone.destination"}
    crit = '[household.criteria]\nenabled = ["parking", "jacuzzi"]\n'
    assert paths_of(errors_of(crit, tmp_path)) == {"household.criteria.enabled.1"}


BAD_DOCS = [
    {"servre": 1},
    {"server": {"port": "80", "public_url": 3}},
    {"auth": {"providers": {"Bad Key": {"preset": "google", "client_id": "x"}}}},
    {"auth": {"providers": {"g": {"preset": "facebook"}}}},
    {"sources": {"enabled": ["bienici", "bienici", "leboncoin"]}},
    {"enrich": {"max_photos": 99, "per_run_cap": -1}},
    {"auth": {"legacy_basic": {"logins": {"alice": "p3"}}}},
    {"schema": 2, "household": {"budget": {"rent_max": 0}, "search": {"zone": {"kind": "radius", "km": 5}}}},
]


@pytest.mark.parametrize("doc", BAD_DOCS)
def test_builtin_validator_matches_jsonschema(doc):
    """The web venv has no jsonschema package: the built-in subset must give the same paths and messages."""
    pytest.importorskip("jsonschema")
    a = deploy.validate(doc, use_jsonschema=True)
    b = deploy.validate(doc, use_jsonschema=False)
    assert a and a == b


# ------------------------------------------------------------------------------------------------ layers of a value
def test_priority_variable_then_file_then_default(tmp_path):
    with_db = write(tmp_path, '[paths]\nvar_dir = "v"\ndb = "elsewhere/main.db"\n')
    without = write(tmp_path, '[paths]\nvar_dir = "v"\n', "b.toml")
    assert deploy.load(without, env={}).path("db") == tmp_path / "v" / "appart.db"               # default
    assert deploy.load(with_db, env={}).path("db") == tmp_path / "elsewhere" / "main.db"          # file
    env = {"AFFUT_DB": str(tmp_path / "env.db")}
    assert deploy.load(with_db, env=env).path("db") == tmp_path / "env.db"                         # variable
    assert deploy.load(with_db, env={"AFFUT_SERVICE_TOKEN": "afs_x"}).service_token() == "afs_x"


def test_former_appart_names_accepted(tmp_path, caplog):
    p = write(tmp_path, '[paths]\nvar_dir = "v"\n')
    old = {"APPART_DB": str(tmp_path / "a.db"), "APPART_DASHBOARD_DB": str(tmp_path / "d.db"),
           "APPART_GEO_DIR": str(tmp_path / "geo"), "APPART_CAPTURES_DIR": str(tmp_path / "cap"),
           "APPART_CAPTURE_CONFIG": str(tmp_path / "cc.json")}
    deploy._warned.clear()
    with caplog.at_level(logging.WARNING, logger="appart.deploy"):
        d = deploy.load(p, env=old)
        assert d.path("db") == tmp_path / "a.db"
        assert d.path("dashboard_db") == tmp_path / "d.db"
        assert d.path("routing_dir") == tmp_path / "geo"
        assert d.path("captures_dir") == tmp_path / "cap"
        assert d.path("capture_config") == tmp_path / "cc.json"
    assert "APPART_DB is deprecated" in caplog.text
    both = deploy.load(p, env={"APPART_DB": str(tmp_path / "a.db"), "AFFUT_DB": str(tmp_path / "b.db")})
    assert both.path("db") == tmp_path / "b.db"                       # the new name wins


def test_get_follows_the_environment(tmp_path, monkeypatch):
    p = write(tmp_path, '[paths]\nvar_dir = "v"\n')
    monkeypatch.setenv("AFFUT_CONFIG", str(p))
    monkeypatch.delenv("AFFUT_DB", raising=False)
    monkeypatch.delenv("APPART_DB", raising=False)
    deploy.reset()
    try:
        first = deploy.get()
        assert first is deploy.get()                                  # cached
        assert first.path("db") == tmp_path / "v" / "appart.db"
        monkeypatch.setenv("APPART_DB", str(tmp_path / "x.db"))
        assert deploy.get().path("db") == tmp_path / "x.db"           # reloaded: the environment changed
    finally:
        deploy.reset()


def test_secrets(tmp_path):
    d = deploy.load(write(tmp_path, '[paths]\nvar_dir = "v"\n'), env={})
    key = d.secret_key()
    f = tmp_path / "v" / "secret.key"
    assert len(key) >= 32 and f.is_file() and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert d.secret_key() == key                                      # created once
    tok = d.service_token()
    assert tok.startswith("afs_") and len(tok) == 47 and d.service_token() == tok
    assert stat.S_IMODE((tmp_path / "v" / "service.token").stat().st_mode) == 0o600
    short = deploy.load(write(tmp_path, '[paths]\nvar_dir = "v"\n'), env={"AFFUT_SECRET_KEY": "court"})
    with pytest.raises(deploy.ConfigError) as e:
        short.secret_key()
    assert e.value.errors[0]["path"] == "AFFUT_SECRET_KEY"
    assert d.secret("AFFUT_JINKA_TOKEN") is None


def test_loose_secret_files(tmp_path):
    d = deploy.load(write(tmp_path, '[paths]\nvar_dir = "v"\n'), env={})
    assert d.loose_secret_files() == []                               # not created yet
    d.secret_key(), d.service_token()
    assert d.loose_secret_files() == []                               # created 0600
    key, tok = tmp_path / "v" / "secret.key", tmp_path / "v" / "service.token"
    key.chmod(0o644)
    tok.chmod(0o640)
    assert d.loose_secret_files() == [(key, 0o644), (tok, 0o640)]
    key.chmod(0o400)
    assert d.loose_secret_files() == [(tok, 0o640)]                   # read-only by the owner is fine
    env = deploy.load(write(tmp_path, '[paths]\nvar_dir = "v"\n'),
                      env={"AFFUT_SERVICE_TOKEN": "afs_" + "x" * 43})
    assert env.loose_secret_files() == []                             # the file is not the one used
    assert d.secret_key()                                             # a warning only: still usable


def test_provider_presets(tmp_path):
    text = ('[server]\npublic_url = "https://affut.example.org/affut/"\n'
            '[auth.providers.ms]\npreset = "microsoft"\nclient_id = "c"\ntenant = "contoso"\n'
            '[auth.providers.gl]\npreset = "gitlab"\nclient_id = "c"\nbase_url = "https://git.affut.example.org/"\n'
            '[auth.providers.gh]\npreset = "github"\nclient_id = "c"\n')
    d = deploy.load(write(tmp_path, text), env={"AFFUT_AUTH_MS_CLIENT_SECRET": "s3cret"})
    ms = d.provider("ms")
    assert ms["issuer"] == "https://login.microsoftonline.com/contoso/v2.0"
    assert ms["client_secret"] == "s3cret" and ms["scopes"] == ["openid", "email", "profile"]
    assert ms["callback_url"] == "https://affut.example.org/affut/auth/callback/ms"
    assert d.provider("gl")["issuer"] == "https://git.affut.example.org"
    gh = d.provider("gh")
    assert gh["issuer"] is None and gh["scopes"] == ["read:user", "user:email"] and gh["client_secret"] is None
    shown = json.dumps(deploy.show(d), ensure_ascii=False)
    assert "s3cret" not in shown and '"AFFUT_AUTH_MS_CLIENT_SECRET": "set"' in shown


def test_dump_toml_round_trip():
    doc = {"schema": 1, "a": {"x": "é \"q\"", "n": None, "l": [1, 2], "t": {"k": 1.5}},
           "b": {"rows": [{"id": "x", "v": True}, {"id": "y", "v": False}]}, "c.d": {"k": [{"z": 1}]}}
    back = tomllib.loads(deploy.dump_toml(doc, "header"))
    assert back == {"schema": 1, "a": {"x": "é \"q\"", "l": [1, 2], "t": {"k": 1.5}},
                    "b": {"rows": [{"id": "x", "v": True}, {"id": "y", "v": False}]}, "c.d": {"k": [{"z": 1}]}}


# ------------------------------------------------------------------------------------------------ Config.raw
def test_layered_raw_keeps_the_former_sections(tmp_path):
    seed = ('[household.budget]\nrent_max = 1500\nsurface_min = 50\nrooms_min = 2\n'
            '[household.search]\nzone = { kind = "isochrone", destination = "d_k3f9zq2m", minutes = 40 }\n'
            '[[household.destinations]]\nid = "d_k3f9zq2m"\nlabel = "Bureau"\nlat = 48.85\nlon = 2.35\n'
            'mode = "drive"\nmax_minutes = 40\nrole = "score"\n'
            '[advanced.dedup]\nnear_m = 800\n[advanced.routing]\nscript = "tools/drive.py"\n')
    c = config.load_config(write(tmp_path, VALID + seed))
    raw = c.raw
    assert c.household.source == "seed"
    assert raw["scope"] == {"rent_max": 1500, "surface_min": 50, "rooms_min": 2, "furnished": False, "shared": False,
                            "exclude_departments": [], "drive_max_store_min": 50}
    assert raw["enrich"]["rent_max"] == 1500 and "surface_eff" not in raw          # no effective surface
    assert raw["dedup"]["programme_recent_year"] == 2012
    assert raw["transit"]["coverage_iso_minutes"] == 40 and "Châtelet-les-Halles" in raw["transit"]["hubs"]
    assert raw["dedup"]["near_m"] == 800 and raw["dedup"]["surface_pct"] == 0.02
    assert raw["routing"]["script"] == str(tmp_path / "tools" / "drive.py")
    assert raw["energy"]["prefer_stated"] is True                    # pack fr
    assert raw["collect"]["sources"] == ["bienici", "captures"]
    assert raw["captures"]["dashboard_db"] == str(tmp_path / "var" / "dashboard.db")
    assert raw["paths"]["stations"] == str((tmp_path / "data" / "stations.json").resolve())
    assert "target_parents" not in raw["journeys"]                   # no transit destination
    assert c.workplace == {"lat": 48.85, "lon": 2.35}                # the driving destination, not a file
    assert c.base == config.APP_DIR


def test_without_pack_fr(tmp_path):
    c = config.load_config(write(tmp_path, '[region]\npacks = []\n'))
    assert "energy" not in c.raw
    assert c.household.settings["criteria"]["enabled"] == []


def test_app_runs_without_any_config_file(tmp_path, monkeypatch):
    """No affut.toml and no app/config.toml: every default (the app suite must not need app/config.toml)."""
    monkeypatch.delenv("AFFUT_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(deploy, "SEARCH_PATHS", (Path("affut.toml"),))
    monkeypatch.setattr(deploy, "LEGACY_FILE", tmp_path / "absent" / "config.toml")
    monkeypatch.setenv("AFFUT_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    assert deploy.find_config() is None
    c = config.load_config()
    assert c.deploy.config_path is None and c.household.source == "default"
    assert "rent_max" not in c.raw["scope"]                          # null budget: no cut
    assert not (tmp_path / "dashboard.db").exists()                  # read only


def test_former_config_is_read_as_it_is(tmp_path):
    src = tmp_path / "app" / "config.toml"
    src.parent.mkdir()
    src.write_text((REPO / "scripts" / "demo" / "legacy_config.toml").read_text(encoding="utf-8"), encoding="utf-8")
    c = config.load_config(src)
    assert c.deploy.legacy and c.household is None
    assert c.raw == tomllib.loads(src.read_text(encoding="utf-8"))
    assert c.deploy.path("db") == (tmp_path / "var" / "appart.db").resolve()
    assert c.deploy.path("dashboard_db") == (tmp_path / "var" / "dashboard.db").resolve()


# ------------------------------------------------------------------------------------------------ migrate-config
def former_installation(tmp_path: Path) -> Path:
    """The demo's former config.toml (scripts/demo/legacy_config.toml) in <tmp>/app/config.toml, with a work place and a small GTFS."""
    src = tmp_path / "app" / "config.toml"
    src.parent.mkdir()
    src.write_text((REPO / "scripts" / "demo" / "legacy_config.toml").read_text(encoding="utf-8"), encoding="utf-8")
    data = tmp_path / "data"
    (data / "raw" / "gtfs" / "x").mkdir(parents=True)
    (data / "workplace.json").write_text(json.dumps({"lat": 48.9, "lon": 2.1, "commune": "Ville-Exemple"}))
    (data / "raw" / "gtfs" / "x" / "stops.txt").write_text(
        "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
        "IDFM:474151,Gare A,48.861,2.347,1,\n"
        "IDFM:9001,Quai A,48.862,2.346,0,IDFM:474151\n"
        "IDFM:9002,Quai B,48.858,2.348,0,IDFM:71264\n"
        "IDFM:9003,Ailleurs,48.0,2.0,0,IDFM:1\n", encoding="utf-8")
    return src


def test_migrate_config_then_config_check(tmp_path, capsys):
    src = former_installation(tmp_path)
    out = tmp_path / "affut.toml"
    assert main(["migrate-config", "--from", str(src), "--out", str(out)]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert main(["--config", str(out), "config", "check"]) == 0
    assert "ok:" in capsys.readouterr().out
    assert main(["migrate-config", "--from", str(src), "--out", str(out)]) == 1        # never overwritten
    doc = tomllib.loads(out.read_text(encoding="utf-8"))
    dests = {d["id"]: d for d in doc["household"]["destinations"]}
    assert dests["drive"] == {"id": "drive", "label": "Ville-Exemple", "lat": 48.9, "lon": 2.1, "mode": "drive",
                              "members": ["p1"], "max_minutes": 45, "role": "score"}
    assert dests["paris"]["transit_stops"] == ["IDFM:474151", "IDFM:71264"] and dests["paris"]["members"] == []
    assert (dests["paris"]["lat"], dests["paris"]["lon"]) == (48.86, 2.347)          # barycentre of the platforms
    assert doc["household"]["map"] == {"center": [2.2, 48.94], "zoom": 11, "emphasis_lines": ["RER A", "Transilien J"]}
    assert sorted(doc["household"]["criteria"]["enabled"]) == sorted(
        ["parking", "rent_cap", "employer_reserved", "energy_cost"])
    assert doc["advanced"]["journeys"]["service_date"] == "20261117"


def test_migrated_file_gives_the_same_raw(tmp_path):
    """Every value of the former config.toml is found again in Config.raw of the migrated affut.toml."""
    src = former_installation(tmp_path)
    out = tmp_path / "affut.toml"
    assert main(["migrate-config", "--from", str(src), "--out", str(out)]) == 0
    before = config.load_config(src)
    after = config.load_config(out)
    diffs = []

    def walk(a, b, section):
        for k, v in a.items():
            if isinstance(v, dict) and isinstance(b.get(k), dict):
                walk(v, b[k], f"{section}.{k}" if section else k)
            elif config._norm(section, k, v, before.base) != b.get(k, "<absent>"):
                diffs.append((section, k, v, b.get(k, "<absent>")))
    walk(before.raw, after.raw, "")
    assert diffs == []


def test_internal_url_follows_server_host_and_port():
    assert deploy.from_doc({"server": {"port": 8800}}, env={}).internal_url == "http://127.0.0.1:8800"
    assert deploy.from_doc({"server": {"host": "10.0.0.5", "port": 9000}}, env={}).internal_url == "http://10.0.0.5:9000"
    assert deploy.from_doc({"server": {"host": "0.0.0.0"}}, env={}).internal_url == "http://127.0.0.1:8767"
    assert deploy.from_doc({"server": {"host": "::", "port": 81}}, env={}).internal_url == "http://[::1]:81"
    assert deploy.from_doc({"server": {"port": 81, "internal_url": "http://web:81/"}}, env={}).internal_url \
        == "http://web:81"


def test_migrated_server_takes_host_and_port_of_the_former_dashboard(tmp_path):
    src = former_installation(tmp_path)
    src.write_text(src.read_text(encoding="utf-8").replace("127.0.0.1:8767", "127.0.0.1:8790"), encoding="utf-8")
    doc, notes = config.migrate_legacy(src)
    assert doc["server"] == {"host": "127.0.0.1", "port": 8790}         # no hard-coded internal_url
    assert deploy.from_doc(doc, tmp_path, env={}).internal_url == "http://127.0.0.1:8790"
    assert any("[server] host / port taken from" in n for n in notes)
    assert any("migrate-formulas" in n for n in notes)
    notes = []
    assert deploy.legacy_server("https://example.org/affut/", notes) == {"internal_url": "https://example.org/affut/"}


def test_migrate_config_resolves_paths_from_the_file_never_the_current_directory(tmp_path, monkeypatch):
    src = former_installation(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    doc, _ = config.migrate_legacy(Path("..") / "app" / "config.toml")
    assert doc["paths"]["db"] == str((tmp_path / "var" / "appart.db").resolve())
    assert all(not str(v).startswith(str(elsewhere)) for v in doc["paths"].values())
    copy = tmp_path / "rehearsal" / "copy" / "config.toml"           # a copy elsewhere: --base names the former app/
    copy.parent.mkdir(parents=True)
    copy.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    assert config.migrate_legacy(copy)[0]["paths"]["db"] == str((tmp_path / "rehearsal" / "var" / "appart.db").resolve())
    out = tmp_path / "affut.toml"
    assert main(["migrate-config", "--from", str(copy), "--base", str(tmp_path / "app"), "--out", str(out)]) == 0
    assert tomllib.loads(out.read_text(encoding="utf-8"))["paths"]["db"] == str((tmp_path / "var" / "appart.db").resolve())


def test_retired_section_is_explained(tmp_path):
    src = former_installation(tmp_path)
    src.write_text(src.read_text(encoding="utf-8") + "\n[surface_eff]\nextra_wc_m2 = 1.5\n", encoding="utf-8")
    _, notes = config.migrate_legacy(src)
    n = next(n for n in notes if "[surface_eff]" in n)
    assert "frozen legacy data" in n and "examples/criteria/surface_ponderee" in n


def test_a_venv_interpreter_is_never_replaced_by_the_target_of_its_link(tmp_path, capsys):
    """[advanced.routing] python keeps <venv>/bin/python: resolving the link would run the system interpreter,
    without the venv's packages, and routing would fall back to straight-line estimates."""
    import os
    import sys
    from appart import setupcli
    src = former_installation(tmp_path)
    venv = tmp_path / "routing" / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    os.symlink(sys.executable, venv / "bin" / "python")
    (tmp_path / "routing" / "drive.py").write_text("", encoding="utf-8")
    out = tmp_path / "affut.toml"
    assert main(["migrate-config", "--from", str(src), "--out", str(out)]) == 0
    doc = tomllib.loads(out.read_text(encoding="utf-8"))
    assert doc["advanced"]["routing"]["python"] == str(venv / "bin" / "python")
    cfg = config.load_config(str(out))
    assert cfg.raw["routing"]["python"] == str(venv / "bin" / "python")
    rows = next(s for s in setupcli.status(str(out))["steps"] if s["id"] == "region")["rows"]
    assert not any("routing" in r["text"] for r in rows if r["status"] != "done"), rows
    (venv / "pyvenv.cfg").unlink()                                   # what a resolved interpreter looks like
    rows = next(s for s in setupcli.status(str(out))["steps"] if s["id"] == "region")["rows"]
    assert any(r["status"] == "todo" and "not the python of a venv" in r["text"] and "straight-line" in r["text"]
               for r in rows), rows
