"""A long route walked from part to part (tests/journey.py): the real add-on and the real planner and update path of
the app, a player who follows the arrow. The long route has to go on by itself: when the app's answer keeps a part
with stops it did not have (a quest taken on the way), and when a route of the AI's own took the part's place for a
while. See test_journeys.py for the long route walked straight through."""

import pytest

from journey import Journey
from test_journeys import LONG_ROUTE, lakeshire_to_darkshire

pytest.importorskip("lupa")


@pytest.fixture
def start(tmp_path, monkeypatch):
    made = []

    def go(world, at, level=20):
        j = Journey(tmp_path, monkeypatch, world, at, level)
        made.append(j)
        return j
    yield go
    for j in made:
        j.close()


def said(j) -> list[str]:
    return [str(u["said"]) for u in j.updates]


def test_a_part_that_comes_back_with_more_stops_goes_on_after_them(start):
    """With the route's updates off, as the player has them: a quest the player takes on the way, which no part of the
    long route has, does not come on the route then. When the stops of the part are done, the app's answer keeps the
    part, with that quest's stops; once those are done too, the long route goes on to its next part by itself (0.10.0
    asked once per part, and the route stood still)."""
    w = lakeshire_to_darkshire()
    chef = w.who("Chef Breanna", "Redridge Mountains", 18.0, 44.0)
    boar = w.who("Great Goretusk", "Redridge Mountains", 30.0, 52.0, level=21, more=[(31.0, 53.0)])
    # (level 21: within two levels of the level 20 character; a quest further above waits for later and gets no stops)
    w.quest(503, "Redridge Goulash", 21, chef, kill=[(boar, 5)], xp=1500, min_level=18)
    j = start(w, ("Redridge Mountains", 24.0, 45.0))
    j.sim.lua("ForeverAI.db.autoRoute = false")
    j.long(LONG_ROUTE)
    assert not any("Breanna" in t or "Goretusk" in t for t in j.titles()), j.titles()
    j.follow(steps=40, until=lambda j: 501 in j.log)  # Murloc Poachers taken
    j.walk(18.0, 44.0)
    j.take(503)  # ... and on their own the chef's quest
    j.pump()
    assert not any("Goretusk" in t for t in j.titles()), j.story()  # (updates off: not on the route yet)
    j.follow(steps=60)
    news = said(j)
    more = next((n for n in news if n.startswith("Route updated: + ") and "Goretusk" in n), None)
    assert more, (news, j.story())
    assert news.index(more) < news.index("Long route: part 2 of 2, Darkshire."), (news, j.story())
    assert "Long route finished: Level 20 to 22." in news, (news, j.story())
    assert j.problems == [] and {501, 502, 503, 601, 602} <= j.done and j.zone == "Duskwood", j.story()
    assert j.sim.lua("return ForeverAI.Map.Long() == nil") and j.svc.long_routes.get(j.svc._char) is None


@pytest.mark.parametrize("auto", [True, False], ids=["updates on", "updates off"])
def test_a_route_of_the_ais_own_in_between_gives_the_part_back(start, auto):
    """The player wants to see a place first: the AI plans a route of its own to it, which takes the part's place on the
    map. That route does not finish the part: once it is done, the part comes back on the map by itself with what is
    left of it, and the long route goes on part after part to its end (0.10.0 waited for the AI to put it back)."""
    j = start(lakeshire_to_darkshire(), ("Redridge Mountains", 24.0, 45.0))
    if not auto:
        j.sim.lua("ForeverAI.db.autoRoute = false")
    j.long(LONG_ROUTE)
    j.plan({"extra": [{"title": "The old mill", "zone": "Redridge Mountains", "x": 20.0, "y": 47.0}],
            "skip": ["Murloc Poachers", "Shadow Magic"]}, text="Show me the old mill first.")
    assert [t for t in j.titles()] == ["The old mill"], j.titles()
    j.follow(steps=60)
    news = said(j)
    assert news[0] == "Long route: part 1 of 2, Lakeshire, on the map again.", (news, j.story())
    assert "Long route: part 2 of 2, Darkshire." in news and "Long route finished: Level 20 to 22." in news, (news, j.story())
    assert j.problems == [] and {501, 502, 601, 602} <= j.done and j.zone == "Duskwood", j.story()
    # (the AI was told so when it planned that route: the part waits, and comes back)
    assert "part 1 comes back on the map by itself" in j.plan_text, j.plan_text


@pytest.mark.parametrize("auto", [True, False], ids=["updates on", "updates off"])
def test_a_route_of_the_ais_own_that_does_the_part_hands_over_to_the_next_part(start, auto):
    """The AI plans the part again by itself, with more on it (a place to see too): the part leaves the map. When that
    route is done, with the part's quests on it, the next part goes on the map by itself (0.10.0: the AI wrote that the
    part had left the map, and after that route nothing came)."""
    j = start(lakeshire_to_darkshire(), ("Redridge Mountains", 24.0, 45.0))
    if not auto:
        j.sim.lua("ForeverAI.db.autoRoute = false")
    j.long(LONG_ROUTE)
    j.plan({"new_quests": ["Murloc Poachers", "Shadow Magic"],
            "extra": [{"title": "The old mill", "zone": "Redridge Mountains", "x": 20.0, "y": 47.0}]},
           text="Take the old mill along.")
    j.follow(steps=60)
    news = said(j)
    assert "Long route: part 2 of 2, Darkshire." in news and "Long route finished: Level 20 to 22." in news, (news, j.story())
    assert not any(n.startswith("Long route: part 1 of 2") for n in news), news  # (nothing was left of it)
    assert j.problems == [] and {501, 502, 601, 602} <= j.done and j.zone == "Duskwood", j.story()
    assert "part 1 comes back on the map by itself" in j.plan_text, j.plan_text
