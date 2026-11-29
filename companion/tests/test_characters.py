"""The key a character's data is kept under (characters.py): "Name-Realm", as the add-on sends it. Since client 1.60.1
the game gives no realm name, and a character comes as "Name-": what the app kept for it under the key it had before
(its memory, its flight paths, its long route: test_longroute.py) comes along, into the key it has now, once."""

import json

from foreverai import characters
from foreverai.memory import MemoryStore
from foreverai.service import Service

from test_service import FakeClient, _wait_final, env  # noqa: F401 (env: the fixture)


def test_the_keys_of_one_character():
    keys = ["Aldric-Forever", "Aldric-", "Aldric-?", "Other-Forever", "Aldrica-Forever"]
    # the realm went missing: the key with it is the same character's, and one written while the game said "?"
    assert characters.others(keys, "Aldric-") == ["Aldric-Forever", "Aldric-?"]
    # ... and the other way round, when it comes back
    assert characters.others(keys, "Aldric-Forever") == ["Aldric-", "Aldric-?"]
    # two realms the app knows both of: two characters, and a key with no realm is neither's
    two = ["Aldric-Forever", "Aldric-Forever EU", "Aldric-"]
    assert characters.others(two, "Aldric-Forever") == [] and characters.others(two, "Aldric-") == []
    # (a realm may have a hyphen in its name; a space or a capital more does not make it another realm)
    assert characters.parts("Aldric-Azjol-Nerub") == ("Aldric", "Azjol-Nerub")
    assert characters.parts("Aldric-?") == ("Aldric", "") and characters.parts("Aldric") == ("Aldric", "")
    assert characters.others(["Aldric-forever ", "Aldric-Azjol-Nerub"], "Aldric-Forever") == ["Aldric-forever "]
    assert characters.others(["Aldric-"], "") == []


def test_folding_moves_the_data_into_the_key_the_add_on_sends_now():
    data = {"Aldric-Forever": [1], "Other-": [9], "Aldric-": [2]}
    seen = []
    assert characters.fold(data, "Aldric-", lambda kept, other: seen.append((kept, other)) or kept + other)
    assert data == {"Other-": [9], "Aldric-": [2, 1]} and seen == [([2], [1])]
    assert characters.fold(data, "Aldric-", lambda kept, other: kept) is False  # (once)
    # the key had nothing yet; the other keys come newest first (the last written into the file first)
    data = {"Aldric-?": [1], "Aldric-Forever": [2]}
    assert characters.fold(data, "Aldric-", lambda kept, other: (kept or []) + other) and data == {"Aldric-": [2, 1]}


def test_memory_follows_the_character_when_its_realm_goes_missing(tmp_path):
    m = MemoryStore(tmp_path / "memory.json")
    m.add("Aldric-Forever", "Build: Beast Mastery by Gladius Gaming")
    m.add("Aldric-", "Goal: level 10 today")
    m.add("Other-Forever", "Another character")
    assert [(i["id"], i["text"]) for i in m.get("Aldric-")] == [(1, "Build: Beast Mastery by Gladius Gaming"),
                                                                 (2, "Goal: level 10 today")]
    kept = json.loads((tmp_path / "memory.json").read_text())
    assert sorted(kept) == ["Aldric-", "Other-Forever"] and m.get("Other-Forever")[0]["text"] == "Another character"
    assert MemoryStore(tmp_path / "memory.json").get("Aldric-") == m.get("Aldric-")
    # the realm comes back: the memory goes with it
    assert [i["text"] for i in MemoryStore(tmp_path / "memory.json").get("Aldric-Forever")][1] == "Goal: level 10 today"
    # two characters of one name on two realms the app knows: each has their own
    m = MemoryStore(tmp_path / "twins.json")
    m.add("Twin-Forever", "Plays a warrior")
    m.add("Twin-Forever EU", "Plays a mage")
    assert [i["text"] for i in m.get("Twin-Forever")] == ["Plays a warrior"]
    assert [i["text"] for i in m.get("Twin-Forever EU")] == ["Plays a mage"]


def test_clearing_the_memory_clears_what_the_old_key_held(tmp_path):
    path = tmp_path / "memory.json"
    path.write_text(json.dumps({"Aldric-Forever": [{"id": 1, "text": "Old", "at": "2026-11-20"}],
                                "Aldric-": [{"id": 1, "text": "New", "at": "2026-11-25"}]}))
    m = MemoryStore(path)
    m.clear("Aldric-")
    assert m.get("Aldric-") == [] and json.loads(path.read_text()) == {"Aldric-": []}
    path.write_text(json.dumps({"Aldric-Forever": [{"id": 1, "text": "Old", "at": "2026-11-20"}]}))
    m = MemoryStore(path)
    assert m.delete("Aldric-", 1) and m.get("Aldric-") == []  # (the number the add-on shows it under)


def test_the_flight_paths_kept_for_the_character_come_along(env):  # noqa: F811
    svc, addons, tmp = env
    data = tmp / "data"
    data.mkdir(parents=True, exist_ok=True)
    old = ["Thor <Gryphon Master> [flight path known] — Westfall 56.5, 52.6"]
    new = old + ["Ariena Stormfeather <Gryphon Master> [flight path known] — Redridge Mountains 30.6, 59.4"]
    (data / "flights.json").write_text(json.dumps({"Aldric-Forever": old, "Other-Forever": ["x"]}))
    # asked before the add-on read the flight masters: the ones last seen, under the key the character had then
    got = svc._with_flights("Aldric-", {"player": {}})
    assert got["flightMasters"] == old and got["flightMastersFrom"] == "an earlier question"
    assert json.loads((data / "flights.json").read_text()) == {"Other-Forever": ["x"], "Aldric-": old}
    # the file holds both keys (written since 21.11): the ones under the key the character has now are the newer
    (data / "flights.json").write_text(json.dumps({"Aldric-Forever": old, "Aldric-": new}))
    svc._flights = None
    assert svc._with_flights("Aldric-", {"player": {}})["flightMasters"] == new
    assert json.loads((data / "flights.json").read_text()) == {"Aldric-": new}
    # ... and the game data names them: those, under the key it has now
    (data / "flights.json").write_text(json.dumps({"Aldric-Forever": old}))
    svc._flights = None
    assert svc._with_flights("Aldric-", {"flightMasters": new, "player": {}})["flightMasters"] == new
    assert json.loads((data / "flights.json").read_text()) == {"Aldric-": new}


def test_a_character_whose_realm_went_missing_keeps_its_memory_and_long_route(env):  # noqa: F811
    """Through the app, as the game sends it since client 1.60.1: "char": "Aldric-"."""
    svc, addons, tmp = env
    data = tmp / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "memory.json").write_text(json.dumps({"Aldric-Forever": [
        {"id": 1, "text": "Prefers short answers", "at": "2026-11-20"}]}))
    part = {"title": "Menethil Harbor", "zone": "Wetlands",
            "quests": [{"id": 301, "title": "Claws from the Deep", "level": 26, "xp": 2050}]}
    (data / "long_routes.json").write_text(json.dumps({"Aldric-Forever": {
        "id": "r1", "goal": 27, "title": "Level 25 to 27", "made": 100, "conv": "c", "parts": [part], "current": 0}}))
    svc = Service(svc.store, None, addons, client_factory=FakeClient, lookahead=4)
    svc.handle({"type": "question", "msgId": 5, "session": "S", "nextInbox": 4, "conv": "c", "text": "What next?",
                "char": "Aldric-", "snapshot": {"player": {"level": 25, "xp": 0, "xpMax": 34000}}})
    d = _wait_final(addons, 4)
    asked = FakeClient.seen_messages[1]["content"]
    assert "Prefers short answers" in asked and "# The long route" in asked and "Level 25 to 27" in asked
    assert [m["text"] for m in d["status"]["memory"]] == ["Prefers short answers"]
    assert list(json.loads((data / "memory.json").read_text())) == ["Aldric-"]
    assert list(json.loads((data / "long_routes.json").read_text())) == ["Aldric-"]
