"""The long route goes on by itself, in the add-on (see test_longroute.py and test_journeys_longroute.py for the app):
once the stops of the part on the map are done, the add-on asks the app for the next part. It asks again when the
answer kept the part with more stops, when the ask got no answer (the app was not running) or when its answer was
overtaken by the quest log; never over and over while nothing changes, nor inside the dungeon of a part. In the
add-on simulator, without the app: its answers go into the inboxes the way the app writes them."""

import pytest

from addonsim import Sim, install_game

pytest.importorskip("lupa")

# a made-up long route for the simulator's level 24 hunter in Auberdine; its stops are places on the player's map
LONG = """ForeverAI.UI.UpdateAnswer({ final = true, msgId = 2, text = "Your long route is ready.",
  marks = { { title = "1. Ruined jetty", x = 41, y = 41, zone = "Darkshore" } }, routePlanned = true,
  longRoute = { id = "lr1", title = "Level 24 to 27", goal = 27, current = 1, ["end"] = 27.2, card = true,
    parts = { { title = "Auberdine", zone = "Darkshore", from = 24, to = 25.1, quests = 4 },
              { title = "Cliffspring River", zone = "Darkshore", from = 25.1, to = 26.2, quests = 3 },
              { title = "Astranaar", zone = "Ashenvale", from = 26.2, to = 27.2, quests = 5 } } } })"""
PART_2 = {"id": "lr1", "title": "Level 24 to 27", "goal": 27, "current": 2, "end": 27.2,
          "parts": [{"title": "Auberdine", "zone": "Darkshore", "done": True},
                    {"title": "Cliffspring River", "zone": "Darkshore", "from": 25.1, "to": 26.2, "quests": 3},
                    {"title": "Astranaar", "zone": "Ashenvale", "from": 26.2, "to": 27.2, "quests": 5}]}
# the simulator's character has no quests: a quest log the test can fill
QUEST_LOG = """TEST_log = {}
C_QuestLog.GetNumQuestLogEntries = function() return #TEST_log end
C_QuestLog.GetInfo = function(i) local q = TEST_log[i] return q and { title = q.title, questID = q.id, isHeader = false } end"""
DONE_1 = "[Quest log changed] the stops of part 1 of the long route are done. Put the next part on the map."
DONE_2 = DONE_1.replace("part 1", "part 2")
NO_RESPONSE = "Route not updated: No response. Start the ForeverAI app and ask again."


@pytest.fixture
def sim(tmp_path):
    install_game(tmp_path / "game", pool=200)
    s = Sim(tmp_path / "game").start()
    s.lua(QUEST_LOG)
    s.slash("/fai")
    s._wow.player.x, s._wow.player.y = 0.30, 0.30
    s.run(2)
    s.lua(LONG)
    s.run(2)
    assert s.lua("return ForeverAI.char.routeAuto") is None  # the route's updates are off, as the player has them
    s.sent_messages()
    yield s
    s.close()


def shown(sim) -> str:
    return " | ".join(sim.texts())


def questions(sim) -> list[dict]:
    """What the add-on asked the app since the last look."""
    return [m for m in sim.sent_messages() if m.get("type") == "question"]


def reach(sim, x: float, y: float, wait: float = 8) -> list[dict]:
    """The player walks to a place (the add-on looks at the stops every 2 s); what the add-on asked meanwhile."""
    sim._wow.player.x, sim._wow.player.y = x, y
    sim.run(wait)
    return questions(sim)


def answer(sim, msg: dict, text: str, marks: list[dict] | None = None, **more) -> None:
    """The app answers an ask, at once, the way its planner does."""
    sim.deliver({"kind": "answer", "final": True, "msgId": msg["msgId"], "text": text,
                 **({"marks": marks, "marksReplace": True, "routePlanned": True} if marks else {}), **more})
    sim.run(4)


def ask_and_answer(sim, text: str) -> None:
    """The player asks the AI something, and the app answers."""
    sim.ask(text)
    sim.run(3)
    (q,) = questions(sim)
    assert q["text"] == text
    sim.deliver({"kind": "answer", "final": True, "msgId": q["msgId"], "text": "Wherever you like."})
    sim.run(1)


def stop(title: str, x: float, y: float) -> dict:
    return {"title": title, "x": x, "y": y, "zone": "Darkshore"}


def test_the_next_part_is_asked_for_again_after_an_answer_that_kept_the_part_with_more_stops(sim):
    """The app answered "the stops of part 1 are done" with more stops of the same part (quests the player took on the
    way, which the route had not had). Once those were done too, 0.10.0 never asked again: the route stood still until
    the player asked the AI to go on, and again at the next part."""
    (first,) = reach(sim, 0.41, 0.41)
    assert first["text"] == DONE_1
    answer(sim, first, "Route updated: + Tide pools, Glaive camp.",
           [stop("1. Tide pools", 60, 60), stop("2. Glaive camp", 62, 62)])
    assert sim.lua("return ForeverAI.Map.Left()") == 2 and "Long route 1/3" in shown(sim)
    assert reach(sim, 0.60, 0.60) == []  # one of them is done: nothing to ask yet
    (again,) = reach(sim, 0.62, 0.62)
    assert again["text"] == DONE_1
    # this time the app puts part 2 on the map; its stops being done ask for part 3
    answer(sim, again, "Long route: part 2 of 3, Cliffspring River.", [stop("1. Cliffspring Falls", 50, 20)], longRoute=PART_2)
    assert "Long route 2/3" in shown(sim)
    (third,) = reach(sim, 0.50, 0.20)
    assert third["text"] == DONE_2
    assert sim.errors == []


def test_an_answer_that_changes_nothing_is_not_asked_for_again(sim):
    """Whatever the player does next, an ask the app answered without anything new is not asked again: not when the
    quest log changes, not in another zone, not after an answer to a question of theirs."""
    (first,) = reach(sim, 0.41, 0.41)
    answer(sim, first, "Route checked: nothing to change.", routeUnchanged=True)
    sim.lua("TEST_log = { { id = 5001, title = 'A Quest of My Own' } }")
    sim._wow.fire(b"QUEST_ACCEPTED")
    sim._wow.fire(b"QUEST_LOG_UPDATE")
    sim.run(10)
    sim._wow.fire(b"ZONE_CHANGED_NEW_AREA")
    sim.run(10)
    ask_and_answer(sim, "What now?")
    sim.run(120)
    assert questions(sim) == []
    assert sim.errors == []


def test_a_next_part_that_got_no_answer_is_asked_for_once_the_app_answers_again(sim):
    """The stops of a part were done while the app was closed: the ask got no answer, and once the app was back 0.10.0
    did not ask again; the player had to ask the AI to go on."""
    (first,) = reach(sim, 0.41, 0.41)
    assert first["text"] == DONE_1
    sim.run(50)  # nobody answers: the app is not running
    assert NO_RESPONSE in shown(sim)
    sim.run(600)  # the player stands there: nothing more is asked while nothing happens
    assert questions(sim) == []
    # the app runs again: the player asks it something, it answers, and the next part is asked for at once
    ask_and_answer(sim, "Where now?")
    sim.run(4)
    (again,) = questions(sim)
    assert again["text"] == DONE_1
    answer(sim, again, "Long route: part 2 of 3, Cliffspring River.", [stop("1. Cliffspring Falls", 50, 20)], longRoute=PART_2)
    assert "Long route 2/3" in shown(sim) and sim.lua("return ForeverAI.Map.Left()") == 1
    assert sim.errors == []


def test_a_next_part_that_got_no_answer_is_asked_for_again_when_the_player_does_something(sim):
    """After an ask that got no answer, the player's doings on the route ask again (a quest taken, done or turned in,
    another zone): no sooner than a minute after it, and while the app stays away further and further apart, so that
    asks nobody answers do not use up the inboxes of the session."""
    (first,) = reach(sim, 0.41, 0.41)
    missed_at = sim.now + 42  # (it waits 45 s for the app)
    sim.run(50)
    assert NO_RESPONSE in shown(sim)
    asked = []
    for k in range(60):  # twenty minutes of the player doing something every 20 s; the app stays away
        sim._wow.fire(b"ZONE_CHANGED_NEW_AREA" if k % 3 == 0 else b"QUEST_LOG_UPDATE")
        sim.run(20)
        asked += [sim.now for m in questions(sim) if m["text"] == DONE_1]
    gaps = [b - a for a, b in zip(asked, asked[1:])]
    assert 3 <= len(asked) <= 5, asked
    assert asked[0] - missed_at >= 60, (missed_at, asked)
    assert all(b > a for a, b in zip(gaps, gaps[1:])), gaps
    assert shown(sim).count(NO_RESPONSE) == len(asked) + 1
    # the app is back: the next of the player's doings asks, the app answers, and the long route goes on
    for _ in range(60):
        sim._wow.fire(b"QUEST_LOG_UPDATE")
        sim.run(20)
        now = questions(sim)
        if now:
            break
    (again,) = now
    assert again["text"] == DONE_1
    answer(sim, again, "Long route: part 2 of 3, Cliffspring River.", [stop("1. Cliffspring Falls", 50, 20)], longRoute=PART_2)
    assert "Long route 2/3" in shown(sim)
    assert sim.errors == []


def test_a_next_part_answer_overtaken_by_a_quest_taken_is_asked_for_again(sim):
    """A quest taken while the app was writing the answer makes the answer older than the quest log: it is not put on
    the map. With the route's updates off nothing asked again in 0.10.0, and the route stood still."""
    (first,) = reach(sim, 0.41, 0.41)
    sim.lua("TEST_log = { { id = 5001, title = 'A Quest of My Own' } }")
    sim._wow.fire(b"QUEST_ACCEPTED")
    sim._wow.fire(b"QUEST_LOG_UPDATE")
    sim.run(1)
    answer(sim, first, "Long route: part 2 of 3, Cliffspring River.", [stop("1. Cliffspring Falls", 50, 20)], longRoute=PART_2)
    assert sim.lua("return ForeverAI.Map.Long().current") == 1  # not used
    sim.run(4)
    (again,) = questions(sim)
    assert again["text"] == DONE_1
    answer(sim, again, "Long route: part 2 of 3, Cliffspring River.", [stop("1. Cliffspring Falls", 50, 20)], longRoute=PART_2)
    assert sim.lua("return ForeverAI.Map.Long().current") == 2 and questions(sim) == []
    assert sim.errors == []


def test_after_a_route_in_between_the_long_route_is_asked_back(sim):
    """A route of the AI's own took the place of the part on the map (the app says so: offMap). Once that route is
    done, the part comes back with what is left of it, or the next one: the add-on says so, not "next: part 2", and
    asks the app for the long route back."""
    sim.lua("""ForeverAI.UI.UpdateAnswer({ final = true, msgId = 3, text = "The old mill first.",
      marks = { { title = "1. The old mill", x = 45, y = 45, zone = "Darkshore" } }, routePlanned = true,
      longRoute = { id = "lr1", title = "Level 24 to 27", goal = 27, current = 1, ["end"] = 27.2, offMap = true,
        parts = { { title = "Auberdine", zone = "Darkshore", from = 24, to = 25.1, quests = 4 },
                  { title = "Cliffspring River", zone = "Darkshore", from = 25.1, to = 26.2, quests = 3 },
                  { title = "Astranaar", zone = "Ashenvale", from = 26.2, to = 27.2, quests = 5 } } } })""")
    sim.run(2)
    (back,) = reach(sim, 0.45, 0.45)
    assert back["text"] == ("[Quest log changed] the route that took the place of part 1 of the long route is done. "
                            "Put the long route back on the map.")
    assert "Done: The old mill. Next: back to the long route" in shown(sim)
    answer(sim, back, "Long route: part 1 of 3, Auberdine, on the map again.", [stop("1. Ruined jetty", 41, 41)],
           longRoute=dict(PART_2, current=1, parts=[dict(PART_2["parts"][0], done=None, quests=4)] + PART_2["parts"][1:]))
    assert sim.lua("return ForeverAI.Map.Long().offMap") is None and "Long route 1/3" in shown(sim)
    # its stops done, the next part is asked for as ever
    (first,) = reach(sim, 0.41, 0.41)
    assert first["text"] == DONE_1
    assert "Done: Ruined jetty. Next: part 2 of the long route, Cliffspring River" in shown(sim)
    assert sim.errors == []


def test_after_a_reload_the_next_part_still_owed_is_asked_for(sim):
    """The ask got no answer and the player typed /reload (the inboxes of a session run out): what is owed is asked at
    the player's next doing, and only once."""
    reach(sim, 0.41, 0.41)
    sim.run(50)
    assert NO_RESPONSE in shown(sim)
    sim.reload()
    sim.lua(QUEST_LOG)
    sim._wow.fire(b"QUEST_LOG_UPDATE")
    sim.run(4)
    (again,) = questions(sim)
    assert again["text"] == DONE_1
    answer(sim, again, "Route checked: nothing to change.", routeUnchanged=True)
    sim._wow.fire(b"QUEST_LOG_UPDATE")
    sim.run(30)
    assert questions(sim) == []
    assert sim.errors == []
