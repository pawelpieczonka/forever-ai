"""How the game data is written out for the model: what was only noise in real conversations is shortened."""

import json
from pathlib import Path

from foreverai.prompt import render_snapshot

BASE = json.loads((Path(__file__).resolve().parent / "base_snapshot.json").read_text(encoding="utf-8"))


def section(text: str, name: str) -> str:
    return text.split(f"## {name}\n", 1)[1].split("\n\n## ", 1)[0]


def test_players_nearby_are_summed_up():
    """Forty players with class, race, guild and target were 6,000 characters in every question and made the model
    warn about PvP in every answer."""
    snap = {"player": {"name": "Rossmann"}, "nearby": [
        {"class": "Rogue", "race": "Night Elf", "name": "Velivs Nightblade-Realm", "seen": "20s ago (nameplate)",
         "level": 5, "targeting": "Rossmann", "pvp": True},
        {"class": "Hunter", "race": "Night Elf", "name": "Playerone", "seen": "55s ago (nameplate)", "level": 10,
         "targeting": "Dazalar"},
        {"guild": "Renowned", "class": "Warlock", "race": "Human", "name": "Vincent Ferox-Realm", "seen": "487s ago (nameplate)",
         "level": 17, "inspect": {"items": ["[Wraps] (ilvl 11)"]}}]}
    assert section(render_snapshot(snap), "nearby") == (
        "3 players noticed nearby, levels 5-17: Velivs Nightblade 5 Rogue, Playerone 10 Hunter, Vincent Ferox 17 Warlock\n"
        "- targeting the player: Velivs Nightblade, level 5 Rogue, PvP flagged, 20s ago")


def test_a_quest_that_is_ready_needs_no_story():
    quests = ["Quest log: 2/40",
              {"id": 1, "title": "Letter", "status": "READY TO TURN IN", "level": 7, "tracked": True,
               "turnIn": "Postman (Teldrassil 65.0, 50.0)", "rewards": "320 XP", "objectiveText": "Bring the letter.",
               "description": "A long story. " * 30},
              {"id": 2, "title": "Hunt", "status": "in progress", "level": 8, "objectives": "0/8 Boar slain [TO DO]",
               "description": "The boars are west of here, past the bridge.", "objectiveText": "Kill 8 boars."}]
    out = section(render_snapshot({"quests": quests}), "quests")
    assert "A long story" not in out and "tracked" not in out
    assert '"status":"READY TO TURN IN"' in out and "Postman (Teldrassil 65.0, 50.0)" in out and "320 XP" in out
    assert "past the bridge" in out  # the text of a quest in progress says where to go


def test_empty_equipment_slots_take_one_line():
    eq = [{"item": "(empty)", "slot": "Head"}, {"item": "[Woodland Tunic]", "slot": "Chest", "ilvl": 5},
          {"item": "(empty)", "slot": "Neck"}, {"slot": "Ammo", "item": "[Sharp Arrow]", "count": 1387}]
    assert section(render_snapshot({"equipment": eq}), "equipment") == (
        '- {"item":"[Woodland Tunic]","slot":"Chest","ilvl":5}\n'
        '- {"slot":"Ammo","item":"[Sharp Arrow]","count":1387}\n'
        "- empty slots: Head, Neck")


def test_the_real_snapshot_got_shorter():
    text = render_snapshot(BASE)
    assert len(section(text, "nearby")) < 300
    assert len(text) < 38000  # 42,500 before; the action bars shrink further in the add-on itself


def test_profession_tools_in_the_bags_are_named():
    """A Skinning Knife looks like a weak dagger (and was sold as one); what it is for is a fact, so the data says it."""
    bags = {"freeSlots": 3, "items": [
        {"item": "[Skinning Knife]", "id": 7005, "count": 1, "facts": {"stats": "DPS +1.3", "vsEquipped": "DPS -0.8"}},
        {"item": "[Mining Pick]", "id": 2901, "count": 1}, {"item": "[Linen Cloth]", "id": 2589, "count": 12}]}
    out = section(render_snapshot({"bags": bags}), "bags")
    assert '"item":"[Skinning Knife]","id":7005,"count":1,"professionTool":"Skinning"' in out
    assert '"item":"[Mining Pick]","id":2901,"count":1,"professionTool":"Mining"' in out
    assert out.count("professionTool") == 2 and bags["items"][0].get("professionTool") is None  # the snapshot stays as it came


def test_tracked_creatures_come_right_after_the_marks():
    text = render_snapshot({"quests": ["Quest log: 1/40"], "marks": ["1. Screecher — Teldrassil 64.2, 69.2 (24 m)"],
                            "tracked": ["Strigid Screecher: none in sight now; not seen since it is tracked"],
                            "nearbyQuests": [{"title": "x"}]})
    assert text.index("## marks") < text.index("## tracked") < text.index("## nearbyQuests")
    assert "- Strigid Screecher: none in sight now; not seen since it is tracked" in section(text, "tracked")



def test_a_message_of_the_add_on_names_the_language_and_quotes_nothing():
    """Found by the real model: a conversation in Polish, and a check of the route answered in English. Quoting the
    player's last words for their language made the model of route updates act on them (the player had said where
    they were going: it planned a way there at the next update). The language is named; nothing is quoted."""
    from datetime import datetime
    from foreverai.prompt import build_messages
    history = [{"q": "wracam do miasta, zaktualizuj trasę", "a": "Trasa jest na mapie."},
               {"q": "[Quest log changed] took [Raven Hill]. Update the route on the map.", "a": "Route updated."}]
    msgs = build_messages("[Route check] took [Raven Hill]. Check the route on the map.", {}, history, [],
                          now=datetime(2026, 11, 13, 10, 0), kb_date=None, hotfix_date=None, auto=True, route_update=True,
                          language="Polish")
    last = msgs[-1]["content"]
    assert last.endswith("The player writes in Polish: answer in Polish.") and "wracam do miasta" not in last
    plain = build_messages("co dalej?", {}, history, [], now=datetime(2026, 11, 13, 10, 0), kb_date=None, hotfix_date=None,
                           language="Polish")
    assert "answer in Polish" not in plain[-1]["content"]  # the player's own message says its language itself


def test_the_model_is_told_why_the_ways_between_zones_are_missing():
    """Without Leatrix Maps the model got "the app knows no way" from way_to and plan_route for every crossing and
    looked each one up on the web: the player waited 98 and 131 seconds for two answers. It is told once per
    question why the ways are missing, what the player can do, and to give them as approximate meanwhile."""
    from datetime import datetime
    from foreverai.prompt import build_messages, render_ways

    def ask(ways):
        msgs = build_messages("jak dojde do Arathi?", {"player": {"level": 30}}, [], [], now=datetime(2026, 11, 29, 10, 0),
                              kb_date=None, hotfix_date=None, ways=ways)
        return msgs[0]["content"], msgs[-1]["content"]

    system, user = ask({"source": "builtin", "count": 3, "file": "missing"})
    head = "# Ways between zones: missing in the app now"
    assert head in user and user.index(head) < user.index("# Current game state")
    block = user[user.index(head):user.index("# Current game state")]
    assert "there is no Leatrix_Maps folder in Interface/AddOns now. It knows only the 3 built in" in block
    assert "because the Leatrix_Maps folder is missing, and that putting it back in Interface/AddOns is enough" in block
    assert "(the add-on need not be enabled in the game; the app reads its folder with the next question)" in block
    assert "as approximate" in block and "never search the web crossing by crossing" in block
    # the same system prompt as with the ways known: providers keep their prompt cache all day
    assert system == ask({"source": "leatrix", "count": 152, "file": "read"})[0] == ask(None)[0]
    assert head not in ask({"source": "leatrix", "count": 152, "file": "read"})[1] and head not in ask(None)[1]
    # a file the app cannot read, and the boats of another add-on without the roads
    empty = render_ways({"source": "builtin", "count": 3, "file": "empty"})
    assert "has no ways file the app can read" in empty and "it cannot read Leatrix Maps' ways file" in empty
    assert "folder is missing" not in empty and "a current Leatrix Maps in Interface/AddOns brings them back" in empty
    boats = render_ways({"source": "mapnotes", "count": 9, "file": "missing"})
    assert "only the boats and zeppelins of ForeverMapNotes and the few built in (9 in all)" in boats
    assert render_ways({}) == render_ways("?") == ""  # an app state that does not say: nothing is claimed


def test_the_earlier_answers_go_along_whole():
    """From the game: the model saw four of its answers whole and 400 characters of each older one; what it had told
    the player before (which items it had recommended, what it had offered to do) was lost to it."""
    from datetime import datetime
    from foreverai import prompt
    from foreverai.prompt import build_messages
    long = "x" * 3000
    history = [{"q": f"question {n}", "a": f"answer {n} {long[:2500]} end {n}"} for n in range(8)]
    msgs = build_messages("and now?", {}, history, [], now=datetime(2026, 11, 13, 10, 0), kb_date=None, hotfix_date=None)
    said = [m["content"] for m in msgs if m["role"] == "assistant"]
    assert len(said) == 8 and all(text.endswith(f"end {n}") for n, text in enumerate(said))
    # beyond the budget of text the oldest are cut, the newest never
    many = [{"q": f"question {n}", "a": f"answer {n} {long} end {n}"} for n in range(12)]
    msgs = build_messages("and now?", {}, many, [], now=datetime(2026, 11, 13, 10, 0), kb_date=None, hotfix_date=None)
    said = [m["content"] for m in msgs if m["role"] == "assistant"]
    assert said[-1].endswith("end 11") and said[-5].endswith("end 7") and said[0].endswith("[…]")
    assert sum(len(text) for text in said) <= prompt.HISTORY_CHARS + 4 * 3100
