"""Nothing documented is left unwired: every environment variable named by the documentation or the example files,
and every key of the configuration schemas, is read by some code.

A variable counts as read when a code file names it as a whole string literal (Python) or expands it (`$VAR`,
`${VAR`) in a shell script, a unit or compose.yaml. The masking list `deploy.SECRET_VARS` does not count: a
variable listed there and nowhere else is announced but never used (the former AFFUT_JINKA_TOKEN). A schema key
counts as read when its name appears as a string literal in the code that consumes that file (the page's scripts
included: they read the household settings and the criteria definitions).
"""
from __future__ import annotations

import io
import json
import re
import tokenize
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

DOCUMENTING = ["docs/CONFIGURATION.md", "deploy/affut.env.example", ".env.example", "affut.example.toml",
               "app/appart/defaults.toml", "docs/INSTALL.md", "docs/INSTALL-WITH-AN-AGENT.md", "docs/SOURCES.md",
               "docs/SECURITY.md", "docs/ARCHITECTURE.md", "docs/REGION.md", "docs/CUSTOMIZE.md"]
VAR_RE = re.compile(r"\b(?:AFFUT|APPART)_[A-Z0-9_]*[A-Z0-9]\b|\b(?:ANTHROPIC|OPENAI)_API_KEY\b")
# AFFUT_AUTH_<KEY>_CLIENT_SECRET: the name is built from the provider key (deploy.Deploy.provider)
TEMPLATED = re.compile(r"^AFFUT_AUTH_[A-Z0-9]+_(CLIENT_SECRET|PRIVATE_KEY)$")


def _code_files():
    for pattern in ("app/appart/**/*.py", "web/dash/**/*.py", "deploy/*.py", "scripts/**/*.py", "app/tools/**/*.py",
                    "web/tests/browser_check*.py", "extension/tests/e2e/*.py"):
        yield from REPO.glob(pattern)


def _shell_files():
    for pattern in ("deploy/*.sh", "deploy/*.yaml", "deploy/Dockerfile", "deploy/systemd/*", "scripts/*.sh"):
        yield from REPO.glob(pattern)


def _literals(path: Path) -> list[tuple[int, str]]:
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline):
        if tok.type == tokenize.STRING:
            body = tok.string.lstrip("rbuRBUfF")
            out.append((tok.start[0], body.strip("'\"")))
    return out


def _secret_vars_lines(path: Path) -> set[int]:
    """Lines of the `SECRET_VARS = (...)` assignment of deploy.py (the masking list)."""
    if path.name != "deploy.py" or path.parent.name != "appart":
        return set()
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines, 1) if l.startswith("SECRET_VARS"))
    end = start
    while ")" not in lines[end - 1]:
        end += 1
    return set(range(start, end + 1))


def documented_vars() -> set[str]:
    names = set()
    for rel in DOCUMENTING:
        names |= set(VAR_RE.findall((REPO / rel).read_text(encoding="utf-8")))
    return names


def read_vars() -> set[str]:
    found = set()
    for p in _code_files():
        skip = _secret_vars_lines(p)
        for line, lit in _literals(p):
            if line not in skip and VAR_RE.fullmatch(lit):
                found.add(lit)
            if lit in ("_CLIENT_SECRET", "_PRIVATE_KEY") and line not in skip:
                found.add("template" + lit)
    for p in _shell_files():
        found |= set(re.findall(r"\$\{?((?:AFFUT|APPART)_[A-Z0-9_]+)", p.read_text(encoding="utf-8")))
    return found


def test_every_documented_environment_variable_is_read():
    read = read_vars()
    orphans = []
    for v in sorted(documented_vars()):
        m = TEMPLATED.match(v)
        if m:
            if "template_" + m.group(1) not in read:
                orphans.append(v)
        elif v not in read:
            orphans.append(v)
    assert orphans == [], f"documented but read by no code: {orphans}"


def test_the_masking_list_alone_does_not_count_as_a_read():
    from appart import deploy
    read = read_vars()
    assert set(deploy.SECRET_VARS) <= read | {"OPENAI_API_KEY"}, set(deploy.SECRET_VARS) - read


# ------------------------------------------------------------------------------------------------ schema keys
SCHEMAS = {
    # schema: the code that consumes the file it describes
    "affut.schema.json": ("app/appart/**/*.py", "web/dash/**/*.py"),
    "household.schema.json": ("app/appart/**/*.py", "web/dash/**/*.py", "web/static/js/**/*.js"),
    "criterion.schema.json": ("app/appart/**/*.py", "web/dash/**/*.py", "web/static/js/**/*.js"),
}
# keys accepted for compatibility only and documented as ignored (each with its reason)
IGNORED = {
    ("criterion.schema.json", "takes_over"): "deprecated, ignored with a warning by `criteria check`",
    ("criterion.schema.json", "takes_over.answers"): "deprecated, see takes_over",
}


def _walk(node: dict, path: list[str]):
    for k, v in (node.get("properties") or {}).items():
        yield path + [k], v
        yield from _walk(v, path + [k])
        if isinstance(v.get("items"), dict):
            yield from _walk(v["items"], path + [k])
    extra = node.get("additionalProperties")
    if isinstance(extra, dict):
        yield from _walk(extra, path + ["<key>"])
    for d in (node.get("$defs") or {}).values():
        yield from _walk(d, path)


def test_every_schema_key_is_read_by_some_code():
    orphans = []
    for name, globs in SCHEMAS.items():
        schema = json.loads((REPO / "app/appart/schema" / name).read_text(encoding="utf-8"))
        code = "\n".join(p.read_text(encoding="utf-8") for g in globs for p in REPO.glob(g))
        for path, _ in _walk(schema, []):
            dotted = ".".join(path)
            if (name, dotted) in IGNORED:
                continue
            if not re.search(r"""["']%s["']|\.%s\b""" % (re.escape(path[-1]), re.escape(path[-1])), code):
                orphans.append(f"{name}: {dotted}")
    assert orphans == [], f"schema keys read by no code: {orphans}"


def test_every_key_of_the_example_file_is_in_the_schema():
    import tomllib
    from appart import deploy
    doc = tomllib.loads((REPO / "affut.example.toml").read_text(encoding="utf-8"))
    assert deploy.validate(doc) == []
