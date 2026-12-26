from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from porcaria import providers
from porcaria.config import load_config
from porcaria.daemon import server, supervisor
from porcaria.pipeline import dictate
from porcaria.pipeline.ask import ASK_SYSTEM
from porcaria.shellout import Completed
from porcaria.sinks.base import SinkResult
from porcaria.sinks.fazerei import executor, prompt, run_task
from porcaria.sinks.secret import prompt as secret_prompt


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("PORCARIA_PROFILE", "travel")
    monkeypatch.delenv("OPENROUTER_API_KEY_FILE", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return load_config(user_file=tmp_path / "missing")


@pytest.fixture
def recording(monkeypatch):
    monkeypatch.setattr(dictate.recorder, "is_recording", lambda: True)
    monkeypatch.setattr(dictate.recorder, "stop", lambda: b"wav")
    monkeypatch.setattr(
        dictate, "get_asr", lambda *_: SimpleNamespace(transcribe=lambda wav: "hello")
    )
    delivered = []

    def copy(self, transcript, cleaned):
        delivered.append(cleaned or transcript)
        return SinkResult(ok=True)

    monkeypatch.setattr(dictate.ClipboardSink, "handle", copy)
    return delivered


def test_raw_dictation_offline_and_cleanup_fallback(cfg, recording, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("unexpected network call")

    monkeypatch.setattr(httpx.Client, "send", no_network)
    with monkeypatch.context() as patch:
        patch.setattr(dictate, "get_llm", no_network)
        assert dictate.stop_and_process(cfg)["status"] == "processed"
    assert dictate.stop_and_process(cfg, clean=True)["llm_output"] is None
    assert recording == ["hello", "hello"]


@pytest.mark.parametrize("profile", ["home", "travel"])
def test_ask_copies_and_speaks_one_answer(cfg, recording, monkeypatch, profile):
    question = "Why does bread rise?"
    reply = "Yeast produces gas that expands the dough."
    calls = []
    spoken = []
    notices = []

    def chat(system, user, **kwargs):
        calls.append((system, user, dictate.live_state.snapshot_live()["active"]))
        return f"  {reply}\n"

    def llm(cfg, name):
        assert name == cfg.profile(profile).llm
        return SimpleNamespace(chat=chat)

    def synth(text):
        spoken.append((text, dictate.live_state.snapshot_live()["active"]))
        return b"answer"

    monkeypatch.setattr(dictate, "get_asr", lambda *_: SimpleNamespace(transcribe=lambda wav: question))
    monkeypatch.setattr(dictate, "get_llm", llm)
    monkeypatch.setattr("porcaria.sinks.speaker.get_tts", lambda *_: SimpleNamespace(synth=synth))
    monkeypatch.setattr(dictate.player, "any_player_available", lambda: True)
    monkeypatch.setattr(dictate.player, "play_bytes", lambda wav: wav == b"answer")
    monkeypatch.setattr(dictate.notify, "success", lambda title, body: notices.append(title))
    params = {"route": "ask", "sinks": "clipboard,speaker", "profile": profile}
    result = asyncio.run(server.h_dictate_toggle(server.State(cfg), params))

    assert calls == [(ASK_SYSTEM, question, "answering")]
    assert result["transcript"] == question
    assert result["llm_output"] == reply
    assert recording == [reply]
    assert spoken == [(reply, "speaking")]
    assert notices == ["Answer → clipboard + speaker"]


@pytest.mark.parametrize("response", ["  ", RuntimeError("unavailable")])
def test_ask_failure_never_delivers_question(cfg, recording, monkeypatch, response):
    def chat(*args, **kwargs):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(dictate, "get_llm", lambda *_: SimpleNamespace(chat=chat))
    monkeypatch.setattr(dictate, "SpeakerSink", lambda *_: pytest.fail("spoke the question"))
    result = dictate.toggle(cfg, route="ask", sinks="clipboard,speaker")
    assert result["status"] == "answer_failed"
    assert not recording
    assert not result["sinks"]
    assert "answering" not in dictate.live_state.snapshot_live()["phase_stack"]


def test_ask_on_start_waits_for_stop_route(cfg, monkeypatch):
    monkeypatch.setattr(dictate.recorder, "is_recording", lambda: False)
    monkeypatch.setattr(dictate, "start_recording", lambda _: {"status": "recording"})
    monkeypatch.setattr(dictate, "get_llm", lambda *_: pytest.fail("asked on start"))
    assert dictate.toggle(cfg, route="ask", sinks="clipboard,speaker") == {"status": "recording"}


def test_travel_override_and_secret_routing(cfg, recording, monkeypatch):
    calls = []

    def provider(cfg, name):
        calls.append(name)
        return SimpleNamespace(
            chat=lambda *a, **kw: "PASS_SKIP" if name == "llamacpp" else "Hello."
        )

    monkeypatch.setattr(providers, "get_llm", provider)
    monkeypatch.setattr(dictate, "get_llm", provider)
    monkeypatch.setattr(secret_prompt, "list_entries", lambda cfg: ["secret-entry"])
    cfg.active_profile = "home"
    dictate.stop_and_process(cfg, clean=True, profile_name="travel")
    dictate.stop_and_process(cfg, route="secret", clean=True, profile_name="travel")
    assert recording == ["Hello."]
    cfg.active_profile = "travel"
    asyncio.run(server.h_secret(server.State(cfg), {"text": "never mind"}))
    assert calls == ["openrouter", "llamacpp", "llamacpp"]


def test_secret_rejects_remote_servers_before_upload(cfg, recording, monkeypatch):
    monkeypatch.setattr(dictate, "get_asr", lambda *_: pytest.fail("ASR reached"))
    cfg.asr.parakeet.url = "https://asr.example"
    with pytest.raises(ValueError, match="local Parakeet"):
        dictate.stop_and_process(cfg, route="secret")
    cfg.llm.llamacpp.url = "https://llm.example"
    with pytest.raises(ValueError, match="local llama"):
        asyncio.run(server.h_secret(server.State(cfg), {"text": "copy password"}))


def test_task_privacy_for_voice_and_text(cfg, recording, monkeypatch):
    calls = []
    spoken = []

    def chat(system, user, **kwargs):
        calls.append((system, user))
        return "fazerei list -s --today"

    llm = SimpleNamespace(name="openrouter", chat=chat)
    monkeypatch.setattr(providers, "get_llm", lambda *_: llm)
    monkeypatch.setattr(dictate, "get_llm", lambda *_: llm)
    monkeypatch.setattr(prompt, "_task_list", lambda *_: pytest.fail("task list read"))
    monkeypatch.setattr(executor, "run", lambda *a, **kw: Completed(0, "private task", ""))
    monkeypatch.setattr(dictate, "_speak", lambda cfg, name, text: spoken.append(text))
    result = asyncio.run(server.h_task(server.State(cfg), {"text": "what is due today?"}))
    assert result["ok"]
    dictate.stop_and_process(cfg, route="task")
    assert len(calls) == 2
    assert "private task" not in repr(calls)
    assert spoken == ["private task\n"]


def test_task_sharing_opt_in(cfg, recording, monkeypatch):
    cfg.llm.openrouter.share_task_data = True
    requests = []

    def chat(system, user, **kwargs):
        requests.append((system, user))
        return "fazerei today" if len(requests) == 1 else "Summary"

    llm = SimpleNamespace(name="openrouter", chat=chat)
    monkeypatch.setattr(dictate, "get_llm", lambda *_: llm)
    monkeypatch.setattr(prompt, "_task_list", lambda *_: "task context")
    monkeypatch.setattr(prompt, "_help_text", lambda *_: "")
    monkeypatch.setattr(executor, "run", lambda *a, **kw: Completed(0, "query result", ""))
    monkeypatch.setattr(dictate, "_speak", lambda *a: None)
    dictate.stop_and_process(cfg, route="task")
    assert "task context" in requests[0][0]
    assert requests[1][1] == "query result\n"


def test_reject_invented_task_ids_including_repair(cfg, monkeypatch):
    called = []

    def run(argv, **kwargs):
        called.append(argv)
        return Completed(0, "", "")

    monkeypatch.setattr(executor, "run", run)
    llm = SimpleNamespace(name="openrouter", chat=lambda *a, **kw: "fazerei done 42")
    result, _ = run_task(cfg, llm, "mark the grocery task done")
    assert not result.ok
    assert not called
    assert run_task(cfg, llm, "mark task 42 done")[0].ok
    assert called == [["fazerei", "done", "42"]]


def test_status_and_toggles_ignore_cloud_and_standalone_llama(cfg, monkeypatch):
    state = server.State(cfg)
    live = {"llamacpp"}
    monkeypatch.setenv("OPENROUTER_API_KEY", "private-test-key")

    def get(url, **kwargs):
        for name, port in [("llamacpp", 8089), ("parakeet", 5092), ("kokoro", 5093)]:
            if url == f"http://127.0.0.1:{port}/health":
                return httpx.Response(200 if name in live else 503)
        pytest.fail(f"unexpected probe {url}")

    monkeypatch.setattr(httpx, "get", get)
    snap = server._status_dict(state)
    assert snap["servers"]["openrouter"]["configured"]
    assert "private-test-key" not in json.dumps(snap)
    monkeypatch.setattr(supervisor, "_start_kokoro", lambda _: {})
    monkeypatch.setattr(supervisor, "_start_if_needed", lambda spec: {})
    monkeypatch.setattr(supervisor, "_start_llama", lambda *_: pytest.fail("started llama"))
    monkeypatch.setattr(supervisor, "_stop_one", lambda name: {"stopped": name})
    started = asyncio.run(server.h_servers_toggle(state, {"model": "large"}))
    assert started["action"] == "started"
    assert set(started["servers"]) == {"parakeet", "kokoro"}
    live.add("parakeet")
    stopped = asyncio.run(server.h_servers_toggle(state, {}))
    assert stopped == {
        "action": "stopped",
        "parakeet": {"stopped": "parakeet"},
        "kokoro": {"stopped": "kokoro"},
    }
    cfg.active_profile = "home"
    assert "llamacpp" in supervisor.profile_servers(cfg)
    assert "openrouter" not in server._status_dict(state)["servers"]


@pytest.mark.parametrize(
    ("requested", "cuda", "expected"),
    [("auto", False, "cpu"), ("auto", True, "cuda"), ("cpu", True, "cpu")],
)
def test_parakeet_device_selection(cfg, monkeypatch, requested, cuda, expected):
    import sys

    from porcaria.asr import parakeet_server

    class ModelSelectedError(Exception):
        pass

    def load(model, device):
        assert device == expected
        raise ModelSelectedError

    assert cfg.servers.parakeet.device == "auto"
    cfg.servers.parakeet.device = requested
    spec = supervisor._parakeet_spec(cfg)
    monkeypatch.setattr(sys, "argv", spec.argv[2:])
    monkeypatch.setitem(sys.modules, "nano_parakeet", SimpleNamespace(from_pretrained=load))
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda))
    )
    with pytest.raises(ModelSelectedError):
        parakeet_server.main()


@pytest.mark.parametrize(
    "line",
    [
        "fazerei done 42 99",
        "fazerei snooze 99 --by 2D",
        "fazerei edit 99 -c text",
        "fazerei rm 99",
        "fazerei show 99",
        "fazerei list --db other",
        "fazerei add --stdin",
    ],
)
def test_private_task_rejects_unmentioned_targets_and_unsafe_options(cfg, monkeypatch, line):
    monkeypatch.setattr(executor, "run", lambda *a, **kw: pytest.fail("command executed"))
    report = executor.run_commands(cfg.sinks.fazerei, line, allowed_ids={"42"})
    assert report.fail_count == 1
