"""llm.py: the single entry point for model calls. Never a real call: the subprocess and the HTTP transport are fakes."""
import base64
import json
import logging
import subprocess

import pytest

from appart import enrich, llm

KEY = "sk-ant-test-0123456789"
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["n", "label"],
          "properties": {"n": {"type": "integer", "minimum": 0, "maximum": 9},
                         "label": {"type": "string", "maxLength": 10},
                         "tags": {"type": "array", "maxItems": 3, "items": {"type": "string", "minLength": 1}},
                         "minimum": {"type": "object", "properties": {"x": {"type": "number"}}}}}


@pytest.fixture
def api(cfg, monkeypatch):
    cfg.raw["enrich"].update(enabled=True, backend="api", model="claude-sonnet-5-5")
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(llm.subprocess, "run", lambda *a, **k: pytest.fail("no subprocess with the api backend"))
    return cfg


class Transport:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def __call__(self, body, key, timeout):
        self.calls.append((body, key, timeout))
        if self.exc:
            raise self.exc
        return self.resp


def message(text, stop="end_turn"):
    return {"model": "claude-sonnet-5-5-20261101", "stop_reason": stop, "content": [{"type": "text", "text": text}]}


def test_api_request_shape_and_answer(api, tmp_path):
    img = tmp_path / "photo_1.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    t = Transport(message('{"n": 2, "label": "ok"}'))
    res = llm.call(api, system="sys", prompt="the prompt", schema=SCHEMA, images=[img], read_tool=True, transport=t)
    assert (res.structured, res.model_resolved, res.reads_ok, res.error) == ({"n": 2, "label": "ok"}, "claude-sonnet-5-5-20261101", 1, None)
    body, key, timeout = t.calls[0]
    assert key == KEY and timeout == 300.0 and body["model"] == "claude-sonnet-5-5" and body["system"] == "sys"
    content = body["messages"][0]["content"]
    assert content[0]["source"] == {"type": "base64", "media_type": "image/png", "data": base64.standard_b64encode(img.read_bytes()).decode()}
    assert content[-1] == {"type": "text", "text": "the prompt"}
    sent = body["output_config"]["format"]
    assert sent["type"] == "json_schema"
    dumped = json.dumps(sent["schema"])
    for kw in ('"maximum"', '"maxLength"', '"maxItems"', '"minLength"'):
        assert kw not in dumped
    assert "minimum" in sent["schema"]["properties"]                    # a property NAME is not a keyword
    assert sent["schema"]["properties"]["minimum"]["additionalProperties"] is False
    assert SCHEMA["properties"]["n"]["maximum"] == 9                      # the caller's schema is left untouched
    assert KEY not in json.dumps(body)


def test_api_errors_stop_or_fail_without_the_key(api, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(llm.LLMStop) as e:
        llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(exc=llm.ApiError(401, f"invalid x-api-key {KEY}")))
    assert "401" in str(e.value) and KEY not in str(e.value)
    with pytest.raises(enrich.EnrichStop):                               # the same class for every caller
        llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(exc=llm.ApiError(429, "rate limited")))
    res = llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(exc=llm.ApiError(500, "overloaded")))
    assert res.error.startswith("API error 500") and res.structured is None
    assert llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(exc=TimeoutError())).error == "timeout"
    assert llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(message("", "refusal"))).error == "API: refusal"
    assert "max_tokens" in llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(message('{"n"', "max_tokens"))).error
    assert llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=Transport(message("not json"))).error == "API: answer is not JSON"
    assert KEY not in caplog.text


def test_api_without_key_stops(api, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    t = Transport(message("{}"))
    with pytest.raises(llm.LLMStop, match="ANTHROPIC_API_KEY"):
        llm.call(api, system="s", prompt="p", schema=SCHEMA, transport=t)
    assert t.calls == []


def test_enrich_through_the_api_attaches_the_photos(api, conn, tmp_path):
    from test_enrich import good_answer
    from conftest import record
    img = tmp_path / "photo_1.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 40)
    t = Transport(message(json.dumps(good_answer())))
    listing = dict(record(), id=1, source="bienici", _hash="h", _mode="full")
    orig = llm.call

    def via_fake(*a, **kw):
        return orig(*a, **dict(kw, transport=t))

    import unittest.mock as m
    with m.patch.object(llm, "call", via_fake):
        res, n = enrich.attempt(api, listing, photos=lambda cfg_, l: [img])
    assert n == 1 and res.reads_ok == 1 and res.error is None and res.structured["bedrooms"]["value"] == 2
    prompt = t.calls[0][0]["messages"][0]["content"][-1]["text"]
    assert "attached to this request" in prompt and "photo 1: photo_1.jpg" in prompt and "Read tool" not in prompt
    assert t.calls[0][0]["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"


# ---- cli backend -------------------------------------------------------------------------------------------------------
class Run:
    def __init__(self, stdout="", stderr="", code=0, exc=None):
        self.out, self.calls, self.exc = subprocess.CompletedProcess([], code, stdout, stderr), [], exc

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self.exc:
            raise self.exc
        return self.out


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def test_cli_stream_counts_reads_and_hides_the_api_key(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    cfg.raw["enrich"]["enabled"] = True
    run = Run(stream({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Read"}]}},
                     {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
                     {"type": "result", "result": "", "structured_output": {"n": 1, "label": "x"},
                      "modelUsage": {"claude-sonnet-x": {}}}))
    res = llm.call(cfg, system="sys", prompt="p", schema=SCHEMA, workdir=tmp_path, read_tool=True, run=run)
    assert (res.structured, res.reads_ok, res.tools_used, res.model_resolved) == ({"n": 1, "label": "x"}, 1, ["Read"], "claude-sonnet-x")
    cmd, kw = run.calls[0]
    assert "ANTHROPIC_API_KEY" not in kw["env"] and kw["cwd"] == str(tmp_path) and kw["input"] == "p"
    assert cmd[cmd.index("--tools") + 1] == "Read" and "--verbose" in cmd and cmd[cmd.index("--output-format") + 1] == "stream-json"


def test_cli_errors(cfg, tmp_path):
    cfg.raw["enrich"]["enabled"] = True
    call = lambda run, **kw: llm.call(cfg, system="s", prompt="p", schema=SCHEMA, workdir=tmp_path, run=run, **kw)  # noqa: E731
    with pytest.raises(llm.LLMStop, match="usage limit"):
        call(Run(stderr="Claude usage limit reached", code=1), read_tool=True)
    with pytest.raises(llm.LLMStop, match="not runnable"):
        call(Run(exc=FileNotFoundError("claude")), read_tool=True)
    assert call(Run(exc=subprocess.TimeoutExpired("claude", 1)), read_tool=True).error == "timeout"
    assert call(Run(stdout="garbage", code=2), read_tool=True).error.startswith("no result from the CLI (exit 2)")
    assert call(Run(stdout=json.dumps({"is_error": True, "result": "boom"})), read_tool=False).error == "CLI error: boom"
    with pytest.raises(llm.LLMStop):
        call(Run(stdout=json.dumps({"is_error": True, "result": "x", "api_error_status": 401})), read_tool=False)
    ok = call(Run(stdout=json.dumps({"structured_output": {"n": 3, "label": "y"}, "modelUsage": {"m": {}}})), read_tool=False)
    assert (ok.structured, ok.model_resolved, ok.error) == ({"n": 3, "label": "y"}, "m", None)


def test_unknown_backend_is_a_configuration_error(cfg):
    cfg.raw["enrich"].update(enabled=True, backend="grpc")
    with pytest.raises(llm.LLMConfigError, match="enrich.backend"):
        llm.settings(cfg)


@pytest.mark.parametrize("cmd", ["enrich", "duel-reasons", "answer-notes"])
def test_commands_stop_cleanly_when_the_model_is_off(cfg, monkeypatch, capsys, cmd):
    """[enrich] enabled = false: exit 0 and one line; neither the model, nor the dashboard, nor the database."""
    from appart import cli
    cfg.raw["enrich"]["enabled"] = False
    monkeypatch.setattr(cli, "load_config", lambda path=None: cfg)
    monkeypatch.setattr(llm, "call", lambda *a, **kw: pytest.fail("model called"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("subprocess started"))
    assert cli.main([cmd]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out == [f"{cmd}: model disabled ([enrich] enabled = false in affut.toml), nothing to do"]


def test_dedup_never_asks_the_model_about_photos_when_it_is_off(cfg, conn, monkeypatch):
    """dedupcmd: kind_ai 0 (no budget for the model) when [enrich] enabled = false, whatever [dedup] kind_ai says."""
    from appart import dedupcmd
    from appart.features import gallery
    cfg.raw["enrich"]["enabled"] = False
    cfg.raw["dedup"].update(fetch_photos=True, kind_ai=True)
    seen = {}
    monkeypatch.setattr(gallery, "refresh", lambda *a, **kw: {})
    monkeypatch.setattr(gallery, "refresh_crops", lambda *a, **kw: {})
    monkeypatch.setattr(gallery, "refresh_kinds", lambda conn_, cfg_, ai_budget=0, **kw: seen.setdefault("ai", ai_budget) or {})
    monkeypatch.setattr(dedupcmd.photohash, "hash_pending", lambda *a, **kw: {"listings": 0})
    dedupcmd.run(conn, cfg, fetch=True, gallery_budget=None)
    assert seen["ai"] == 0
    cfg.raw["enrich"]["enabled"] = True
    seen.clear()
    dedupcmd.run(conn, cfg, fetch=True, gallery_budget=None)
    assert seen["ai"] is None


def test_cli_read_tool_is_confined_to_the_photo_folder(cfg, tmp_path):
    """docs/ARCHITECTURE.md §12.2: the model has no tool but Read, and Read only under the listing's photo folder (the
    CLI's only way to see an image); never a writing, shell or network tool."""
    st = llm.settings(cfg)
    work = tmp_path / "photos" / "42"
    cmd = llm.cli_command(st, "sys", SCHEMA, read_tool=True, stream=True, workdir=work)
    assert cmd[cmd.index("--tools") + 1] == "Read"
    assert cmd[cmd.index("--allowedTools") + 1] == f"Read(/{work}/**)" and cmd.count("--allowedTools") == 1
    denied = cmd[cmd.index("--disallowedTools") + 1].split(",")
    for tool in ("Bash", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Agent", "Task"):
        assert tool in denied
    for flag in ("--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in cmd
    for bad in ("--add-dir", "--dangerously-skip-permissions", "bypassPermissions", "--mcp-config"):
        assert bad not in cmd
    none = llm.cli_command(st, "sys", SCHEMA, read_tool=False, stream=False)
    assert none[none.index("--tools") + 1] == "" and "--allowedTools" not in none and "--disallowedTools" in none
    for bad in (None, "", "/", "relative/dir", tmp_path / "a*b", tmp_path / "a)b"):
        with pytest.raises(ValueError):
            llm.cli_command(st, "sys", SCHEMA, read_tool=True, stream=True, workdir=bad)


def test_cli_call_with_read_tool_but_no_folder_never_runs(cfg):
    cfg.raw["enrich"]["enabled"] = True
    run = Run(stream({"type": "result", "result": "", "structured_output": {"n": 1, "label": "x"}}))
    with pytest.raises(ValueError):
        llm.call(cfg, system="s", prompt="p", schema=SCHEMA, workdir=None, read_tool=True, run=run)
    assert run.calls == []


# ---- openai backend ----------------------------------------------------------------------------------------------------
OKEY = "sk-test-openai-0123456789"


@pytest.fixture
def oai(cfg, monkeypatch):
    cfg.raw["enrich"].update(enabled=True, backend="openai", model="gpt-test", base_url="https://llm.example.org/v1/",
                             api_key_env="AFFUT_TEST_LLM_KEY")
    monkeypatch.setenv("AFFUT_TEST_LLM_KEY", OKEY)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(llm.subprocess, "run", lambda *a, **k: pytest.fail("no subprocess with the openai backend"))
    return cfg


class OTransport:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, body, timeout))
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(out, Exception):
            raise out
        return out


def completion(text, finish="stop"):
    return {"model": "gpt-test-2026-11-01", "choices": [{"finish_reason": finish,
                                                          "message": {"role": "assistant", "content": text}}]}


def test_openai_request_shape_and_answer(oai, tmp_path):
    img = tmp_path / "photo_1.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 20)
    t = OTransport(completion('{"n": 2, "label": "ok"}'))
    res = llm.call(oai, system="sys", prompt="the prompt", schema=SCHEMA, images=[img], read_tool=True, transport=t)
    assert (res.structured, res.model_resolved, res.reads_ok, res.error) == ({"n": 2, "label": "ok"}, "gpt-test-2026-11-01", 1, None)
    url, headers, body, timeout = t.calls[0]
    assert url == "https://llm.example.org/v1/chat/completions" and timeout == 300.0
    assert headers == {"authorization": f"Bearer {OKEY}"} and body["model"] == "gpt-test"
    assert body["messages"][0] == {"role": "system", "content": "sys"} and body["messages"][1]["role"] == "user"
    parts = body["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "the prompt"}
    data = base64.standard_b64encode(img.read_bytes()).decode()
    assert parts[1] == {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}
    rf = body["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["name"] == "answer" and rf["json_schema"]["strict"] is False
    assert '"maxLength"' not in json.dumps(rf) and OKEY not in json.dumps(body)
    # without read_tool the pictures are not attached (same rule as the api backend)
    llm.call(oai, system="s", prompt="p", schema=SCHEMA, images=[img], transport=t)
    assert len(t.calls[1][2]["messages"][1]["content"]) == 1


def test_openai_local_server_without_key(oai, monkeypatch):
    monkeypatch.delenv("AFFUT_TEST_LLM_KEY")
    oai.raw["enrich"]["base_url"] = "http://localhost:11434/v1"
    t = OTransport(completion('{"n": 1, "label": "x"}'))
    res = llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=t)
    assert res.structured == {"n": 1, "label": "x"} and res.error is None
    assert t.calls[0][0] == "http://localhost:11434/v1/chat/completions" and t.calls[0][1] == {}


def test_openai_default_endpoint_without_key_stops(oai, monkeypatch):
    monkeypatch.delenv("AFFUT_TEST_LLM_KEY")
    del oai.raw["enrich"]["base_url"]
    t = OTransport(completion("{}"))
    with pytest.raises(llm.LLMStop, match="AFFUT_TEST_LLM_KEY"):
        llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=t)
    assert t.calls == []


def test_openai_answer_outside_the_schema_is_an_error(oai):
    for text in ('{"n": 12, "label": "ok"}', '{"label": "ok"}', '{"n": 1, "label": "far too long a label"}'):
        res = llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=OTransport(completion(text)))
        assert res.structured is None and res.error.startswith("schema: ")
    res = llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=OTransport(completion("not json")))
    assert res.error == "API: answer is not JSON"
    res = llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=OTransport(completion('{"n"', "length")))
    assert "max_tokens" in res.error


def test_openai_errors(oai, caplog):
    caplog.set_level(logging.DEBUG)
    call = lambda t: llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=t)  # noqa: E731
    with pytest.raises(llm.LLMStop) as e:
        call(OTransport(llm.ApiError(401, f"Incorrect API key provided: {OKEY}")))
    assert "401" in str(e.value) and OKEY not in str(e.value)
    with pytest.raises(llm.LLMStop):
        call(OTransport(llm.ApiError(429, "slow down")))
    with pytest.raises(llm.LLMStop):
        call(OTransport(llm.ApiError(400, "You exceeded your current quota: rate limit")))
    res = call(OTransport(llm.ApiError(500, "server error")))
    assert res.error.startswith("API error 500") and res.structured is None
    assert call(OTransport(llm.ApiError(None, "ConnectionRefusedError"))).error.startswith("API error")
    assert call(OTransport(TimeoutError())).error == "timeout"
    assert OKEY not in caplog.text


def test_openai_retries_without_json_schema_when_refused(oai):
    t = OTransport(llm.ApiError(400, "response_format json_schema is not supported"), completion('{"n": 1, "label": "x"}'))
    res = llm.call(oai, system="s", prompt="p", schema=SCHEMA, transport=t)
    assert res.structured == {"n": 1, "label": "x"} and len(t.calls) == 2
    assert t.calls[1][2]["response_format"] == {"type": "json_object"}


def test_openai_compatible_synonym_and_mandatory_model(oai):
    oai.raw["enrich"]["backend"] = "openai_compatible"
    st = llm.settings(oai)
    assert (st.backend, st.base_url, st.api_key_env) == ("openai", "https://llm.example.org/v1", "AFFUT_TEST_LLM_KEY")
    del oai.raw["enrich"]["model"]
    with pytest.raises(llm.LLMConfigError, match="enrich.model"):
        llm.settings(oai)


def test_validate_without_jsonschema(monkeypatch):
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__",
                        lambda name, *a, **k: (_ for _ in ()).throw(ImportError(name)) if name == "jsonschema" else real(name, *a, **k))
    assert llm.validate({"n": 1, "label": "x"}, SCHEMA) is None
    assert llm.validate({"n": 12, "label": "x"}, SCHEMA)


def test_config_show_never_prints_the_openai_key(tmp_path):
    from appart import deploy
    p = tmp_path / "affut.toml"
    p.write_text('[enrich]\nenabled = true\nbackend = "openai"\nmodel = "gpt-test"\n'
                 'base_url = "http://localhost:11434/v1"\napi_key_env = "AFFUT_TEST_LLM_KEY"\n', encoding="utf-8")
    sentinel, other = "sk-SENTINEL-must-not-show-1", "sk-SENTINEL-must-not-show-2"
    d = deploy.load(p, env={"OPENAI_API_KEY": sentinel, "AFFUT_TEST_LLM_KEY": other})
    shown = json.dumps(deploy.show(d), ensure_ascii=False)
    assert sentinel not in shown and other not in shown
    assert '"OPENAI_API_KEY": "set"' in shown and '"AFFUT_TEST_LLM_KEY": "set"' in shown
    bad = tmp_path / "bad.toml"
    bad.write_text('[enrich]\nbackend = "openai"\napi_key_env = "lower-case"\n', encoding="utf-8")
    with pytest.raises(deploy.ConfigError):
        deploy.load(bad, env={})
