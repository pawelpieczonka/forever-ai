"""Answers that take many minutes. A hard question keeps a model thinking and calling tools for a long time: on
2026-11-29 0.10.1 cut Claude Code (Opus, very high effort) off after 300 s in all, seven seconds after its last call of
edit_route, and the two answers it cut off used up 397 of the 400 inboxes of the UI session. The Claude Code turn now
waits as long as the session is at work, the inboxes stay in front of the add-on for as long as the answer takes, the
add-on looks less often through a long wait, and it gives up when the app is gone."""

import json
import stat
import sys
import threading
import time
from datetime import datetime

from addonsim import Sim, install_game

from foreverai import claude_code
from foreverai.openrouter import ToolCall
from foreverai.service import RETRY_TEXT_S, RETRY_THINKING_S, InboxWriter, TurnContext

from test_service import ROUTE_SNAPSHOT, FakeClient, _read_inbox, _wait_final, env  # noqa: F401 (env: the fixture)

CLOCK = datetime(2026, 11, 29, 3, 6)
CLAUDE = {"path": "claude.exe", "version": "2.1.322", "loggedIn": True, "subscription": "max"}

# ------------------------------------------------------------------------------------------------ a Claude Code session
FAKE_CLAUDE = '''#!{python}
"""Claude Code as the app runs it (claude -p --input-format stream-json ...): plays plan.json for every question."""
import json, sys, time
from pathlib import Path

plan = json.loads(Path("plan.json").read_text())
for line in sys.stdin:
    for step in plan:
        time.sleep(step.get("wait", 0))
        if step.get("hang"):
            time.sleep(3600)
        sys.stdout.write(json.dumps(step["event"]) + "\\n")
        sys.stdout.flush()
'''


def _session(tmp_path, plan):
    """A real ClaudeSession on a stand-in claude that sends the events of ``plan``, each after its wait."""
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    work = tmp_path / "session"
    work.mkdir()
    (work / "plan.json").write_text(json.dumps(plan))
    return claude_code.ClaudeSession(str(exe), work, "You are ForeverAI.", "claude-opus-5-5", "xhigh", "auto",
                                     "http://127.0.0.1:9/mcp", "token")


def _ev(kind, **fields):
    return {"type": "stream_event", "event": {"type": kind, **fields}}


START = _ev("message_start", message={})
THINK = _ev("content_block_start", content_block={"type": "thinking", "thinking": ""})
END = _ev("message_delta", delta={"stop_reason": "end_turn"})


def _tool(name):
    return _ev("content_block_start", content_block={"type": "tool_use", "id": name, "name": "mcp__foreverai__" + name})


def _result(name):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": name, "content": "1. Hillsbrad Town Hall ..."}]}}


def _text(t):
    return _ev("content_block_delta", delta={"type": "text_delta", "text": t})


def test_a_claude_turn_waits_as_long_as_the_session_is_at_work(tmp_path):
    """From the game, 2026-11-29 03:11: the model called plan_route and edit_route for five minutes and was cut off
    with "Claude Code did not answer in time." Every event of the session gives the turn more time: only silence, or
    the limit for a whole answer, ends it."""
    events = [START, THINK, _tool("plan_route"), _result("plan_route"), START, THINK, _tool("edit_route"),
              _result("edit_route"), START, _text("Route ready."), END]
    session = _session(tmp_path, [{"wait": 0.25, "event": e} for e in events])  # 2.75 s of work
    try:
        t0 = time.monotonic()
        # a turn may be silent for 1 s: 0.10.1 took that third argument as the time for all of it
        got = list(session.turn("Plan my route", None, 1.0))
        assert got[-1] == ("final", "Route ready.") and time.monotonic() - t0 > 2.5, got
        # the model thinks again after a tool's result: the player sees it, and the add-on slows down
        assert [v for k, v in got if k == "phase"] == ["Thinking…", "Planning the route…", "Thinking…",
                                                        "Changing the route…"], got
        assert session.alive()  # kept for the next question
    finally:
        session.close()


def test_a_claude_session_that_falls_silent_ends_the_turn(tmp_path):
    session = _session(tmp_path, [{"wait": 0.1, "event": START}, {"wait": 0.1, "event": THINK},
                                  {"hang": True, "event": END}])
    try:
        t0 = time.monotonic()
        got = list(session.turn("Plan my route", idle=1.0, limit=60))
        assert got[-1] == ("timeout", "Claude Code stopped answering (nothing from it for 1 second)."), got
        assert 1.0 < time.monotonic() - t0 < 5
        assert session.proc.wait(timeout=5) is not None  # (a session in no known state is not asked again)
    finally:
        session.close()


def test_a_claude_turn_that_never_ends_stops_at_its_limit(tmp_path):
    """The limit holds while the events keep coming."""
    session = _session(tmp_path, [{"wait": 0.05, "event": THINK} for _ in range(400)])  # 20 s of thinking
    try:
        t0 = time.monotonic()
        got = list(session.turn("Plan my route", idle=1.0, limit=1.5))
        assert got[-1] == ("timeout", "Claude Code did not finish the answer in 2 seconds."), got[-1]
        assert time.monotonic() - t0 < 4
        assert session.proc.wait(timeout=5) is not None
    finally:
        session.close()


def test_the_waits_in_the_players_words():
    assert claude_code._minutes(claude_code.IDLE_S) == "5 minutes"
    assert claude_code._minutes(claude_code.MAX_TURN_S) == "20 minutes"
    assert (claude_code._minutes(60), claude_code._minutes(1), claude_code._minutes(45)) == \
        ("1 minute", "1 second", "45 seconds")
    assert claude_code.IDLE_S >= 300 and claude_code.MAX_TURN_S > claude_code.IDLE_S


# ------------------------------------------------------------------------------------------------ the answer
def _claude_provider(svc, monkeypatch, turn):
    """Claude Code as the provider, its sessions answering with ``turn(svc, session)``; returns the sessions made."""
    made, closed = [], []

    class FakeSession:
        def __init__(self, exe, workdir, system, model, effort, search_mode, bridge_url, bridge_token):
            made.append(self)
            self.key, self.workdir = (model, effort, search_mode, system), workdir
            self.conv, self.turns, self.busy = None, 0, False

        def alive(self):
            return self not in closed

        def close(self):
            closed.append(self)

        def turn(self, prompt, images=None):
            self.turns += 1
            yield from turn(self, closed)

    monkeypatch.setattr(claude_code, "detect", lambda force=False: CLAUDE)
    monkeypatch.setattr(claude_code, "ClaudeSession", FakeSession)
    svc.prewarm_later = lambda: None
    assert svc.set_provider("claude_code")[0]
    return made


def test_a_claude_session_that_stopped_answering_keeps_the_route_it_made(env, monkeypatch):
    """The answers cut off on 2026-11-29 had planned and changed the route: the player got an error and no route. The
    route plan_route made goes on the map with a line of the app's, as when the session ends; with nothing done, the
    player is told, and the question is not asked again (that would make the player wait as long once more)."""
    svc, addons, _ = env

    def turn(session, closed):
        if len(made) == 1:
            svc.tool_from_bridge("plan_route", {})
        closed.append(session)  # (the turn closes a session in no known state)
        yield "timeout", "Claude Code stopped answering (nothing from it for 5 minutes)."
    made = _claude_provider(svc, monkeypatch, turn)
    svc.handle({"type": "question", "msgId": 3, "session": "S", "nextInbox": 3, "conv": "c", "text": "plan my route",
                "snapshot": ROUTE_SNAPSHOT})
    d = _wait_final(addons, 3)
    assert d.get("kind") != "error" and d["marks"] and d["text"].startswith("The route is on the map: Postman"), d
    n = len(made)
    svc.handle({"type": "question", "msgId": 8, "session": "S", "nextInbox": 8, "conv": "c", "text": "and now?",
                "snapshot": ROUTE_SNAPSHOT})
    d = _wait_final(addons, 8)
    assert d["kind"] == "error" and d["text"] == "Claude Code stopped answering (nothing from it for 5 minutes).", d
    assert len(made) == n + 1  # its own session, and no other


def _states(monkeypatch):
    """Every state the answers write, in order."""
    sent = []
    send = InboxWriter.send

    def recording(self, payload):
        sent.append(dict(payload))
        return send(self, payload)
    monkeypatch.setattr(InboxWriter, "send", recording)
    return sent


def test_the_add_on_reads_quickly_only_while_claude_writes(env, monkeypatch):
    """An inbox a second is for text that is coming in. 0.10.1 kept that pace from the first line of text to the end:
    a model that wrote "Sprawdzę trasę." and then thought and called tools for minutes used up an inbox a second."""
    from foreverai import service
    svc, addons, _ = env
    monkeypatch.setattr(service, "FIRST_FLUSH_S", 0.0)
    monkeypatch.setattr(service, "FLUSH_EVERY_S", 0.0)
    sent = _states(monkeypatch)

    def turn(session, closed):
        yield "text", "Sprawdzę trasę."
        yield "phase", "Thinking…"
        yield "phase", "Planning the route…"
        yield "text", "Sprawdzę trasę. Gotowe."
        yield "final", "Sprawdzę trasę. Gotowe."
    _claude_provider(svc, monkeypatch, turn)
    svc.handle({"type": "question", "msgId": 3, "session": "S", "nextInbox": 3, "conv": "c", "text": "route?",
                "snapshot": {}})
    assert _wait_final(addons, 3)["text"] == "Sprawdzę trasę. Gotowe."
    pace = [(s["phase"], s["retryAfter"]) for s in sent if s.get("msgId") == 3 and not s.get("final")]
    assert pace == [("Thinking…", RETRY_THINKING_S), ("Writing…", RETRY_TEXT_S), ("Thinking…", RETRY_THINKING_S),
                    ("Planning the route…", RETRY_THINKING_S), ("Writing…", RETRY_TEXT_S)], pace


def test_the_add_on_reads_quickly_only_while_an_api_model_writes(env, monkeypatch):
    from foreverai import service
    svc, addons, _ = env
    monkeypatch.setattr(service, "FIRST_FLUSH_S", 0.0)
    monkeypatch.setattr(service, "FLUSH_EVERY_S", 0.0)
    sent = _states(monkeypatch)

    class Writes(FakeClient):
        def chat_stream(self, model, messages, tools, search_mode, max_tokens):
            if not any(m["role"] == "tool" for m in messages):
                yield "text", "Let me look."
                yield "tool_calls", [ToolCall("c1", "search_knowledge_base", '{"query": "Dalaran"}')]
                return
            yield "text", " Done."
    svc.client_factory = Writes
    svc.handle({"type": "question", "msgId": 4, "session": "S", "nextInbox": 3, "conv": "c", "text": "Dalaran?",
                "snapshot": {}})
    assert _wait_final(addons, 3)["text"].endswith("Done.")
    pace = [(s["phase"], s["retryAfter"]) for s in sent if s.get("msgId") == 4 and not s.get("final")]
    assert ("Writing…", RETRY_TEXT_S) in pace and pace[-1] == ("Writing…", RETRY_TEXT_S), pace
    assert all(after == RETRY_THINKING_S for phase, after in pace if phase != "Writing…"), pace
    assert any(phase.startswith("Searching knowledge base") for phase, _ in pace), pace


# ------------------------------------------------------------------------------------------------ the inboxes
def _thinking(msg_id=5, **extra):
    return {"kind": "answer", "final": False, "msgId": msg_id, "text": "", "phase": "Thinking…",
            "retryAfter": RETRY_THINKING_S, **extra}


def test_the_inboxes_of_a_long_answer_stay_in_front_of_the_add_on(env):
    """The add-on reads an inbox at most once a second, so a state goes to one more inbox for every second the answer
    has taken. 0.10.1 wrote 200 in all, enough for 300 s: a longer answer would have run past them."""
    _, addons, _ = env  # a pool of 20
    writer = InboxWriter(addons, "S", 1, 20, 4)
    writer.send(_thinking())
    assert _read_inbox(addons, 4)["seq"] == 1 and _read_inbox(addons, 5) == {}
    writer.started -= 10  # ten seconds later
    writer.send(_thinking(phase="Planning the route…"))
    assert [_read_inbox(addons, n).get("seq") for n in (1, 14, 15)] == [2, 2, None]
    writer.started -= 100  # past the end of the pool
    writer.send({"kind": "answer", "final": True, "msgId": 5, "text": "Done."})
    assert _read_inbox(addons, 20)["final"] is True


def test_a_final_state_is_never_overwritten(env):
    """A request of the answer answered after its end (or a beat of the app) would put the answer back to "Thinking"
    in the inboxes, and the add-on would wait on, for a final answer that was there a moment before."""
    _, addons, _ = env
    writer = InboxWriter(addons, "S", 1, 20, 4)
    writer.send(_thinking())
    writer.send({"kind": "answer", "final": True, "msgId": 5, "text": "Done."})
    writer.resend()
    assert writer.send(_thinking(phase="Planning the route…")) is False
    assert _read_inbox(addons, 1)["final"] is True and _read_inbox(addons, 1)["text"] == "Done."


def test_an_answered_game_request_leaves_the_inboxes(env):
    """From the game, 2026-11-29 03:08: once the last of plan_route's requests was answered, the inboxes kept it, and
    its pace of an inbox a second, through the two minutes the model thought next: 120 inboxes for nothing."""
    svc, addons, _ = env
    writer = InboxWriter(addons, "S", 1, 20, 4)
    writer.send(_thinking())
    ctx = TurnContext({"msgId": 5}, writer, {}, threading.Event(), [])
    out = {}
    t = threading.Thread(target=lambda: out.update(r=svc.game_call(ctx, "dungeon_plan", {"dungeon": "City of Dalaran"})))
    t.start()
    deadline, asked = time.time() + 5, None
    while time.time() < deadline and not asked:
        asked = _read_inbox(addons, 1).get("requests")
        time.sleep(0.02)
    assert asked and asked[0]["op"] == "dungeon_plan" and _read_inbox(addons, 1)["retryAfter"] == 1.0
    svc.handle({"type": "game_result", "id": asked[0]["id"], "result": {"name": "City of Dalaran"}})
    t.join(5)
    assert out["r"] == {"name": "City of Dalaran"}
    d = _read_inbox(addons, 1)
    assert "requests" not in d and d["retryAfter"] == RETRY_THINKING_S and d["phase"] == "Thinking…", d
    assert _read_inbox(addons, 4) == d


def test_the_app_writes_the_state_again_while_the_model_is_silent(env, monkeypatch):
    """A model can think for minutes without a word: the app writes the state again now and then, so the inboxes go
    on in front of the add-on and the add-on knows the app is there. Text that stopped coming in is not streaming
    any more: the beat slows the add-on down."""
    _, addons, _ = env
    monkeypatch.setattr(InboxWriter, "BEAT_S", 0.3)
    writer = InboxWriter(addons, "S", 1, 20, 4)
    writer.send(_thinking(text="Sprawdzę trasę.", phase="Writing…", retryAfter=RETRY_TEXT_S))
    first = _read_inbox(addons, 1)
    assert first["beat"] == 0.3 and first["retryAfter"] == RETRY_TEXT_S
    time.sleep(1.2)
    again = _read_inbox(addons, 1)
    assert again["seq"] > first["seq"] and again["text"] == "Sprawdzę trasę." and again["beat"] == 0.3
    assert again["retryAfter"] == RETRY_THINKING_S
    writer.send({"kind": "answer", "final": True, "msgId": 5, "text": "Done."})
    done = _read_inbox(addons, 1)
    assert "beat" not in done
    time.sleep(0.8)
    assert _read_inbox(addons, 1) == done  # not after the end


def test_a_question_ends_every_answer_still_worked_on(env, monkeypatch):
    """After a /reload the add-on reads the inboxes from the first again, in a new UI session. An answer of the
    session before, still worked on (for up to twenty minutes now, and written again every half minute), would write
    into them: a question ends every answer in progress, and an answer that has ended writes nothing more."""
    svc, addons, _ = env
    started = threading.Event()

    class Slow(FakeClient):
        def chat_stream(self, model, messages, tools, search_mode, max_tokens):
            started.set()
            for _ in range(100):  # ten seconds of text
                time.sleep(0.1)
                yield "text", "."
    svc.client_factory = Slow
    svc.handle({"type": "question", "msgId": 3, "session": "before", "nextInbox": 1, "conv": "c", "text": "route?",
                "snapshot": {}})
    assert started.wait(5)
    ended = svc._cancel["before"]
    svc.client_factory = FakeClient
    svc.handle({"type": "question", "msgId": 4, "session": "after", "nextInbox": 1, "conv": "c", "text": "hi",
                "snapshot": {}})
    assert ended.is_set() and list(svc._cancel) == ["after"]
    d = _wait_final(addons, 1)
    assert d["session"] == "after" and d["msgId"] == 4
    time.sleep(0.5)
    assert _read_inbox(addons, 1) == d and _read_inbox(addons, 4) == d  # the old answer wrote nothing over it
    # (and a writer whose answer has ended takes nothing more)
    gone = threading.Event()
    gone.set()
    writer = InboxWriter(addons, "before", 1, 20, 4, cancel=gone)
    assert writer.send(_thinking(msg_id=3)) is False and _read_inbox(addons, 1) == d


# ------------------------------------------------------------------------------------------------ the add-on
def _waiting(tmp_path):
    """The add-on with a question sent and nothing answered yet; the question's message."""
    install_game(tmp_path / "game", pool=200)
    sim = Sim(tmp_path / "game", clock=CLOCK).start()
    sim.slash("/fai")
    sim.ask("Ok, zrobiłem raz City of Dalaran, wkomponuj ostatni quest w moją trasę.")
    sim.run(1)
    q = sim.sent_messages()[-1]
    assert q["type"] == "question"
    return sim, q


def test_the_add_on_looks_less_often_through_a_long_wait(tmp_path):
    """Each look uses up an inbox of the 400 of a UI session: after two minutes of waiting the add-on looks every
    5 s (0.10.1: every 3 s, so ten minutes took 205 inboxes)."""
    sim, q = _waiting(tmp_path)
    try:
        sim.deliver({"kind": "answer", "final": False, "msgId": q["msgId"], "text": "", "phase": "Thinking…",
                     "retryAfter": RETRY_THINKING_S, "seq": 1}, lookahead=200)
        sim.run(150)
        at = sim.inbox_next()
        sim.run(150)
        assert 29 <= sim.inbox_next() - at <= 31, sim.inbox_next() - at  # (0.10.1: 50)
        assert sim.answering()  # a state without the app's beat (an older app) never makes it give up
        assert not sim.errors
    finally:
        sim.close()


def test_the_add_on_gives_up_when_the_app_stops_writing(tmp_path):
    """Every inbox ahead holds the last state the app wrote before it went: 0.10.1 went on reading them, "Thinking",
    until it ran out of them. The app writes the state again every `beat` seconds; four beats without a new state, and
    the add-on says that the app stopped answering."""
    sim, q = _waiting(tmp_path)
    try:
        state = {"kind": "answer", "final": False, "msgId": q["msgId"], "text": "", "phase": "Thinking…",
                 "retryAfter": RETRY_THINKING_S, "beat": 30, "seq": 1}
        sim.deliver(state, lookahead=150)
        sim.run(100)
        assert sim.answering()  # a hundred seconds without a new state: not four beats yet
        sim.deliver(dict(state, seq=2), lookahead=150)  # the app's beat
        sim.run(100)
        assert sim.answering()
        sim.run(40)
        assert not sim.answering()
        assert any("The ForeverAI app stopped answering. Start it and ask again." in t for t in sim.texts()), sim.texts()
        assert "Send" in sim.texts() and "..." not in sim.texts()  # the player can ask again at once
        assert not sim.errors
    finally:
        sim.close()


def test_send_is_back_whenever_the_add_on_gives_up_waiting(tmp_path):
    """No app at all, and no inbox left: the message in the chat, and Send to ask again (0.10.1 left the button at
    "..." until the window was opened again)."""
    sim, _ = _waiting(tmp_path)
    try:
        assert "..." in sim.texts()
        sim.run(310)
        assert not sim.answering()
        assert any("No response. Start the ForeverAI app and ask again." in t for t in sim.texts()), sim.texts()
        assert "Send" in sim.texts() and "..." not in sim.texts()
        sim.lua("ForeverAI.Transport.nextInbox = ForeverAI.Transport.poolSize - 3")
        sim.ask("And now?")
        sim.run(1)
        q = sim.sent_messages()[-1]
        sim.deliver({"kind": "answer", "final": False, "msgId": q["msgId"], "text": "", "phase": "Thinking…",
                     "retryAfter": RETRY_THINKING_S, "seq": 1}, lookahead=10)
        sim.run(30)
        assert any("Type /reload and ask again." in t for t in sim.texts()), sim.texts()
        assert "Send" in sim.texts() and "..." not in sim.texts()
        assert not sim.errors
    finally:
        sim.close()
