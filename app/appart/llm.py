"""The single entry point for model calls (enrich, duel-reasons, answer-notes, photo kinds).

Three backends, chosen by `[enrich] backend` of affut.toml (docs/ARCHITECTURE.md §5.2):
  - "cli": the Claude Code CLI in headless mode (`claude -p`), on the subscription: the subprocess, its flags and
    the parsing of its output are those the callers used before (one view-only tool `Read` confined to a working
    directory, or no tool at all; no settings, no MCP server, no session). ANTHROPIC_API_KEY is removed from its
    environment.
  - "api": the Messages API with ANTHROPIC_API_KEY, through the `anthropic` SDK when it is installed, else plain
    urllib. The answer is constrained by structured outputs (`output_config.format` json_schema); the pictures go in
    the request itself (base64 image blocks) instead of being opened with a tool. Imported lazily, never called by
    the tests (a fake `transport` is injected).
  - "openai" (synonym "openai_compatible"): any OpenAI-compatible chat completions endpoint (`[enrich] base_url`,
    api.openai.com by default; a local Ollama / vLLM / LM Studio server works too), plain urllib. The key is read
    from the variable named by `[enrich] api_key_env` (OPENAI_API_KEY by default); a local server may need none.
    The answer is always validated here against the caller's schema, whatever the server enforced.

`[enrich] enabled = false` (the default of a fresh install): no command calls the model; each caller checks
`enabled(cfg)` and returns cleanly with `DISABLED` as its "stopped" reason, before starting any subprocess.
`backend = "api"` or `"openai"` without `model` is a configuration error (LLMConfigError, a deploy.ConfigError).
The API key is never logged nor put in an error message.
"""
from __future__ import annotations

import base64
import copy
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .deploy import ConfigError

log = logging.getLogger("appart.llm")

DISABLED = "enrich désactivé"
API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
API_MAX_TOKENS = 16000
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_KEY_ENV = "OPENAI_API_KEY"
DEFAULT_TIMEOUTS = {"enrich": 300.0, "duel_reasons": 180.0, "answer_notes": 180.0}

# what a usage limit, a login or a key problem looks like in an error text: the run stops, nothing is stored
STOP_MARKERS = ("usage limit", "limit reached", "rate limit", "out of extra usage", "/login", "not logged in",
                "invalid api key", "authentication", "oauth token", "credit balance")
_CLI_COMMON = ["--restricted",                          # file tools confined to the working directory, user settings ignored
               "--safe-mode",                           # no CLAUDE.md, skills, plugins, hooks, MCP servers
               "--strict-mcp-config",
               "--permission-mode", "dontAsk",
               "--permission-prompts", "none",          # anything that would prompt is denied
               "--disable-slash-commands",
               "--no-session-persistence"]


class LLMStop(Exception):
    """Usage limit, login or key problem, or the model disabled: stop the whole run cleanly, store nothing."""


class LLMConfigError(ConfigError):
    """[enrich] is not usable as configured (backend "api" without model, unknown backend)."""


@dataclass
class Result:
    structured: object = None
    text: str = ""
    model_resolved: str | None = None
    reads_ok: int = 0                   # cli: Read calls that succeeded; api, openai: pictures attached
    duration_s: float = 0.0
    error: str | None = None
    tools_used: list = field(default_factory=list)


@dataclass(frozen=True)
class Settings:
    enabled: bool
    backend: str                        # cli | api | openai
    model: str | None
    claude_bin: str
    timeout: float
    section: str = "enrich"
    base_url: str = OPENAI_BASE_URL     # openai only
    api_key_env: str = OPENAI_KEY_ENV   # openai only: the NAME of the variable holding the key


# ---- configuration ---------------------------------------------------------------------------------------------------
def _deploy(cfg):
    d = getattr(cfg, "deploy", None)
    if d is not None:
        return d
    try:
        from . import deploy
        return deploy.get()
    except Exception:  # noqa: BLE001 - no readable deploy: the conservative values below apply
        return None


def enrich_conf(cfg) -> dict:
    """`[enrich]` as the callers see it: cfg.raw["enrich"] (config.py copies enabled / backend / model there), and for
    a Config built without them (an old config.toml, the tests) the values of the deploy; enabled False when nothing
    says otherwise."""
    conf = dict(cfg.raw.get("enrich") or {})
    if "enabled" not in conf or "backend" not in conf:
        d = _deploy(cfg)
        base = ((d.raw.get("enrich") if d is not None else None) or {})
        conf.setdefault("enabled", bool(base.get("enabled", False)))
        conf.setdefault("backend", base.get("backend", "cli"))
        if not conf.get("model") and base.get("model"):
            conf["model"] = base["model"]
    if conf.get("backend") in ("openai", "openai_compatible") and not ("base_url" in conf and "api_key_env" in conf):
        d = _deploy(cfg)        # a Config built without config.py's layer 4: take them from the deploy
        base = ((d.raw.get("enrich") if d is not None else None) or {})
        for k in ("base_url", "api_key_env"):
            if k not in conf and base.get(k):
                conf[k] = base[k]
    return conf


def enabled(cfg) -> bool:
    return bool(enrich_conf(cfg).get("enabled", False))


def settings(cfg, section: str = "enrich") -> Settings:
    """The call settings of one caller (`section`: enrich | duel_reasons | answer_notes). With the cli backend the
    section's own `model` and `timeout_seconds` apply ("sonnet" by default); with the api and openai backends every
    caller uses the `[enrich] model` (a full model id, mandatory). "openai_compatible" is read as "openai"."""
    e = enrich_conf(cfg)
    backend = e.get("backend") or "cli"
    if backend == "openai_compatible":
        backend = "openai"
    if backend not in ("cli", "api", "openai"):
        raise LLMConfigError([{"path": "enrich.backend",
                               "message": f"\"cli\", \"api\" or \"openai\", not {backend!r}"}])
    sec = e if section == "enrich" else (cfg.raw.get(section) or {})
    if backend in ("api", "openai"):
        model = e.get("model")
        if not model:
            raise LLMConfigError([{"path": "enrich.model",
                                   "message": f"required with backend = \"{backend}\" (full model identifier)"}])
    else:
        model = sec.get("model") or "sonnet"
    timeout = float(sec.get("timeout_seconds", DEFAULT_TIMEOUTS.get(section, 300.0)))
    base_url = str(e.get("base_url") or OPENAI_BASE_URL).rstrip("/")
    return Settings(bool(e.get("enabled", False)), backend, model, e.get("claude_bin") or "claude", timeout, section,
                    base_url, e.get("api_key_env") or OPENAI_KEY_ENV)


# ---- cli backend -----------------------------------------------------------------------------------------------------
# Never available, whatever --tools says: writing, shell, network, sub-agents, searching the disk (§12.2).
CLI_DENIED_TOOLS = ("Bash", "PowerShell", "Edit", "MultiEdit", "Write", "NotebookEdit", "WebFetch", "WebSearch",
                    "Agent", "Task", "Glob", "Grep")


def read_scope(workdir) -> str:
    """The only folder the Read tool may open: the temporary photo folder of the listing being read. Refuses a
    missing, relative or root folder (the CLI would then confine Read to the whole disk)."""
    if not workdir:
        raise ValueError("read_tool needs the listing's photo folder as workdir")
    p = Path(workdir)
    if not p.is_absolute() or p == Path(p.anchor) or any(c in str(p) for c in "*?[]{}(),\n"):
        raise ValueError(f"read_tool: unsuitable photo folder {str(p)!r}")
    return str(p)


def cli_command(st: Settings, system: str, schema: dict, read_tool: bool, stream: bool, workdir=None) -> list[str]:
    """Flags checked against `claude --help` (2.1.x). `read_tool`: the built-in set reduced to Read, allowed only
    under `workdir` (the photo folder of the listing: the CLI has no other way to look at an image), else no tool at
    all; writing, shell and network tools are denied in both cases (§12.2). `stream`: stream-json (every event, to
    count the Read calls) rather than one json result."""
    if read_tool:
        tools = ["--tools", "Read", "--allowedTools", f"Read(/{read_scope(workdir)}/**)"]
    else:
        tools = ["--tools", ""]
    return [st.claude_bin, "-p", "--model", st.model or "sonnet",
            "--output-format", "stream-json" if stream else "json", *(["--verbose"] if stream else []),
            "--json-schema", json.dumps(schema),
            "--system-prompt", system,
            *tools, "--disallowedTools", ",".join(CLI_DENIED_TOOLS),
            *_CLI_COMMON]


def _stop_in(text: str) -> bool:
    low = str(text).lower()
    return any(m in low for m in STOP_MARKERS)


def parse_stream(p) -> Result:
    """stream-json output of the CLI: tools used, Read calls that succeeded, the final `result` event."""
    res = Result()
    final, pending = None, {}
    for line in p.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        content = (ev.get("message") or {}).get("content") if isinstance(ev.get("message"), dict) else None
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                pending[block.get("id")] = block.get("name")
                res.tools_used.append(block.get("name"))
            elif block.get("type") == "tool_result" and pending.get(block.get("tool_use_id")) == "Read":
                if not block.get("is_error"):
                    res.reads_ok += 1
        if ev.get("type") == "result":
            final = ev
    if final is None:
        blob = (p.stderr or p.stdout or "")[-400:]
        if _stop_in(blob):
            raise LLMStop(blob.strip()[:300])
        res.error = f"no result from the CLI (exit {p.returncode}): {blob.strip()[:200]}"
        return res
    res.text = str(final.get("result") or "")
    res.model_resolved = next(iter(final.get("modelUsage") or {}), None)
    if final.get("is_error"):
        status = final.get("api_error_status")
        if status in (401, 403, 429) or _stop_in(res.text):
            raise LLMStop(f"{status or ''} {res.text[:300]}".strip())
        res.error = f"CLI error: {res.text[:300]}"
        return res
    res.structured = final.get("structured_output")
    return res


def parse_json(p) -> Result:
    """json output of the CLI (one result object; the calls without tool)."""
    try:
        final = json.loads(p.stdout)
    except ValueError:
        blob = (p.stderr or p.stdout or "")[-400:]
        if _stop_in(blob):
            raise LLMStop(blob.strip()[:300]) from None
        return Result(error=f"no result from the CLI (exit {p.returncode})")
    if not isinstance(final, dict):
        return Result(error=f"no result from the CLI (exit {p.returncode})")
    text = str(final.get("result") or "")
    if final.get("is_error"):
        if final.get("api_error_status") in (401, 403, 429) or _stop_in(text):
            raise LLMStop(text[:300])
        return Result(text=text, error=f"CLI error: {text[:200]}")
    return Result(structured=final.get("structured_output"), text=text,
                  model_resolved=next(iter(final.get("modelUsage") or {}), None))


def _call_cli(st: Settings, system, prompt, schema, workdir, read_tool, stream, run) -> Result:
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY",)}   # subscription, no API key
    t0 = time.monotonic()
    try:
        cmd = cli_command(st, system, schema, read_tool, stream, workdir)
        p = (run or subprocess.run)(cmd, input=prompt,
                                    capture_output=True, text=True, cwd=str(workdir or "/"), timeout=st.timeout, env=env)
    except subprocess.TimeoutExpired:
        return Result(error="timeout", duration_s=round(time.monotonic() - t0, 1))
    except OSError as e:
        raise LLMStop(f"claude CLI not runnable: {e}") from None
    res = parse_stream(p) if stream else parse_json(p)
    res.duration_s = round(time.monotonic() - t0, 1)
    return res


# ---- api backend -----------------------------------------------------------------------------------------------------
class ApiError(Exception):
    """An HTTP error of the Messages API (`status` None: no answer at all). The message never holds the key."""

    def __init__(self, status: int | None, message: str):
        self.status = status
        super().__init__(message)


_UNSUPPORTED = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength", "maxLength",
                "minItems", "maxItems", "uniqueItems", "pattern", "format")


def api_schema(schema: dict) -> dict:
    """The schema as structured outputs accept it: numeric / length / array-size constraints removed (the answer is
    validated against the full schema afterwards anyway), every object closed (additionalProperties false)."""
    def clean(node):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k in _UNSUPPORTED:
                    continue
                if k in ("properties", "$defs", "definitions") and isinstance(v, dict):
                    out[k] = {name: clean(sub) for name, sub in v.items()}       # names, not keywords
                else:
                    out[k] = clean(v)
            if out.get("type") == "object" or (isinstance(out.get("type"), list) and "object" in out["type"]):
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node
    return clean(copy.deepcopy(schema))


_MEDIA = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}


def _image_block(path) -> dict | None:
    p = Path(path)
    media = _MEDIA.get(p.suffix.lower())
    if media is None:
        return None
    try:
        data = base64.standard_b64encode(p.read_bytes()).decode("ascii")
    except OSError:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


def request_body(st: Settings, system: str, prompt: str, schema: dict, images=()) -> tuple[dict, int]:
    """(Messages API request body, number of pictures attached)."""
    blocks = [b for b in (_image_block(x) for x in images) if b is not None]
    body = {"model": st.model, "max_tokens": API_MAX_TOKENS, "system": system,
            "messages": [{"role": "user", "content": [*blocks, {"type": "text", "text": prompt}]}],
            "output_config": {"format": {"type": "json_schema", "schema": api_schema(schema)}}}
    return body, len(blocks)


def _sdk_transport(body: dict, key: str, timeout: float) -> dict:
    import anthropic     # lazy: only with backend = "api", and only when installed
    client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=2)
    params = {k: v for k, v in body.items() if k != "output_config"}
    try:
        msg = client.messages.create(**params, extra_body={"output_config": body["output_config"]})
    except anthropic.APIStatusError as e:
        raise ApiError(e.status_code, _api_message(getattr(e, "body", None)) or type(e).__name__) from None
    except anthropic.APITimeoutError:
        raise TimeoutError("timeout") from None
    except anthropic.APIConnectionError as e:
        raise ApiError(None, type(e).__name__) from None
    return msg.model_dump()


def _api_message(body) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or "")[:300]
    return ""


def _urllib_transport(body: dict, key: str, timeout: float) -> dict:
    import urllib.error
    import urllib.request
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-api-key": key, "anthropic-version": API_VERSION,
                                          "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 - fixed https URL
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = _api_message(json.loads(e.read().decode("utf-8", "replace")))
        except (ValueError, OSError):
            msg = ""
        raise ApiError(e.code, msg or f"HTTP {e.code}") from None
    except TimeoutError:
        raise
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise TimeoutError("timeout") from None
        raise ApiError(None, type(e.reason).__name__ if e.reason else "URLError") from None


def default_transport():
    try:
        import anthropic  # noqa: F401
        return _sdk_transport
    except ImportError:
        return _urllib_transport


def _call_api(st: Settings, system, prompt, schema, images, transport) -> Result:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise LLMStop("ANTHROPIC_API_KEY absent (backend api)")
    body, n_images = request_body(st, system, prompt, schema, images)
    t0 = time.monotonic()
    try:
        resp = (transport or default_transport())(body, key, st.timeout)
    except TimeoutError:
        return Result(error="timeout", duration_s=round(time.monotonic() - t0, 1))
    except ApiError as e:
        msg = str(e).replace(key, "***")
        if e.status in (401, 403, 429) or _stop_in(msg):
            raise LLMStop(f"{e.status or ''} {msg[:300]}".strip()) from None
        return Result(error=f"API error {e.status or ''}: {msg[:200]}".replace("  ", " "),
                      duration_s=round(time.monotonic() - t0, 1))
    res = Result(duration_s=round(time.monotonic() - t0, 1), model_resolved=(resp or {}).get("model"),
                 reads_ok=n_images)
    texts = [b.get("text") or "" for b in (resp or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "text"]
    res.text = texts[0] if texts else ""
    stop = (resp or {}).get("stop_reason")
    if stop == "refusal":
        res.error = "API: refusal"
        return res
    if stop == "max_tokens":
        res.error = "API: answer cut (max_tokens)"
        return res
    try:
        res.structured = json.loads(res.text)
    except ValueError:
        res.error = "API: answer is not JSON"
    return res


# ---- openai backend --------------------------------------------------------------------------------------------------
def openai_request_body(st: Settings, system: str, prompt: str, schema: dict, images=()) -> tuple[dict, int]:
    """(chat completions request body, number of pictures attached). Pictures as data URLs after the text."""
    blocks = [b for b in (_image_block(x) for x in images) if b is not None]
    parts = [{"type": "text", "text": prompt}] + [
        {"type": "image_url", "image_url": {"url": f"data:{b['source']['media_type']};base64,{b['source']['data']}"}}
        for b in blocks]
    body = {"model": st.model, "max_tokens": API_MAX_TOKENS,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": parts}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "answer", "schema": api_schema(schema), "strict": False}}}
    return body, len(blocks)


def _openai_message(body) -> str:
    if isinstance(body, dict):
        return _api_message(body) or str(body.get("message") or body.get("detail") or "")[:300]
    return ""


def openai_transport(url: str, headers: dict, body: dict, timeout: float) -> dict:
    """POST `body` as JSON to `url` with urllib; ApiError on an HTTP or network error, TimeoutError on a timeout."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={**headers, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 - URL from the operator's config
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except OSError:
            raw = ""
        try:
            msg = _openai_message(json.loads(raw))
        except ValueError:
            msg = raw[:300]
        raise ApiError(e.code, msg or f"HTTP {e.code}") from None
    except TimeoutError:
        raise
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise TimeoutError("timeout") from None
        raise ApiError(None, type(e.reason).__name__ if e.reason else "URLError") from None
    except ValueError:
        raise ApiError(None, "answer is not JSON") from None


def validate(doc, schema: dict) -> str | None:
    """First error of `doc` against the caller's full schema, None when valid (jsonschema, else the built-in subset)."""
    try:
        import jsonschema
    except ImportError:
        from .deploy import schema_errors
        errs = schema_errors(doc, schema, use_jsonschema=False)
        return f"{errs[0]['path']}: {errs[0]['message']}" if errs else None
    errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(doc), key=lambda e: [str(x) for x in e.path])
    if not errs:
        return None
    where = "/".join(str(x) for x in errs[0].path)
    return f"{where}: {errs[0].message}" if where else errs[0].message


def _call_openai(st: Settings, system, prompt, schema, images, transport) -> Result:
    key = os.environ.get(st.api_key_env) or None
    if key is None and st.base_url == OPENAI_BASE_URL:
        raise LLMStop(f"{st.api_key_env} absent (backend openai)")
    url = f"{st.base_url}/chat/completions"
    headers = {"authorization": f"Bearer {key}"} if key else {}      # a local server may need no key
    body, n_images = openai_request_body(st, system, prompt, schema, images)
    send = transport or openai_transport
    t0 = time.monotonic()
    try:
        try:
            resp = send(url, headers, body, st.timeout)
        except ApiError as e:
            low = str(e).lower()
            if e.status != 400 or not ("response_format" in low or "json_schema" in low):
                raise
            log.info("openai backend: the server refused response_format json_schema, retrying with json_object")
            body = dict(body, response_format={"type": "json_object"})
            resp = send(url, headers, body, st.timeout)
    except TimeoutError:
        return Result(error="timeout", duration_s=round(time.monotonic() - t0, 1))
    except ApiError as e:
        msg = str(e).replace(key, "***") if key else str(e)
        if e.status in (401, 403, 429) or _stop_in(msg):
            raise LLMStop(f"{e.status or ''} {msg[:300]}".strip()) from None
        return Result(error=f"API error {e.status or ''}: {msg[:200]}".replace("  ", " "),
                      duration_s=round(time.monotonic() - t0, 1))
    resp = resp if isinstance(resp, dict) else {}
    res = Result(duration_s=round(time.monotonic() - t0, 1), model_resolved=resp.get("model"), reads_ok=n_images)
    choices = resp.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    msg = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    res.text = str(msg.get("content") or "")
    if msg.get("refusal"):
        res.error = "API: refusal"
        return res
    if choice.get("finish_reason") == "length":
        res.error = "API: answer cut (max_tokens)"
        return res
    try:
        structured = json.loads(res.text)
    except ValueError:
        res.error = "API: answer is not JSON"
        return res
    problem = validate(structured, schema)                            # the original schema, not the stripped one
    if problem:
        res.error = f"schema: {problem}"[:300]
        return res
    res.structured = structured
    return res


# ---- the entry point -------------------------------------------------------------------------------------------------
def call(cfg, *, system: str, prompt: str, schema: dict, section: str = "enrich", workdir=None, images=(),
         read_tool: bool = False, stream: bool | None = None, run=None, transport=None) -> Result:
    """One model call. `images`: picture files of the request (cli: listed in the prompt and opened with Read inside
    `workdir`; api, openai: attached to the request). `run`: stand-in for subprocess.run, `transport`: for the HTTP call
    (tests). Raises LLMStop (disabled, usage limit, login, key) and LLMConfigError."""
    st = settings(cfg, section)
    if not st.enabled:
        raise LLMStop(DISABLED)
    if st.backend == "api":
        return _call_api(st, system, prompt, schema, images if read_tool else (), transport)
    if st.backend == "openai":
        return _call_openai(st, system, prompt, schema, images if read_tool else (), transport)
    return _call_cli(st, system, prompt, schema, workdir, read_tool, read_tool if stream is None else stream, run)
