"""The add-on's window in the add-on simulator (the whole add-on, as the game loads it): it builds, the Settings tab
sends no AI settings (they are chosen in the app window) and shows the AI the app reported."""

from datetime import datetime

from addonsim import Sim, install_game

from addonsim.sim import _s

# every Button and CheckButton on the Settings tab, in the order they were made, by their label
CONTROLS = r"""
local info
local function find(f)
  for _, r in ipairs({ f:GetRegions() }) do
    if r:GetObjectType() == "FontString" and (r:GetText() or ""):find("^In use:") then return r end
  end
end
local f = EnumerateFrames()
while f and not info do info = find(f) f = EnumerateFrames(f) end
local out = {}
local function walk(frame)
  for _, c in ipairs({ frame:GetChildren() }) do
    local kind = c:GetObjectType()
    if kind == "Button" then
      out[#out + 1] = c:GetText() or "?"
    elseif kind == "CheckButton" then
      local label
      for _, r in ipairs({ c:GetRegions() }) do
        if r:GetObjectType() == "FontString" and r:GetText() then label = r:GetText() end
      end
      out[#out + 1] = "[x]" .. (label or "?")
    end
    walk(c)
  end
end
walk(info:GetParent())
return table.concat(out, "\n")
"""

# the grid of data check boxes: how many, its height, how low its lowest box reaches, and whether the next heading
# ("Appearance") starts below it
GRID = r"""
local grid
local f = EnumerateFrames()
while f and not grid do
  if f:GetObjectType() == "CheckButton" then
    for _, r in ipairs({ f:GetRegions() }) do
      if r:GetObjectType() == "FontString" and r:GetText() == "Professions" then grid = f:GetParent() end
    end
  end
  f = EnumerateFrames(f)
end
local boxes, lowest = 0, 0
for _, c in ipairs({ grid:GetChildren() }) do
  if c:GetObjectType() == "CheckButton" then
    boxes = boxes + 1
    lowest = math.max(lowest, grid:GetTop() - c:GetBottom())
  end
end
local appearance
for _, r in ipairs({ grid:GetParent():GetRegions() }) do
  if r:GetObjectType() == "FontString" and r:GetText() == "Appearance" then appearance = r end
end
return boxes, grid:GetHeight(), lowest, appearance:GetTop() <= grid:GetBottom()
"""

def _ai_line(sim):
    return next(t for t in sim.texts() if t.startswith("In use:"))

def test_settings_tab_sends_no_ai_settings_and_shows_the_ai_in_use(tmp_path):
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 10, 12, 0)).start()
    sim.slash("/fai")
    sim.click("Settings")
    assert "not known yet" in _ai_line(sim)
    controls = sim.lua(CONTROLS).decode().split("\n")
    # no provider, model, thinking level, key or web search controls are left in the game
    assert controls[0] == "Refresh" and "Center window" in controls and "13" in controls
    assert "[x]Bags & bank" in controls
    for gone in ("OpenRouter", "Gemini", "Claude Code (subscription)", "Set", "Save", "Auto", "Always", "Never", "low",
                 "max"):
        assert gone not in controls
    # every control, as a player clicks it; the data check boxes twice, so they end as they were
    for label in controls:
        if label.startswith("[x]"):
            sim.click(label[3:])
            sim.click(label[3:])
        else:
            sim.click(label)
    sim.run(1)
    sent = sim.sent_messages()
    assert [m["type"] for m in sent] == ["status"]  # Refresh asks the app for the AI in use; nothing else goes out
    sections = sim.lua("local s = ForeverAIDB.sections return s.bags, s.chat, s.progress, s.professions")
    assert sections == (True, False, True, True)  # the data check boxes were clicked back
    assert "[x]Progress" in controls and "[x]Professions" in controls
    # the data grid grows with its check boxes: the last row fits and the next heading comes below it
    boxes, grid_h, lowest, below = sim.lua(GRID)
    assert boxes == 13 and grid_h == 5 * 24 and lowest <= grid_h and below is True
    # the progress box: off stops the section, on again restores it
    sim.click("Progress")
    assert sim.lua("return ForeverAIDB.sections.progress") is False
    sim.click("Progress")
    # /fai progress and /fai professions print what was collected; they are not questions
    chat = len(sim.chat)
    sim.slash("/fai progress")
    sim.slash("/fai   professions ")
    sim.run(1)
    assert len(sim.chat) > chat and sim.sent_messages() == []

    # the app answers the status request (through the inboxes, as the app does)
    sim.deliver({"kind": "status", "final": True, "msgId": sent[0]["msgId"],
                 "status": {"provider": "claude_code", "claude": {"model": "claude-haiku-5-5", "effort": "high"},
                            "searchMode": "auto", "model": "openai/gpt-6-luna",
                            "gemini": {"model": "gemini-flash-latest"},
                            "memory": [{"id": 1, "text": "likes fishing"}]}})
    sim.run(4)
    assert _ai_line(sim) == "In use: Claude Code · haiku 5 5 · thinking high  ·  web search: auto"
    assert "Claude  haiku 5 5  ·  high" in sim.texts()  # the header
    assert sim.lua("return ForeverAI.pending") is None

    # the AI was changed in the app window: the first reply to the next question says so
    sim.ask("hi")
    sim.run(1)
    q = sim.sent_messages()[-1]
    assert q["type"] == "question" and q["text"] == "hi"
    sim.deliver({"kind": "answer", "final": False, "msgId": q["msgId"], "text": "", "phase": "Thinking…",
                 "ai": {"provider": "gemini", "model": "openai/gpt-6-luna", "searchMode": "never",
                        "claude": {"model": "claude-haiku-5-5", "effort": "high"},
                        "gemini": {"model": "gemini-3.8-flash"}}})
    sim.run(4)
    assert "Gemini  3.8-flash" in sim.texts()
    sim.click("Settings")
    assert _ai_line(sim) == "In use: Google Gemini · gemini-3.8-flash  ·  web search: off"
    assert sim.lua("return ForeverAIDB.status.memory[1].text") == b"likes fishing"
    assert sim.lua("return ForeverAI.pending ~= nil") is True

    # a narrow window: the long lines wrap and the rows below move down
    content = "local c = ... return c:GetWidth(), c:GetHeight()"
    info_width = """
      local f = EnumerateFrames()
      while f do
        for _, r in ipairs({ f:GetRegions() }) do
          if r:GetObjectType() == "FontString" and (r:GetText() or ""):find("^In use:") then
            return r:GetWidth(), r:GetParent()
          end
        end
        f = EnumerateFrames(f)
      end"""
    width, child = sim.lua(info_width)
    child_w, wide = sim.lua(content, child)
    assert abs(width - (child_w - 10)) < 0.01
    sim.lua("ForeverAIFrame:SetSize(250, 600)")
    sim.step(2)
    width, _ = sim.lua(info_width)
    child_w, narrow = sim.lua(content, child)
    assert abs(width - (child_w - 10)) < 0.01 and narrow > wide > 0
    assert sim.errors == []
    sim.close()

# every data check box's label: how far its right end lies from the scrolled content's right edge (negative: cut off),
# the number of columns, and whether two boxes overlap
FIT = r"""
local grid
local f = EnumerateFrames()
while f and not grid do
  if f:GetObjectType() == "CheckButton" then
    for _, r in ipairs({ f:GetRegions() }) do
      if r:GetObjectType() == "FontString" and r:GetText() == "Professions" then grid = f:GetParent() end
    end
  end
  f = EnumerateFrames(f)
end
local right, room, lefts, boxes = grid:GetParent():GetRight(), math.huge, {}, {}
for _, c in ipairs({ grid:GetChildren() }) do
  if c:GetObjectType() == "CheckButton" then
    for _, r in ipairs({ c:GetRegions() }) do
      if r:GetObjectType() == "FontString" and r:GetText() then
        room = math.min(room, right - (r:GetLeft() + r:GetStringWidth()))
        boxes[#boxes + 1] = { c:GetLeft(), r:GetLeft() + r:GetStringWidth(), c:GetTop() }
      end
    end
    lefts[math.floor(c:GetLeft() + 0.5)] = true
  end
end
local cols, overlap = 0, false
for _ in pairs(lefts) do cols = cols + 1 end
for i, a in ipairs(boxes) do
  for j, b in ipairs(boxes) do
    if i ~= j and math.abs(a[3] - b[3]) < 1 and a[1] < b[1] and a[2] > b[1] then overlap = true end
  end
end
return room, cols, overlap
"""

def test_data_check_boxes_fit_the_window(tmp_path):
    """The longest labels (Nearby players, Professions, Open windows) are never cut off: three columns in the default
    window, fewer when it is narrow or the font is big."""
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 10, 12, 0)).start()
    sim.slash("/fai")
    sim.click("Settings")
    seen = {}
    for w, font in ((470, 13), (470, 15), (380, 12), (380, 13), (380, 15), (1000, 15), (300, 15)):
        sim.click(str(font))
        sim.lua("ForeverAIFrame:SetSize(...)", w, 600)
        sim.step(2)
        room, cols, overlap = sim.lua(FIT)
        assert room >= 0 and not overlap, (w, font, room)
        boxes, grid_h, lowest, below = sim.lua(GRID)
        assert grid_h == -(-13 // cols) * 24 and lowest <= grid_h and below is True, (w, font, cols)
        seen[(w, font)] = cols
    assert seen[(470, 13)] == seen[(470, 15)] == seen[(1000, 15)] == 3  # the default window keeps three columns
    assert seen[(300, 15)] < 3  # how many fit at 380 depends on the font (the simulator uses an installed one)
    assert sim.errors == []
    sim.close()

def test_the_header_shows_the_free_requests_of_a_free_model(tmp_path):
    """A free OpenRouter model costs nothing: the header shows the free requests left today, not the balance (and no
    low-balance warning); a paid model shows the balance as before."""
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 10, 12, 0)).start()
    sim.slash("/fai")
    sim.run(1)
    base = {"provider": "openrouter", "model": "google/gemma-4-31b-it:free", "searchMode": "never",
            "balance": 0.0, "lowBalance": 1.0}

    def header(status):  # the footer line, with its colour codes
        sim.lua("ForeverAIDB.status = ...; ForeverAI.UI.UpdateHeader()", status)
        texts = [_s(item.text) for item in sim._wow.visibleTexts().values()]
        return [t for t in texts if "web search:" in t and "In use" not in t]

    assert header({**base, "free": {"left": 37, "limit": 50}}) == [
        "|cff5dff9dfree: 37 of 50 left today|r   web search: off"]
    assert "OpenRouter  gemma-4-31b-it:free" in " ".join(sim.texts())
    # few left: red, as a low balance is
    assert header({**base, "free": {"left": 3, "limit": 50}})[0].startswith("|cffff5555free: 3 of 50 left today|r")
    # not known yet (an empty table from the app)
    assert header({**base, "free": {}})[0].startswith("|cff5dff9dfree|r   ")
    # a paid model: the balance, red below the low-balance mark
    paid = {**base, "model": "openai/gpt-6-luna", "searchMode": "auto"}
    assert header(paid) == ["|cffff5555$0.00|r   web search: auto"]
    assert header({**paid, "balance": 6.17}) == ["|cff5dff9d$6.17|r   web search: auto"]

# the header: the version label, the pill's right edge and text, and the left edge of "+ New"
HEADER = r"""
local ver, pill, new
local f = EnumerateFrames()
while f do
  if f:GetObjectType() == "Button" and f:GetText() == "+ New" then new = f end
  for _, r in ipairs({ f:GetRegions() }) do
    if r:GetObjectType() == "FontString" then
      local t = r:GetText() or ""
      if t:find("OpenRouter", 1, true) and r:GetParent() ~= f:GetParent() and t:find("|r  ", 1, true) then pill = r end
      if t:find("^v%d") then ver = r end
    end
  end
  f = EnumerateFrames(f)
end
return ver and ver:GetText(), pill:GetParent():GetRight(), new:GetLeft(), pill:IsTruncated(), ver and ver:GetRight(),
       pill:GetParent():GetLeft()
"""

def test_the_header_shows_the_version_and_fits_a_long_model_name(tmp_path):
    """The window's title has the add-on's version next to it; the model's pill ends before "+ New", and in a narrow
    window a long model name is cut short instead of running under the button."""
    import re
    from pathlib import Path
    toc = (Path(__file__).resolve().parents[2] / "addon" / "ForeverAI" / "ForeverAI.toc").read_text()
    version = re.search(r"^## Version: (\S+)", toc, re.M).group(1)
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 10, 12, 0)).start()
    sim.slash("/fai")
    sim.run(1)
    sim.lua("ForeverAIDB.status = ...; ForeverAI.UI.UpdateHeader()",
            {"provider": "openrouter", "model": "nvidia/nemotron-3-ultra-550b-a55b:free", "searchMode": "never"})
    sim.run(1)
    text, pill_right, new_left, cut, ver_right, pill_left = sim.lua(HEADER)
    assert _s(text) == f"v{version}"
    assert ver_right < pill_left  # the version comes before the pill
    assert pill_right < new_left and not cut  # the default window has room for the whole name
    sim.lua("ForeverAIFrame:SetSize(380, 500)")  # the narrowest window
    sim.run(1)
    text, pill_right, new_left, cut, _, _ = sim.lua(HEADER)
    assert pill_right <= new_left and cut
    sim.lua("ForeverAIFrame:SetSize(700, 500)")  # wider again: the whole name is back
    sim.run(1)
    assert not sim.lua(HEADER)[3]

def test_settings_list_the_add_ons_it_works_with_and_whether_each_is_loaded(tmp_path):
    """"W UI addona info czy dany addon jest załadowany, ptaszek lub X"."""
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 10, 12, 0)).start()
    sim.lua("local loaded = C_AddOns.IsAddOnLoaded C_AddOns.IsAddOnLoaded = function(n) return n == 'Questie' or loaded(n) end")
    sim.slash("/fai")
    sim.click("Settings")
    # (the lines as the add-on wrote them: the simulator's texts() shows what is in view, without the marks)
    lines = sim.lua("""
      local out, f = {}, EnumerateFrames()
      while f do
        for _, r in ipairs({ f:GetRegions() }) do
          local t = r:GetObjectType() == "FontString" and r:GetText()
          if t and t:find("ReadyCheck", 1, true) then out[#out + 1] = t end
        end
        f = EnumerateFrames(f)
      end
      return table.concat(out, "\\n")
    """).decode().split("\n")
    # Questie, TomTom, Leatrix Maps, Auctionator, Pawn, GearQuest Forever, DungeonJournal, ForeverMapNotes, Tamed
    assert len(lines) == 9
    questie = next(t for t in lines if "Questie" in t)
    tomtom = next(t for t in lines if "TomTom" in t)
    assert "ReadyCheck-Ready" in questie and "(not loaded)" not in questie  # a tick
    assert "ReadyCheck-NotReady" in tomtom and tomtom.endswith("(not loaded)|r")  # a cross
    assert "Questie  quests around you and in other zones, where their targets are, routes" in sim.texts()
    sim.close()

# the Leatrix Maps line of the Settings tab as the add-on wrote it, whether it runs into the line below it, and
# whether the game cut it short
LEATRIX = r"""
local line, below
local f = EnumerateFrames()
while f do
  for _, r in ipairs(f:GetNumRegions() < 200 and { f:GetRegions() } or {}) do -- (not the cells of the data block)
    local t = r:GetObjectType() == "FontString" and r:GetText()
    if t and t:find("ReadyCheck", 1, true) and t:find("Leatrix Maps", 1, true) then line = r end
    if t and t:find("ReadyCheck", 1, true) and t:find("Auctionator", 1, true) then below = r end
  end
  f = EnumerateFrames(f)
end
return line:GetText(), line:GetBottom() >= below:GetTop(), line:IsTruncated(), line:GetHeight()
"""
WAYS_MISSING = {"source": "builtin", "count": 3, "file": "missing"}
WAYS_READ = {"source": "leatrix", "count": 152, "file": "read"}

def _status(sim, ways):
    """A status from the app, the way it arrives with every reply (no "ways": an app older than 0.10.1)."""
    sim.lua("ForeverAI.OnMessage(...)", {"kind": "status", "final": True, "status": {
        "provider": "openrouter", "model": "openai/gpt-6-luna", "searchMode": "auto", **({"ways": ways} if ways else {})}})
    sim.run(1)

def test_the_leatrix_maps_line_says_whether_the_app_has_its_file(tmp_path):
    """The app reads the ways between zones from Leatrix Maps' file whether or not the add-on is enabled in the game,
    and the line said only whether it was loaded: the player who swapped it for another map add-on was never told
    that the app had lost every way between zones. The line says what the app has now, and, when it has none, why
    and that the folder alone is enough."""
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 29, 12, 0)).start()
    sim.lua("local loaded = C_AddOns.IsAddOnLoaded "
            "C_AddOns.IsAddOnLoaded = function(n) return (LEATRIX_LOADED and n == 'Leatrix_Maps') or loaded(n) end")
    sim.slash("/fai")
    sim.click("Settings")
    tick, cross = "ReadyCheck-Ready:", "ReadyCheck-NotReady:"
    warning = ("\n|cffffc060Without it the app knows only 3 ways between zones, so routes into other zones are only "
               "approximate. The Leatrix_Maps folder in Interface\\AddOns is enough, even with the add-on disabled in the "
               "game.|r")

    heights = {}

    def line(ways, loaded=False):
        sim.lua("LEATRIX_LOADED = ...", loaded)
        _status(sim, ways)
        text, clear, cut, height = sim.lua(LEATRIX)
        assert clear and not cut, ways  # a line that wraps pushes the next one down; nothing is cut off
        heights[_s(text)] = height
        return _s(text)

    old = line(None)  # an app that does not say: whether the add-on is loaded, as before
    assert cross in old and old.endswith("tram, dungeons (not loaded)|r")
    gone = line(WAYS_MISSING)
    assert cross in gone and gone.endswith("tram, dungeons (no Leatrix_Maps folder)|r" + warning)
    assert heights[gone] > heights[old] * 2  # (the warning takes lines of its own, and the next line is below them)
    off = line(WAYS_READ)  # the add-on disabled in the game, its folder there: the app has every way
    assert tick in off and off.endswith("tram, dungeons (not loaded; the app reads its file: 152 ways)|r")
    on = line(WAYS_READ, loaded=True)
    assert tick in on and on.endswith("tram, dungeons (the app reads its file: 152 ways)|r")
    unread = line({"source": "builtin", "count": 3, "file": "empty"})
    assert cross in unread and unread.endswith("tram, dungeons (the app cannot read the ways in its file)|r" + warning)
    # loaded in the game, and the app sees no folder: the app looks into another game folder than the one played
    elsewhere = line(WAYS_MISSING, loaded=True)
    assert cross in elsewhere and "(loaded, but the app finds no Leatrix_Maps folder)|r" + warning in elsewhere
    # a narrow window and the largest font: the warning wraps, and the lines below make room for it
    sim.lua("ForeverAIFrame:SetSize(380, 600)")
    sim.click("15")
    sim.run(1)
    assert line(WAYS_MISSING).endswith(warning)
    assert sim.errors == []
    sim.close()

# a click on the x of the chip that explains itself (the warning); false when no such chip is shown
CHIP_X = r"""
local f = EnumerateFrames()
while f do
  if f.hint and f.close and f:IsVisible() then f.close:Click() return true end
  f = EnumerateFrames(f)
end
return false
"""

def test_the_route_strip_warns_when_a_route_leaves_the_zone_without_the_ways(tmp_path):
    """Without Leatrix Maps the arrow no longer led into the next zone and the player did not know why. When the
    route leads out of the zone the player is in and the app knows no ways between zones, the strip says so, with
    why and what to do over it; a route in the player's own zone needs no ways, and says nothing."""
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 29, 12, 0)).start()
    sim.slash("/fai")
    warn = "No ways between zones: Leatrix Maps not found"
    here = '{ title = "Gwennyth Bly\'Leggonde", x = 37.5, y = 41.2 }'
    there = '{ title = "Maestra\'s Post", zone = "Ashenvale", x = 36.6, y = 32.6 }'

    def route(*stops):
        sim.lua("ForeverAI.UI.MarksCard({ %s })" % ", ".join(stops))
        sim.run(1)
        return sim.texts()

    _status(sim, WAYS_MISSING)
    texts = route(here)  # the player's own zone (Darkshore)
    assert "Route (1)" in texts and warn not in texts
    texts = route(here, there)
    assert "Route (2)" in texts and warn in texts
    sim.hover(warn)  # why, and what to do
    tip = "\n".join(sim.texts())
    assert "The ForeverAI app knows only 3 ways between zones: it reads them from Leatrix Maps, and it finds no " \
           "Leatrix_Maps folder in Interface\\AddOns." in tip
    assert "This route goes into another zone, so its way there is only approximate" in tip
    assert "The Leatrix_Maps folder in Interface\\AddOns is enough, even with the add-on disabled in the game." in tip
    sim.leave()
    assert "This route goes into another zone" not in "\n".join(sim.texts())
    # the folder is put back: the next status says so, and the warning goes without the route changing
    _status(sim, WAYS_READ)
    assert warn not in sim.texts() and "Route (2)" in sim.texts()
    _status(sim, WAYS_MISSING)
    assert warn in sim.texts()
    _status(sim, {"source": "builtin", "count": 3, "file": "empty"})
    assert "No ways between zones: Leatrix Maps unreadable" in sim.texts()
    _status(sim, None)  # an app older than 0.10.1 does not say: no warning
    assert not any(t.startswith("No ways between zones") for t in sim.texts())
    _status(sim, WAYS_MISSING)
    # the stop in the player's zone is done: the rest is in Ashenvale; the player walks there, and needs no ways now
    texts = route(there)
    assert warn in texts
    sim._wow.player.mapID, sim._wow.player.zone = 1440, "Ashenvale"
    sim._wow.fire(b"ZONE_CHANGED_NEW_AREA")
    sim.run(1)
    assert warn not in sim.texts() and "Route (1)" in sim.texts()
    sim._wow.player.mapID, sim._wow.player.zone = 1439, "Darkshore"
    sim._wow.fire(b"ZONE_CHANGED_NEW_AREA")
    sim.run(1)
    assert warn in sim.texts()
    # the way into another zone as a stop of its own, in the player's zone, leads out of it too
    texts = route('{ title = "To Ashenvale", x = 43.5, y = 92.0, tasks = { { kind = "travel", zone = "Ashenvale" } } }')
    assert warn in texts
    # its x hides it until /reload, also for the next route
    assert sim.lua(CHIP_X) is True
    sim.run(1)
    assert warn not in sim.texts() and "Route (1)" in sim.texts()
    assert warn not in route(here, there)
    sim.reload()
    sim.slash("/fai")
    sim.run(2)
    assert warn in sim.texts()  # (the last status is kept with the saved variables)
    assert sim.errors == []
    sim.close()

def test_putting_leatrix_maps_back_ends_the_warning_without_restarting_the_app(tmp_path):
    """End to end, through the real app: without the folder a route into Ashenvale is flagged, and Settings say why.
    The player puts the folder back (the add-on stays off in the game) and asks again: the app has read it, the
    warning is gone and the line says that the app reads the file."""
    from addonsim import App
    from foreverai import ways
    game, data = tmp_path / "game", tmp_path / "data"
    warn = "No ways between zones: Leatrix Maps not found"
    mark = {"text": "Marked Maestra's Post.", "tools": [{"name": "mark_on_map", "args": {
        "title": "Maestra's Post", "zone": "Ashenvale", "x": 36.6, "y": 32.6}}]}
    try:
        with App(game, data, replies=[mark, mark], pool=60):
            sim = Sim(game, realtime=True, clock=datetime(2026, 11, 29, 12, 0)).start()
            try:
                sim.ask("Where is Maestra's Post?")
                sim.wait_answer(60)
                assert warn in sim.texts() and "Route (1)" in sim.texts()
                folder = game / "Interface" / "AddOns" / "Leatrix_Maps"
                folder.mkdir()
                (folder / "Leatrix_Maps_Icons.lua").write_text(
                    '\t\t--[[Darkshore]] [1439] = {\n'
                    '\t\t\t{"Arrow", 43.5, 92.0, L["Ashenvale"], nil, arTex, nil, nil, nil, nil, nil, 3.1, 1440},\n'
                    '\t\t},\n\t\t--[[Ashenvale]] [1440] = {\n'
                    '\t\t\t{"Arrow", 28.9, 13.6, L["Darkshore"], nil, arTex, nil, nil, nil, nil, nil, 0, 1439},\n'
                    '\t\t},\n', encoding="utf-8")
                sim.ask("And now?")
                sim.wait_answer(60)
                assert warn not in sim.texts() and "Route (1)" in sim.texts()
                sim.click("Settings")
                text = _s(sim.lua(LEATRIX)[0])
                assert "ReadyCheck-Ready:" in text and text.endswith("(not loaded; the app reads its file: 2 ways)|r")
                assert sim.errors == []
            finally:
                sim.close()
        assert ways.known() == {"source": "leatrix", "count": 2}
    finally:
        ways.use_icons(None)

def test_the_arrow_keys_bring_back_what_was_sent_before(tmp_path):
    """"Jak daję strzałkę w górę, to powinno dawać wiadomość wyżej i wyżej i wyżej, taka historia jak w cmd, żebym mógł
    wysłać ponownie wiadomości, które wcześniej wysłałem"."""
    install_game(tmp_path / "game", pool=40)
    sim = Sim(tmp_path / "game", clock=datetime(2026, 11, 10, 12, 0)).start()
    sim.slash("/fai")
    quiet = 'ForeverAI.Ask = function(text) SENT = (SENT and SENT .. "|" or "") .. text return true end'
    sim.lua(quiet)  # nothing is sent to the app, so no answer is waited for

    def send(text):
        sim.type(text)
        sim.key("ENTER")

    def shown():
        return sim.lua("local b = ... return b:GetText()", sim._wow.focusedEditBox()).decode()

    sim.click("Ask… (Alt+click an item, spell or quest to tag it)")
    send("gdzie oddac questa")
    send("wystaw bear meat na AH")
    send("co mam wystawione?")
    sim.type("pol zdania")
    sim.key("UP")
    assert shown() == "co mam wystawione?"
    sim.key("UP")
    assert shown() == "wystaw bear meat na AH"
    sim.key("UP")
    sim.key("UP")  # the oldest one stays
    assert shown() == "gdzie oddac questa"
    sim.key("DOWN")
    assert shown() == "wystaw bear meat na AH"
    sim.key("ENTER")  # sent again, and it is the newest now
    assert sim.lua("return SENT").decode().endswith("|co mam wystawione?|wystaw bear meat na AH")
    sim.key("UP")
    assert shown() == "wystaw bear meat na AH"
    sim.key("DOWN")
    assert shown() == ""  # past the newest: back to what was being typed (nothing, after a send)
    sim.type("nowe pytanie")
    sim.key("UP")
    sim.key("DOWN")
    assert shown() == "nowe pytanie"  # the draft is not lost
    # kept for the character: there after a /reload
    sim.key("ENTER")
    sim.reload()
    sim.lua(quiet)
    sim.slash("/fai")
    sim.click("Ask… (Alt+click an item, spell or quest to tag it)")
    sim.key("UP")
    assert shown() == "nowe pytanie"
    sim.key("UP")
    assert shown() == "wystaw bear meat na AH"
    assert sim.errors == []
    sim.close()
