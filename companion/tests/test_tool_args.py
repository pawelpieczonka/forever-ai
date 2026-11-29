"""A list argument a model writes as text: '["A", "B"]' (JSON), "['A', 'B']" (Python), even cut off. From the game
(21.11): an OpenRouter model sent plan_route's skip so, the app took it for one quest title, the skip left out nothing,
and the route's plan kept it that way. Every tool's lists are read as lists (tools.as_list, tools.list_args)."""

import json

from foreverai.tools import as_list, list_args

from test_service import ROUTE_ON_THE_MAP, _ctx, env  # noqa: F401 (env: the fixture)


def test_a_list_written_as_text_is_that_list():
    assert as_list('["Far Hunt", "Letter"]') == ["Far Hunt", "Letter"]
    assert as_list("['Far Hunt', \"Nessa's Fish\"]") == ["Far Hunt", "Nessa's Fish"]
    assert as_list(' [ "Far Hunt" ] ') == ["Far Hunt"] and as_list("[1, 2]") == [1, 2]
    # cut off (the plan of 21.11): the titles that are whole
    assert as_list('["Nessa\'s Fish", "Letter", "Far Hu') == ["Nessa's Fish", "Letter"]
    # an element that is a list's text is that list's elements
    assert as_list(['["Far Hunt", "Letter"]', "Owls"]) == ["Far Hunt", "Letter", "Owls"]
    # what is no list's text is one element: a title, also one in brackets as the app writes them
    assert as_list("Far Hunt") == ["Far Hunt"] and as_list("[Far Hunt]") == ["[Far Hunt]"]
    assert as_list("[Far Hunt, Letter]") == ["[Far Hunt, Letter]"]  # (a title may hold a comma)
    assert as_list(None) == [] and as_list("") == [] and as_list(["A", 2]) == ["A", 2] and as_list(3) == [3]


def test_the_lists_of_every_tool_are_lists():
    args = list_args("plan_route", {"skip": '["Far Hunt"]', "new_quests": True, "end_x": 5,
                                    "then": '[{"zone": "Darnassus", "via_x": 1}]',
                                    "extra": ['{"title": "Trainer", "zone": "Darnassus", "x": 40, "y": 9}']})
    assert args == {"skip": ["Far Hunt"], "new_quests": True, "end_x": 5, "then": [{"zone": "Darnassus", "via_x": 1}],
                    "extra": [{"title": "Trainer", "zone": "Darnassus", "x": 40, "y": 9}]}
    # the lists inside the objects of a list: a long route's parts
    parts = list_args("long_route", {"op": "add", "parts": json.dumps([{"zone": "Wetlands", "quests": '["A", "B"]',
                                                                         "skip": "C"}])})
    assert parts == {"op": "add", "parts": [{"zone": "Wetlands", "quests": ["A", "B"], "skip": ["C"]}]}
    assert list_args("edit_route", {"remove": '["2", "Byancie"]', "stop_tracking": "all"}) == {
        "remove": ["2", "Byancie"], "stop_tracking": ["all"]}
    assert list_args("way_to", {"zone": "Ironforge", "avoid": "Tram"})["avoid"] == ["Tram"]
    assert list_args("propose_auction_cancel", {"auctions": "[1, 3]"})["auctions"] == [1, 3]
    # what is no list stays as it is, and so does a tool the app does not have
    assert list_args("mark_on_map", {"title": "[Owls]", "x": 1, "y": 2}) == {"title": "[Owls]", "x": 1, "y": 2}
    assert list_args("no_such_tool", {"skip": '["A"]'}) == {"skip": '["A"]'}


TELDRASSIL = {"player": {"coords": "50.0, 50.0", "map": "Teldrassil", "zone": "Teldrassil", "level": 10}, "quests": [
    {"id": 1, "title": "Far Hunt", "status": "in progress", "level": 10, "turnIn": "Giver (Teldrassil 50.0, 60.0)",
     "whereToGet": ["Boar: kill Boar (level 9) — Teldrassil 80.0, 50.0 (2400 m, 9 spawn points in your zone)"]},
    {"id": 2, "title": "Letter", "status": "READY TO TURN IN", "level": 10, "turnIn": "Postman (Teldrassil 65.0, 50.0)"},
    {"id": 3, "title": "Owls", "status": "READY TO TURN IN", "level": 10, "turnIn": "Elder (Teldrassil 55.0, 50.0)"}]}


def _stops(ctx):
    return [m["title"].split(". ", 1)[1] for m in ctx.marks]


def test_a_skip_written_as_text_leaves_the_quests_out(env):  # noqa: F811
    svc, addons, _ = env
    ctx = _ctx(svc, addons, TELDRASSIL)
    text, err = svc.run_tool(ctx, "plan_route", {"skip": '["Far Hunt", "Letter"]'})
    assert not err and _stops(ctx) == ["Elder"], text
    assert "[Far Hunt]: left out as asked" in text and "[Letter]: left out as asked" in text
    ctx = _ctx(svc, addons, TELDRASSIL)
    text, err = svc.run_tool(ctx, "plan_route", {"skip": "['Owls']", "first": '["Letter"]'})
    assert not err and _stops(ctx)[0] == "Postman" and "Elder" not in _stops(ctx), text


def test_a_skip_kept_as_text_in_the_plan_of_the_route_is_read_as_a_list(env):  # noqa: F811
    """The plan of 21.11 kept the model's text as it came, cut off: an update planned with it left nothing out."""
    svc, addons, tmp = env
    data = tmp / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "route_plans.json").write_text(json.dumps({"c": {"skip": '["Far Hunt", "Letter", "Ow', "taken": [1, 2, 3]}}))
    snapshot = dict(TELDRASSIL, marks=["1. Elder — Teldrassil 55.0, 50.0 (100 m)", "2. Postman — Teldrassil 65.0, 50.0"])
    ctx = _ctx(svc, addons, snapshot)
    ctx.conv = "c"
    svc.plan_again(ctx)
    assert _stops(ctx) == ["Elder"]
    assert svc._plans()["c"]["skip"] == ["Far Hunt", "Letter"]


def test_a_stop_to_take_off_written_as_text_is_taken_off(env):  # noqa: F811
    svc, addons, _ = env
    ctx = _ctx(svc, addons, ROUTE_ON_THE_MAP)
    text, err = svc.run_tool(ctx, "edit_route", {"remove": '["3. Oracle Glade Moonwell", "bloodfeather rogue"]'})
    assert not err and ctx.route_edit == {"remove": [{"title": "Bloodfeather Rogue", "x": 37.3, "y": 37.8},
                                                     {"title": "Oracle Glade Moonwell", "x": 38.4, "y": 34.1}]}, text
