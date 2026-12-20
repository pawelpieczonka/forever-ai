"""Live model discovery, catalogs, per-provider favorites, and new-model detection."""

import json
import logging
import subprocess
import time

from foreverai import claude_code, config

from test_service import FakeClient, env  # noqa: F401  (fixture)


class _FakeProc:
    def __init__(self, stdout: bytes, hang: bool = False):
        self._stdout = stdout
        self._hang = hang
        self.killed = False
        self.inputs = []

    def communicate(self, input=None, timeout=None):
        self.inputs.append(input)
        if self._hang and not self.killed:
            raise subprocess.TimeoutExpired(cmd="claude", timeout=timeout)
        return self._stdout, b""

    def kill(self):
        self.killed = True


def test_claude_list_models_parses_initialize_and_dedupes_default(monkeypatch):
    seen = {}
    payload = json.dumps({
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": "models",
            "response": {
                "models": [
                    {"value": "default", "resolvedModel": "claude-opus-5-5", "displayName": "Default (recommended)",
                     "description": "Use the default model (currently Opus 5.5)", "supportedEffortLevels": ["low", "high"]},
                    {"value": "fable", "resolvedModel": "claude-fable-5-2", "displayName": "Fable",
                     "description": "Fable 5.2 · Most capable · $8/$40 per Mtok",
                     "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
                    {"value": "nova", "resolvedModel": "claude-nova-6-0", "displayName": "Nova",
                     "description": "Experimental model"},
                    {"value": "opus", "resolvedModel": "claude-opus-5-5", "displayName": "Opus",
                     "description": "Opus 5.5 · Best for everyday"},
                    {"value": "haiku", "resolvedModel": "claude-haiku-5-5", "displayName": "Haiku",
                     "description": "Haiku 5.5 · Fastest"},
                ]
            },
        },
    }) + "\n"

    def fake_popen(cmd, **kw):
        seen["cmd"] = cmd
        seen["proc"] = _FakeProc(b"not json\n" + payload.encode("utf-8"))
        return seen["proc"]

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    models = claude_code.list_models("/fake/claude")
    assert [m["id"] for m in models] == ["claude-haiku-5-5", "claude-opus-5-5", "claude-fable-5-2", "claude-nova-6-0"]
    assert [m["name"] for m in models] == ["Haiku 5.5", "Opus 5.5", "Fable 5.2", "Nova 6.0"]
    assert models[2]["alias"] == "fable" and models[2]["efforts"][-1] == "max"
    assert json.loads(seen["proc"].inputs[0].decode())["request"]["subtype"] == "initialize"


def test_claude_list_models_fallbacks_on_errors_and_timeout(monkeypatch):
    def raise_oserror(cmd, **kw):
        raise OSError("missing binary")

    monkeypatch.setattr(subprocess, "Popen", raise_oserror)
    assert claude_code.list_models("/no/such/claude") == []

    proc = _FakeProc(b"", hang=True)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: proc)
    assert claude_code.list_models("/slow/claude", timeout=0.1) == []
    assert proc.killed is True

    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: _FakeProc(b'{"type":"result"}\n'))
    assert claude_code.list_models("/bad/claude") == []


def test_claude_format_model_name():
    assert claude_code.format_model_name("claude-fable-5-2", "Fable", "Fable 5.2 · Most capable") == "Fable 5.2"
    assert claude_code.format_model_name("claude-nova-6-0") == "Nova 6.0"
    assert claude_code.format_model_name("claude-spark-7") == "Spark 7"
    assert claude_code.format_model_name("claude-sonnet-5-5-20261101") == "Sonnet 5.5 (20261101)"
    assert claude_code.format_model_name("custom-id", "Custom") == "Custom"


def test_service_live_claude_models_favorites_and_names(env, monkeypatch):  # noqa: F811
    svc, _, _ = env
    info = {"path": "/opt/claude", "version": "2.1.321", "loggedIn": True, "subscription": "max"}
    monkeypatch.setattr(claude_code, "detect", lambda force=False: info)
    monkeypatch.setattr(claude_code, "_detect_cache", (info, time.time()))
    monkeypatch.setattr(claude_code, "list_models", lambda exe: [
        {"id": "claude-haiku-5-5", "name": "Haiku 5.5", "alias": "haiku", "description": "Fast", "efforts": claude_code.EFFORTS, "image": True, "tools": True, "free": False},
        {"id": "claude-fable-5-2", "name": "Fable 5.2", "alias": "fable", "description": "Top", "efforts": claude_code.EFFORTS, "image": True, "tools": True, "free": False},
        {"id": "claude-nova-6-0", "name": "Nova 6.0", "alias": "nova", "description": "New", "efforts": claude_code.EFFORTS, "image": True, "tools": True, "free": False},
    ])
    svc.store.update(provider="claude_code")
    svc.prewarm_later = lambda: None
    cat = svc.refresh_models("claude_code")
    assert cat["live"] is True and [m["id"] for m in cat["models"]] == ["claude-haiku-5-5", "claude-fable-5-2", "claude-nova-6-0"]
    assert svc.claude_model_name("claude-nova-6-0") == "Nova 6.0"
    assert svc.set_model("claude-nova-6-0") == (True, "Claude model: Nova 6.0")
    assert svc.set_model("nova")[0] is True

    # favorites persist to settings.json and promote in model_choices
    assert svc.set_favorite("claude_code", "claude-fable-5-2", True)[0] is True
    assert config.SettingsStore(svc.store.path).settings.claude_favorites == ["claude-fable-5-2"]
    assert [c["id"] for c in svc.model_choices("claude_code")][0] == "claude-fable-5-2"
    assert svc.set_favorite("claude_code", "claude-fable-5-2", False)[0] is True
    assert config.SettingsStore(svc.store.path).settings.claude_favorites == []


def test_openrouter_catalog_excludes_batch_and_non_text(env):  # noqa: F811
    svc, _, _ = env

    class RichClient(FakeClient):
        def models(self):
            return [
                {"id": "google/gemini-4-neon", "name": "Google: Gemini 4 Neon", "in": 1.0, "out": 4.0, "ctx": 1048576,
                 "tools": True, "image": True, "text": True, "free": False, "created": 1797000000,
                 "description": "Neon model", "batch": False},
                {"id": "google/gemini-4-neon:batch", "name": "Neon batch", "in": 0.5, "out": 2.0, "ctx": 1048576,
                 "tools": True, "image": False, "text": True, "free": False, "created": 1797000000, "batch": True},
                {"id": "acme/music", "name": "Music", "in": 0.0, "out": 0.0, "ctx": 4096,
                 "tools": False, "image": False, "text": False, "free": True, "created": 1797000000, "batch": False},
                {"id": "openrouter/auto", "name": "Auto Router", "in": None, "out": None, "ctx": 200000,
                 "tools": True, "image": False, "text": True, "free": False, "created": 1700000000,
                 "description": "Dynamic router", "batch": False},
            ]

    svc.client_factory = RichClient
    cat = svc.model_catalog("openrouter")
    ids = [m["id"] for m in cat["models"]]
    assert "google/gemini-4-neon" in ids and "openrouter/auto" in ids
    assert "google/gemini-4-neon:batch" not in ids and "acme/music" not in ids
    by_id = {m["id"]: m for m in cat["models"]}
    assert by_id["openrouter/auto"]["price"] == "Dynamic pricing"
    assert by_id["google/gemini-4-neon"]["price"] == "$1.00 / $4.00 per 1M tokens"


def test_new_model_detection_baseline_logging_expiry_and_corrupt_file(env, monkeypatch, caplog):  # noqa: F811
    svc, _, _ = env
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyTEST0000000000000000000xyz")
    state = {
        "rows": [{"id": "gemini-4-argon", "name": "Gemini 4 Argon", "image": True, "tools": True}],
        "fail": False,
    }

    class DynamicGemini:
        def __init__(self, key):
            pass

        def models(self):
            if state["fail"]:
                raise RuntimeError("network down")
            return list(state["rows"])

    svc.gemini_factory = DynamicGemini
    svc._known_models_path.write_text("{corrupt json", encoding="utf-8")

    # first live sync sets baseline silently (no false "new" alert)
    with caplog.at_level(logging.INFO, logger="foreverai.activity"):
        cat1 = svc.refresh_models("gemini")
    assert cat1["newly_detected"] == [] and cat1["new_ids"] == []
    assert not any("New Google Gemini" in r.getMessage() for r in caplog.records)

    rev_before = svc.models_revision("gemini")
    # subsequent sync discovers a new model and logs it
    state["rows"].append({"id": "gemini-4-carbon", "name": "Gemini 4 Carbon", "image": True, "tools": True})
    with caplog.at_level(logging.INFO, logger="foreverai.activity"):
        cat2 = svc.refresh_models("gemini")
    assert cat2["newly_detected"] == ["gemini-4-carbon"]
    assert "gemini-4-carbon" in cat2["new_ids"]
    assert any(m["id"] == "gemini-4-carbon" and m["new"] is True for m in cat2["models"])
    assert svc.models_revision("gemini") > rev_before
    assert any("New Google Gemini model available: Gemini 4 Carbon" in r.getMessage() for r in caplog.records)

    # failure keeps prior cached list intact and records error
    state["fail"] = True
    cat_err = svc.refresh_models("gemini")
    assert "network down" in (cat_err["error"] or "")
    assert {m["id"] for m in cat_err["models"]} >= {"gemini-4-argon", "gemini-4-carbon"}

    # expiry after NEW_MODEL_DAYS (7 days)
    saved = json.loads(svc._known_models_path.read_text(encoding="utf-8"))
    saved["gemini"]["seen"]["gemini-4-carbon"] = time.time() - (8 * 86400)
    svc._known_models_path.write_text(json.dumps(saved), encoding="utf-8")
    assert "gemini-4-carbon" not in svc.model_catalog("gemini")["new_ids"]
