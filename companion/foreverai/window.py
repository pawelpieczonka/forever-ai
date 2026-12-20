"""The ForeverAI window: shows that the app is running, what it is connected to, the knowledge base state with an
"Update now" button, new versions of the app (updates.py), the AI settings (provider, model, thinking level, web
search) and a short English activity log. It asks for an OpenRouter or Google Gemini key when Claude Code is not
available. Closing the window quits the app."""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import __version__, claude_code, config
from .openrouter import is_free
from .osutil import WINDOWS, open_path, open_terminal

log = logging.getLogger("foreverai")

BG, PANEL, FG, DIM, ACCENT, WARN = "#14181d", "#1c2229", "#e6e9ec", "#8b96a3", "#3ddc97", "#ffb84d"
FIELD, HOVER = "#262e37", "#26303a"
# Linux: fontconfig names (an unknown family such as Consolas would fall back to a proportional font)
UI, MONO, TITLE = ("Segoe UI", "Consolas", ("Segoe UI Semibold", 16)) if WINDOWS else \
    ("Sans", "Monospace", ("Sans", 16, "bold"))


class _QueueHandler(logging.Handler):
    """Activity lines and warnings from any thread -> the window (polled on the Tk thread)."""

    def __init__(self, q: queue.Queue):
        super().__init__(level=logging.INFO)
        self.q = q

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == "foreverai.activity" or record.levelno >= logging.WARNING:
            try:
                text = record.getMessage()
            except Exception:
                return
            if record.levelno >= logging.WARNING and record.name != "foreverai.activity":
                text = "Warning: " + text.splitlines()[0][:160]
            self.q.put((record.created, record.levelno, text))


def ask_game_dir(parent: tk.Misc | None = None) -> str | None:
    from .setup_game import normalize_game_dir
    initial = None
    if not WINDOWS:
        _show_hidden_toggle(parent)
        games = os.path.expanduser("~/Games")
        initial = games if os.path.isdir(games) else os.path.expanduser("~")
    while True:
        d = filedialog.askdirectory(parent=parent, title="Select the World of Warcraft folder", initialdir=initial)
        if not d:
            return None
        found = normalize_game_dir(d)
        if found:
            return str(found)
        messagebox.showwarning("ForeverAI", f"WoW Forever ({os.path.join('_forever_', 'Wow.exe')}) not found in this "
                               "folder.", parent=parent)


def _show_hidden_toggle(parent: tk.Misc | None) -> None:
    """The Tk folder dialog on Linux hides dot folders (~/.wine, ~/.local/share/...) without a way to show them;
    this adds the "Show hidden" toggle."""
    w = parent or tk._default_root
    if w is None:
        return
    try:
        w.tk.call("catch", "tk_getOpenFile -foobarbaz")  # loads the dialog code, so its variables exist
        w.tk.call("set", "::tk::dialog::file::showHiddenBtn", "1")
        w.tk.call("set", "::tk::dialog::file::showHiddenVar", "0")
    except tk.TclError:
        pass


class AppWindow:
    def __init__(self):
        self.root = tk.Tk(className="ForeverAI")  # the WM class matches StartupWMClass of the Linux launcher
        self.root.title("ForeverAI")
        self.root.configure(bg=BG)
        self.root.geometry("660x660")
        self.root.minsize(540, 560)
        try:
            from .setup_game import bundle_root
            if WINDOWS:
                self.root.iconbitmap(str(bundle_root() / "assets" / "foreverai.ico"))
            else:  # X11 has no .ico support; kept in self: Tk drops an image nobody references
                self._icon = tk.PhotoImage(file=str(bundle_root() / "assets" / "foreverai.png"))
                self.root.iconphoto(True, self._icon)
        except Exception:
            pass
        self.q: queue.Queue = queue.Queue()
        logging.getLogger("foreverai").addHandler(_QueueHandler(self.q))
        self.comp = None
        self._build()

    # ---------------------------------------------------------------- layout
    def _build(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TButton", background=PANEL, foreground=FG, borderwidth=0, padding=(10, 4))
        style.map("TButton", background=[("active", HOVER), ("disabled", "#1a1f25")],
                  foreground=[("disabled", DIM)])
        style.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=FG, arrowcolor=FG,
                        bordercolor=FIELD, lightcolor=FIELD, darkcolor=FIELD, selectbackground=FIELD,
                        selectforeground=FG, padding=(6, 2))
        style.map("TCombobox", fieldbackground=[("readonly", FIELD), ("disabled", "#1a1f25")],
                  background=[("active", HOVER)], foreground=[("disabled", DIM)],
                  selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)])
        for opt, value in (("background", FIELD), ("foreground", FG), ("selectBackground", HOVER),
                           ("selectForeground", FG)):
            self.root.option_add(f"*TCombobox*Listbox.{opt}", value)  # the drop-down list

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=16, pady=(14, 4))
        tk.Label(top, text="ForeverAI", bg=BG, fg=ACCENT, font=TITLE).pack(side="left")
        self.version = tk.Label(top, text=f"v{__version__}", bg=BG, fg=DIM, font=(UI, 9))
        self.version.pack(side="left", anchor="s", padx=(6, 0), pady=(0, 3))
        self.state = tk.Label(top, text="● Starting…", bg=BG, fg=WARN, font=(UI, 10))
        self.state.pack(side="right")

        grid = tk.Frame(self.root, bg=PANEL)
        grid.pack(fill="x", padx=16, pady=10)
        grid.columnconfigure(1, weight=1)
        self.rows = {}
        for i, (key, label) in enumerate((("game", "Game"), ("addon", "Add-on"), ("ai", "AI"),
                                          ("kb", "Knowledge base"), ("updates", "Updates"))):
            tk.Label(grid, text=label, bg=PANEL, fg=DIM, font=(UI, 9), anchor="nw" if key == "updates" else "w").grid(
                row=i, column=0, sticky="nw" if key == "updates" else "w", padx=(10, 12), pady=5)
            if key == "updates":  # the state, and under it whether new versions install by themselves
                cell = self.update_cell = tk.Frame(grid, bg=PANEL)
                cell.grid(row=i, column=1, sticky="we", pady=5)
            v = tk.Label(cell if key == "updates" else grid, text="…", bg=PANEL, fg=FG, font=(UI, 9), anchor="w",
                         justify="left", wraplength=380)
            if key == "updates":
                v.pack(fill="x")
            else:
                v.grid(row=i, column=1, sticky="we", pady=5)
            self.rows[key] = v
        self.change_btn = ttk.Button(grid, text="Change…", command=self._change_game)
        self.change_btn.grid(row=0, column=2, padx=8)
        self.update_btn = ttk.Button(grid, text="Update now", command=self._update_kb)
        self.update_btn.grid(row=3, column=2, padx=8)
        self.app_btn = ttk.Button(grid, text="Check now", command=self._update_app)
        self.app_btn.grid(row=4, column=2, padx=8, sticky="n", pady=(2, 0))
        self.app_btn.grid_remove()  # shown with the button of the update's state
        self.auto_update = tk.BooleanVar(value=bool(config.SettingsStore().settings.auto_update))
        self.auto_box = tk.Checkbutton(self.update_cell, text="Install updates automatically", variable=self.auto_update,
                                       command=self._toggle_auto, bg=PANEL, fg=FG, selectcolor=FIELD,
                                       activebackground=PANEL, activeforeground=FG, font=(UI, 9), highlightthickness=0,
                                       bd=0, anchor="w")
        self.auto_box.pack(fill="x", pady=(4, 0))

        tk.Label(self.root, text="AI settings", bg=BG, fg=DIM, font=(UI, 9), anchor="w").pack(fill="x", padx=16)
        self.ai = AISettings(self.root, self.ask_key)
        self.ai.frame.pack(fill="x", padx=16, pady=(2, 10))

        # packed before the activity log: when the window is shorter than the content asks for, the log shrinks and
        # the buttons stay visible
        bottom = tk.Frame(self.root, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=16, pady=(0, 14))
        ttk.Button(bottom, text="Open data folder", command=lambda: open_path(config.data_dir())).pack(side="left")
        ttk.Button(bottom, text="Desktop shortcut", command=self._shortcut).pack(side="left", padx=8)
        ttk.Button(bottom, text="Quit", command=self.quit).pack(side="right")

        # the Activity list is always there; the files are written only when the player ticks the box
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=16)
        tk.Label(head, text="Activity", bg=BG, fg=DIM, font=(UI, 9), anchor="w").pack(side="left")
        ttk.Button(head, text="Clear logs", command=self._clear_logs).pack(side="right")
        self.save_logs = tk.BooleanVar(value=bool(config.SettingsStore().settings.save_logs))
        tk.Checkbutton(head, text="Save logs to files", variable=self.save_logs, command=self._toggle_logs, bg=BG,
                       fg=FG, selectcolor=FIELD, activebackground=BG, activeforeground=FG, font=(UI, 9),
                       highlightthickness=0, bd=0).pack(side="right", padx=10)
        box = tk.Frame(self.root, bg=PANEL)
        box.pack(fill="both", expand=True, padx=16, pady=(2, 8))
        self.log = tk.Text(box, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", font=(MONO, 9),
                           wrap="word", height=12, state="disabled")
        sb = ttk.Scrollbar(box, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        self.log.tag_configure("warn", foreground=WARN)
        self.log.tag_configure("time", foreground=DIM)
        self._key_dialog = None
        self._key_asked = False
        self._closed = False
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

    # ---------------------------------------------------------------- actions
    def _change_game(self) -> None:
        d = ask_game_dir(self.root)
        if not d:
            return
        config.SettingsStore().update(game_dir=d)
        messagebox.showinfo("ForeverAI", "Game folder saved. Restart ForeverAI to apply.", parent=self.root)
        self.quit()

    def _update_kb(self) -> None:
        if self.comp and not self.comp.syncing:
            self.comp.sync_now(True)

    def _toggle_logs(self) -> None:
        from . import logs
        on = bool(self.save_logs.get())
        if self.comp:  # through the running app's own settings, so that its next save keeps the choice
            self.comp.service.set_save_logs(on)
        else:
            config.SettingsStore().update(save_logs=on)
            logs.set_enabled(on)
        logging.getLogger("foreverai.activity").info("Log files: %s", "on" if on else "off")

    def _clear_logs(self) -> None:
        from . import logs
        n = logs.clear()
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        logging.getLogger("foreverai.activity").info(
            "Logs cleared (%d file%s removed)" % (n, "" if n == 1 else "s") if n else "Logs cleared (there were no files)")

    def _shortcut(self) -> None:
        from .setup_game import create_desktop_shortcut
        path = create_desktop_shortcut()
        if path:
            logging.getLogger("foreverai.activity").info("Desktop shortcut created")
        else:
            messagebox.showwarning("ForeverAI", "Could not create the desktop shortcut.", parent=self.root)

    def ask_key(self, provider: str | None = None) -> None:
        """Keys & sign-in; ``provider`` (openrouter / gemini) is preselected for its key."""
        if not self.comp:
            return
        if self._key_dialog and self._key_dialog.alive():
            if provider in KeyDialog.LINKS:
                self._key_dialog.provider.set(provider)
            self._key_dialog.top.lift()
            return
        self._key_dialog = KeyDialog(self.root, self.comp, provider)

    def _update_app(self) -> None:
        """The button of the Updates row: Check now, Install, Restart now, Try again or Download…"""
        if self.comp:
            self.comp.updater.press()
            self._show_update()

    def _toggle_auto(self) -> None:
        on = bool(self.auto_update.get())
        if self.comp:  # the running app's own settings, which it saves again later
            self.comp.store.update(auto_update=on)
            self.comp.updater.toggled()
        else:
            config.SettingsStore().update(auto_update=on)
        logging.getLogger("foreverai.activity").info("Automatic updates: %s", "on" if on else "off")

    def quit(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.comp:
                self.comp.stop()
        finally:
            self.root.destroy()

    # ---------------------------------------------------------------- refresh
    def attach(self, comp) -> None:
        self.comp = comp
        self.rows["game"].configure(text=str(comp.paths["game"]))
        self.ai.attach(comp)

    def set_addon_state(self, text: str) -> None:
        self.rows["addon"].configure(text=text)

    def _refresh(self) -> None:
        while True:
            try:
                created, level, text = self.q.get_nowait()
            except queue.Empty:
                break
            import time
            self.log.configure(state="normal")
            self.log.insert("end", time.strftime("%H:%M:%S ", time.localtime(created)), "time")
            self.log.insert("end", text + "\n", "warn" if level >= logging.WARNING else "")
            lines = int(self.log.index("end-1c").split(".")[0])
            if lines > 400:
                self.log.delete("1.0", f"{lines - 400}.0")
            self.log.see("end")
            self.log.configure(state="disabled")
        c = self.comp
        if c:
            replaced = c.files_replaced()
            self.state.configure(text="● Restart ForeverAI" if replaced else "● Running", fg=WARN if replaced else ACCENT)
            s = c.store.settings
            if c.needs_key and (config.read_key("openrouter") or config.read_key("gemini")):
                c.needs_key = False  # a key was entered in the game
            if c.needs_key and not self._key_asked:
                self._key_asked = True
                self.ask_key()
            if c.updater.exit_requested:  # the new version's installer runs and waits for this app to quit
                self.quit()
                return
            self._show_update()
            if not c.claude_checked:
                ai = "Checking Claude Code…"
            elif c.needs_key:
                ai = "No AI connected — click Keys & sign-in…"
            elif s.provider == "gemini":
                ai = f"Google Gemini · {s.gemini_model}"
            elif s.provider == "claude_code":
                info = claude_code.detect_cached() if claude_code._detect_cache else None
                if info and info.get("loggedIn"):
                    who = f"Claude Code {info.get('version') or ''} ({info.get('subscription') or 'signed in'})"
                elif info:
                    who = "Claude Code — not signed in (claude auth login)"
                else:
                    who = "Claude Code — checking" if claude_code._detect_cache is None else "Claude Code — not found"
                ai = f"{who} · {c.service.claude_model_name(s.claude_model)} · thinking {s.claude_effort}"
            else:
                bal = c.service._balance[0] if c.service._balance else None
                left = c.service.free_requests(cached=True) if is_free(s.model) else None
                ai = f"OpenRouter · {s.model}" + (f" · {left['left']} of {left['limit']} free requests left today"
                                                  if left else f" · balance ${bal:.2f}" if bal is not None else "")
            self.rows["ai"].configure(text=ai, fg=WARN if c.needs_key else FG)
            import time as _t
            if not getattr(self, "_kb_at", 0) or _t.time() - self._kb_at > 5 or c.syncing != getattr(self, "_kb_sync", None):
                try:
                    self._kb_text = f"Updated {c.kb.meta('kb_date') or 'never'} · {c.kb.count_pages()} pages"
                except Exception:
                    self._kb_text = "Unavailable"
                self._kb_at, self._kb_sync = _t.time(), c.syncing
            kb = self._kb_text
            if c.syncing:
                kb = "Updating…"
            self.rows["kb"].configure(text=kb)
            self.update_btn.state(["disabled"] if c.syncing else ["!disabled"])
            self.ai.sync()
        self.root.after(700, self._refresh)

    def _show_update(self) -> None:
        """The Updates row: the updater's state and the button that goes with it."""
        u = self.comp.updater
        self.rows["updates"].configure(text=u.text(), fg=WARN if u.state == "failed" else FG)
        button = u.button()
        if button is None:
            if self.app_btn.winfo_manager():
                self.app_btn.grid_remove()
        else:
            label, enabled = button
            self.app_btn.configure(text=label)
            self.app_btn.state(["!disabled"] if enabled else ["disabled"])
            if not self.app_btn.winfo_manager():
                self.app_btn.grid()
        if u.state in ("source", "off") and self.auto_box.winfo_manager():  # nothing installs by itself
            self.auto_box.pack_forget()

    def run(self) -> None:
        self.root.after(200, self._refresh)
        self.root.mainloop()


def _format_ctx(ctx: int | None) -> str:
    if not isinstance(ctx, (int, float)) or ctx <= 0:
        return "—"
    if ctx >= 1_000_000:
        return f"{ctx / 1_000_000:.1f}M".replace(".0M", "M")
    if ctx >= 1000:
        return f"{round(ctx / 1000)}k"
    return str(int(ctx))


def _format_caps(model: dict) -> str:
    parts = []
    if model.get("image"):
        parts.append("Img")
    if model.get("tools"):
        parts.append("Tools")
    return " · ".join(parts) if parts else "Text"


def _format_price_short(model: dict, provider: str) -> str:
    if provider == "gemini":
        return "API"
    if provider == "claude_code":
        return "Subscription"
    if model.get("free"):
        return "Free"
    pin, pout = model.get("in"), model.get("out")
    if pin is not None and pout is not None:
        return f"${pin:.2f} / ${pout:.2f}"
    if model.get("price") == "Dynamic pricing":
        return "Dynamic"
    return "—"


class AISettings:
    """Provider, model, thinking level (Claude Code) and web search. Changes apply at once; a provider without a key
    (or a Claude Code that is not signed in) opens Keys & sign-in. These settings used to be in the game, where each
    change went to the app as a screenshot and its reply used up an inbox."""

    PROVIDERS = (("claude_code", "Claude Code (subscription)"), ("openrouter", "OpenRouter"),
                 ("gemini", "Google Gemini"))
    SEARCH = (("auto", "Auto"), ("always", "Always"), ("never", "Off"))
    MESSAGE_S = 8  # a result stays this long before the Claude Code hint comes back
    SAME = "Same as questions"  # route updates are answered by the model of questions
    SAME_EFFORT = "Same thinking"  # ... and with their thinking level

    def __init__(self, parent: tk.Misc, ask_key):
        from .service import EFFORT_NAMES
        self.efforts = [(e, EFFORT_NAMES.get(e, e)) for e in claude_code.EFFORTS]
        self.ask_key = ask_key
        self.comp = None
        self.busy = False
        self._refreshing = False
        self._browser: ModelBrowserDialog | None = None
        self.results: queue.Queue = queue.Queue()
        self.choices: list[dict] = []
        self._choices_for = None  # (provider, has key) the model list was made for
        self._choices_rev = -1
        self._msg_until = 0.0
        f = self.frame = tk.Frame(parent, bg=PANEL)
        f.columnconfigure(2, weight=1)
        self.provider = ttk.Combobox(f, state="readonly", width=30, values=[n for _, n in self.PROVIDERS])
        self.model = ttk.Combobox(f, width=30)  # OpenRouter and Gemini: another model can be typed by its ID
        # the model that answers the add-on's own updates of a route (switched on in the game), of this provider
        self.route = ttk.Combobox(f, state="readonly", width=30, values=[self.SAME])
        self.effort = ttk.Combobox(f, state="readonly", width=14, values=[n for _, n in self.efforts])
        self.search = ttk.Combobox(f, state="readonly", width=14, values=[n for _, n in self.SEARCH])
        self.labels = {}
        rows = ((0, "Provider", self.provider), (1, "Model", self.model),
                (3, "Route updates", self.route), (4, "Thinking", self.effort), (5, "Web search", self.search))
        for r, text, box in rows:
            lbl = tk.Label(f, text=text, bg=PANEL, fg=DIM, font=(UI, 9), anchor="w")
            lbl.grid(row=r, column=0, sticky="w", padx=(10, 12), pady=4)
            box.grid(row=r, column=1, sticky="w", pady=4)
            self.labels[box] = lbl
        self.keys_btn = ttk.Button(f, text="Keys & sign-in…", command=lambda: self.ask_key())
        self.keys_btn.grid(row=0, column=2, sticky="w", padx=8)
        model_btns = tk.Frame(f, bg=PANEL)
        model_btns.grid(row=1, column=2, sticky="w", padx=8)
        self.browse_btn = ttk.Button(model_btns, text="Browse…", command=self._open_browser)
        self.browse_btn.pack(side="left")
        self.refresh_btn = ttk.Button(model_btns, text="Refresh", command=self._refresh_models)
        self.refresh_btn.pack(side="left", padx=(6, 0))
        self.note = tk.Label(f, text="", bg=PANEL, fg=DIM, font=(UI, 9), anchor="w", justify="left", wraplength=460)
        self.note.grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, 2))
        self.note.grid_remove()
        self.msg = tk.Label(f, text="", bg=PANEL, fg=DIM, font=(UI, 9), anchor="w", justify="left", wraplength=560)
        self.msg.grid(row=6, column=0, columnspan=3, sticky="we", padx=10, pady=(0, 6))
        # in the line of the model for route updates: their thinking level (Claude Code), then what the line is for
        beside = tk.Frame(f, bg=PANEL)
        beside.grid(row=3, column=2, sticky="w", padx=8)
        self.route_effort = ttk.Combobox(beside, state="readonly", width=14,
                                         values=[self.SAME_EFFORT] + [n for _, n in self.efforts])
        self.route_note = tk.Label(beside, text="the route's own updates in the game", bg=PANEL, fg=DIM, font=(UI, 9),
                                   anchor="w", justify="left", wraplength=230)
        self.route_note.pack(side="right")
        self.route.bind("<<ComboboxSelected>>", lambda _e: self._pick_route())
        self.route_effort.bind("<<ComboboxSelected>>", lambda _e: self._pick(
            "set_route_effort", dict((n, e) for e, n in self.efforts).get(self.route_effort.get(), "")))
        self.provider.bind("<<ComboboxSelected>>", lambda _e: self._pick_provider())
        self.model.bind("<<ComboboxSelected>>", lambda _e: self._pick_model())
        self.model.bind("<Return>", lambda _e: self._pick_model())
        self.model.bind("<FocusOut>", lambda _e: self._show_model())  # a typed ID that was not applied
        self.effort.bind("<<ComboboxSelected>>", lambda _e: self._pick(
            "set_effort", self.efforts[self.effort.current()][0]))
        self.search.bind("<<ComboboxSelected>>", lambda _e: self._pick(
            "set_search_mode", self.SEARCH[self.search.current()][0]))
        self._set_enabled(False)
        f.after(100, self._poll)

    # ---------------------------------------------------------------- state
    def attach(self, comp) -> None:
        self.comp = comp
        self._set_enabled(True)
        self.sync()

    def _settings(self):
        return self.comp.store.settings

    def _model_id(self) -> str:
        s = self._settings()
        return {"claude_code": s.claude_model, "gemini": s.gemini_model}.get(s.provider, s.model)

    def _set_enabled(self, on: bool) -> None:
        for box in (self.provider, self.route, self.route_effort, self.effort, self.search):
            box.configure(state="readonly" if on else "disabled")
        claude = bool(self.comp) and self._settings().provider == "claude_code"
        self.model.configure(state=("readonly" if claude else "normal") if on else "disabled")
        self.browse_btn.state(["!disabled"] if on else ["disabled"])
        self.refresh_btn.state(["!disabled"] if (on and not self._refreshing) else ["disabled"])

    def sync(self) -> None:
        """Show the saved settings (also after a change elsewhere, e.g. a key saved in Keys & sign-in)."""
        if not self.comp or self.busy:
            return
        s = self._settings()
        names = dict(self.PROVIDERS)
        if self.provider.get() != names.get(s.provider, s.provider):
            self.provider.set(names.get(s.provider, s.provider))
            self._set_enabled(True)
        # the key is looked up while there is none (it may be saved any moment), not every refresh
        rev = self.comp.service.models_revision(s.provider)
        need_key_check = (not self._choices_for or self._choices_for[0] != s.provider or not self._choices_for[1])
        has_key = (s.provider == "claude_code" or bool(config.read_key(s.provider))) if need_key_check else self._choices_for[1]
        if self._choices_for != (s.provider, has_key) or rev != self._choices_rev:
            self._choices_for = (s.provider, has_key)
            self._choices_rev = rev
            self._load_choices(s.provider)
        if not self._editing():
            self._show_model()
        self._show_route()
        for w in (self.effort, self.labels[self.effort]):  # only Claude Code has a thinking level
            w.grid() if s.provider == "claude_code" else w.grid_remove()
        self.effort.set(dict(self.efforts).get(s.claude_effort, s.claude_effort))
        if s.provider == "claude_code":
            self.route_effort.pack(side="left", padx=(0, 8))
        else:
            self.route_effort.pack_forget()
        self.route_effort.set(dict(self.efforts).get(s.route_effort, s.route_effort) or self.SAME_EFFORT)
        self.search.set(dict(self.SEARCH).get(s.search_mode, s.search_mode))
        if time.time() > self._msg_until:
            self.msg.configure(text=self._hint(), fg=DIM)

    def _editing(self) -> bool:
        """The player is typing a model ID or has a drop-down list open: the boxes are not overwritten."""
        try:
            return self.frame.focus_get() is self.model
        except (KeyError, tk.TclError):  # the focus is in a drop-down list (Tk cannot name its popdown)
            return True

    def _hint(self) -> str:
        """A free OpenRouter model with web search: the search is paid. Claude Code signed in but not used: say what
        it is good for (this was a card in the game before)."""
        from .service import FREE_SEARCH_MIN_BALANCE
        s = self._settings()
        if s.provider == "openrouter" and is_free(s.model) and s.search_mode != "never":
            return (f"Free models cost nothing, but web search is paid per search: with one it is used only while the "
                    f"OpenRouter balance is at least ${FREE_SEARCH_MIN_BALANCE:.2f}.")
        info = claude_code._detect_cache[0] if claude_code._detect_cache else None
        if info and info.get("loggedIn") and self._settings().provider != "claude_code":
            return ("Claude Code is signed in: choose it as the provider to use your Claude subscription "
                    "(no per-token cost).")
        return ""

    def _set_note(self, text: str) -> None:
        self.note.configure(text=text)
        if text:
            self.note.grid()
        else:
            self.note.grid_remove()

    def _show_model(self) -> None:
        mid = self._model_id()
        choice = next((c for c in self.choices if c["id"] == mid), None)
        self.model.set(choice["name"] if choice else mid)
        self._set_note((choice or {}).get("price") or "")

    def _show_route(self) -> None:
        s = self._settings()
        mid = (s.route_model or {}).get(s.provider) or ""
        choice = next((c for c in self.choices if c["id"] == mid), None)
        self.route.set(choice["name"] if choice else mid or self.SAME)

    def _pick_route(self) -> None:
        text = self.route.get().strip()
        by_name = {c["name"]: c["id"] for c in self.choices}
        self._pick("set_route_model", "" if text == self.SAME else by_name.get(text, text))

    def _load_choices(self, provider: str) -> None:
        comp = self.comp

        def run():
            try:
                choices = comp.service.model_choices(provider)
            except Exception as e:  # network: the list stays as it was
                log.warning("model list for %s: %s", provider, e)
                return
            self.results.put(("choices", provider, choices))
        threading.Thread(target=run, daemon=True).start()

    def _refresh_models(self) -> None:
        if not self.comp or self._refreshing:
            return
        provider = self._settings().provider
        self._refreshing = True
        self.refresh_btn.state(["disabled"])
        self.msg.configure(text="Refreshing models…", fg=DIM)
        self._msg_until = time.time() + self.MESSAGE_S
        service = self.comp.service

        def run():
            try:
                cat = service.refresh_models(provider)
                self.results.put(("refreshed", provider, (True, cat)))
            except Exception as e:
                log.warning("model refresh for %s failed: %s", provider, e)
                self.results.put(("refreshed", provider, (False, str(e)[:120])))
        threading.Thread(target=run, daemon=True).start()

    def _open_browser(self) -> None:
        if not self.comp:
            return
        provider = self._settings().provider
        if self._browser and self._browser.alive():
            if self._browser.provider == provider:
                self._browser.top.lift()
                self._browser.reload()
                return
            self._browser.close()
        self._browser = ModelBrowserDialog(self.frame.winfo_toplevel(), self.comp, provider,
                                           on_change=self._on_browser_change)

    def _on_browser_change(self) -> None:
        if not self.comp:
            return
        provider = self._settings().provider
        self._choices_rev = self.comp.service.models_revision(provider)
        self._load_choices(provider)
        self.sync()

    def _message(self, text: str, ok: bool) -> None:
        self.msg.configure(text=text, fg=ACCENT if ok else WARN)
        self._msg_until = time.time() + self.MESSAGE_S

    # ---------------------------------------------------------------- changes
    def _pick_provider(self) -> None:
        provider = self.PROVIDERS[self.provider.current()][0]
        if provider == self._settings().provider:
            return
        self._pick("set_provider", provider)

    def _pick_model(self) -> None:
        text = self.model.get().strip()
        by_name = {c["name"]: c["id"] for c in self.choices}
        model = by_name.get(text, text)
        if not model or model == self._model_id():
            self._show_model()
            return
        self._pick("set_model", model)

    def _pick(self, what: str, value: str) -> None:
        if not self.comp or self.busy:
            return
        self.busy = True
        self._set_enabled(False)
        self.msg.configure(text="Applying…", fg=DIM)
        service = self.comp.service

        def run():
            try:
                ok, text = getattr(service, what)(value)
            except Exception as e:
                log.exception("%s failed", what)
                ok, text = False, f"Could not change it: {str(e)[:120]}"
            self.results.put((what, value, (ok, text)))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                what, value, result = self.results.get_nowait()
                if what == "choices":
                    if self.comp and value == self._settings().provider:
                        self.choices = result
                        names = [c["name"] for c in result]
                        self.model.configure(values=names, height=min(15, max(1, len(names))))
                        self.route.configure(values=[self.SAME] + names, height=min(16, len(names) + 1))
                        self._show_route()
                        if not self._editing():
                            self._show_model()
                    continue
                if what == "refreshed":
                    self._refreshing = False
                    self.refresh_btn.state(["!disabled"] if not self.busy else ["disabled"])
                    ok, payload = result
                    if not ok:
                        self._message(f"Could not refresh models: {payload}", False)
                    else:
                        cat = payload
                        count = len(cat["models"])
                        new_ids = cat.get("newly_detected") or []
                        err = cat.get("error")
                        if err and not cat.get("live"):
                            self._message(f"Could not refresh models: {err}", False)
                        elif err:
                            self._message(f"Refresh failed, keeping cached list ({count} models): {err}", False)
                        elif new_ids:
                            by_id = {m["id"]: m["name"] for m in cat["models"]}
                            shown = ", ".join(by_id.get(i, i) for i in new_ids[:3])
                            more = f" and {len(new_ids) - 3} more" if len(new_ids) > 3 else ""
                            self._message(f"Models refreshed ({count} available · {len(new_ids)} new: {shown}{more})", True)
                        else:
                            self._message(f"Models up to date ({count} available)", True)
                        if self.comp and value == self._settings().provider:
                            self._choices_rev = self.comp.service.models_revision(value)
                            self._load_choices(value)
                        if self._browser and self._browser.alive() and self._browser.provider == value:
                            self._browser.apply_catalog(cat)
                    continue
                ok, text = result
                self.busy = False
                self._set_enabled(True)
                self._message(text, ok)
                if what == "set_provider" and not ok:
                    self.ask_key(value)  # no key yet / not signed in: where to fix it
                self.sync()
        except queue.Empty:
            pass
        try:
            self.frame.after(100, self._poll)
        except tk.TclError:  # the window is closed
            pass


class ModelBrowserDialog:
    """Searchable, filterable browser over the provider's full live model catalog with favorite toggling."""

    SORTS_OR = ("Recommended", "Newest", "Price (low–high)", "Context", "Name")
    SORTS_OTHER = ("Recommended", "Newest", "Context", "Name")

    def __init__(self, root: tk.Misc, comp, provider: str, on_change=None):
        from .service import PROVIDER_NAMES
        self.comp = comp
        self.provider = provider
        self.on_change = on_change or (lambda: None)
        self.results: queue.Queue = queue.Queue()
        self.models: list[dict] = []
        self._by_id: dict[str, dict] = {}
        self._order_idx: dict[str, int] = {}
        self._refreshing = False
        self._applying = False
        self._catalog_meta: dict = {"updated_at": None, "live": False, "error": None}

        style = ttk.Style(root)
        style.configure("Models.Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                        borderwidth=0, lightcolor=PANEL, darkcolor=PANEL, bordercolor=PANEL,
                        rowheight=24, font=(UI, 9))
        style.map("Models.Treeview", background=[("selected", HOVER)], foreground=[("selected", FG)])
        style.configure("Models.Treeview.Heading", background=FIELD, foreground=DIM, relief="flat",
                        bordercolor=FIELD, lightcolor=FIELD, darkcolor=FIELD, font=(UI, 9), padding=(6, 4))
        style.map("Models.Treeview.Heading", background=[("active", HOVER)])

        top = self.top = tk.Toplevel(root, bg=BG)
        label = PROVIDER_NAMES.get(provider, provider)
        top.title(f"ForeverAI — {label} models")
        top.transient(root)
        top.geometry("860x560")
        top.minsize(720, 440)

        hdr = tk.Frame(top, bg=BG)
        hdr.pack(fill="x", padx=14, pady=(12, 6))
        title_box = tk.Frame(hdr, bg=BG)
        title_box.pack(side="left", fill="x", expand=True)
        tk.Label(title_box, text=f"{label} models", bg=BG, fg=ACCENT, font=(UI, 12, "bold"), anchor="w").pack(fill="x")
        self.status_lbl = tk.Label(title_box, text="Loading models…", bg=BG, fg=DIM, font=(UI, 9), anchor="w")
        self.status_lbl.pack(fill="x")
        self.refresh_btn = ttk.Button(hdr, text="Refresh", command=self.refresh)
        self.refresh_btn.pack(side="right", anchor="n")

        filt = tk.Frame(top, bg=BG)
        filt.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(filt, text="Search", bg=BG, fg=DIM, font=(UI, 9)).pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._render())
        self.search_entry = tk.Entry(filt, textvariable=self.search_var, bg=FIELD, fg=FG, insertbackground=FG,
                                     relief="flat", font=(UI, 9), width=20)
        self.search_entry.pack(side="left", padx=(6, 10), ipady=3)

        self.only_fav = tk.BooleanVar(value=False)
        self.only_free = tk.BooleanVar(value=False)
        self.only_image = tk.BooleanVar(value=False)
        self.only_tools = tk.BooleanVar(value=False)
        self.only_new = tk.BooleanVar(value=False)
        cb_opts = {"bg": BG, "fg": FG, "selectcolor": FIELD, "activebackground": BG, "activeforeground": FG,
                   "font": (UI, 9), "highlightthickness": 0, "bd": 0}
        for var, text, show in (
            (self.only_fav, "Favorites", True),
            (self.only_free, "Free", provider == "openrouter"),
            (self.only_image, "Vision", True),
            (self.only_tools, "Tools", True),
            (self.only_new, "New", True),
        ):
            if show:
                tk.Checkbutton(filt, text=text, variable=var, command=self._render, **cb_opts).pack(side="left", padx=(0, 6))

        sorts = self.SORTS_OR if provider == "openrouter" else self.SORTS_OTHER
        self.sort_var = tk.StringVar(value=sorts[0])
        self.sort_combo = ttk.Combobox(filt, state="readonly", width=15, values=list(sorts), textvariable=self.sort_var)
        self.sort_combo.pack(side="right")
        self.sort_combo.bind("<<ComboboxSelected>>", lambda _e: self._render())
        tk.Label(filt, text="Sort", bg=BG, fg=DIM, font=(UI, 9)).pack(side="right", padx=(6, 4))

        body = tk.Frame(top, bg=PANEL)
        body.pack(fill="both", expand=True, padx=14)
        cols = ("fav", "name", "id", "ctx", "caps", "price")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", selectmode="browse", style="Models.Treeview")
        for col, heading, width, stretch, anchor in (
            ("fav", "★", 34, False, "center"),
            ("name", "Model", 200, True, "w"),
            ("id", "ID", 230, True, "w"),
            ("ctx", "Context", 72, False, "center"),
            ("caps", "Capabilities", 96, False, "w"),
            ("price", "Price", 120, False, "center"),
        ):
            self.tree.heading(col, text=heading, anchor=anchor)
            self.tree.column(col, width=width, minwidth=min(width, 34), stretch=stretch, anchor=anchor)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("new", foreground=ACCENT)
        self.tree.tag_configure("current", background="#243038")
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_details())
        self.tree.bind("<Return>", lambda _e: self._use_model("question"))

        details = tk.Frame(top, bg=PANEL)
        details.pack(fill="x", padx=14, pady=(8, 0))
        self.details_title = tk.Label(details, text="Select a model to inspect details.", bg=PANEL, fg=FG,
                                      font=(UI, 9, "bold"), anchor="w", justify="left")
        self.details_title.pack(fill="x", padx=10, pady=(6, 0))
        self.details_meta = tk.Label(details, text="", bg=PANEL, fg=DIM, font=(UI, 9), anchor="w", justify="left")
        self.details_meta.pack(fill="x", padx=10, pady=(2, 0))
        self.details_desc = tk.Label(details, text="", bg=PANEL, fg=DIM, font=(UI, 9), anchor="w",
                                     justify="left", wraplength=730)
        self.details_desc.pack(fill="x", padx=10, pady=(2, 6))

        actions = tk.Frame(top, bg=BG)
        actions.pack(fill="x", padx=14, pady=(10, 12))
        self.fav_btn = ttk.Button(actions, text="★ Favorite", command=self._toggle_selected_favorite)
        self.fav_btn.pack(side="left")
        self.msg = tk.Label(actions, text="", bg=BG, fg=DIM, font=(UI, 9), anchor="w")
        self.msg.pack(side="left", padx=10, fill="x", expand=True)
        self.close_btn = ttk.Button(actions, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.use_btn = ttk.Button(actions, text="Use for questions", command=lambda: self._use_model("question"))
        self.use_btn.pack(side="right", padx=(0, 8))
        self.route_btn = ttk.Button(actions, text="Use for route updates", command=lambda: self._use_model("route"))
        self.route_btn.pack(side="right", padx=(0, 8))
        self._set_action_buttons(False)

        top.bind("<Escape>", lambda _e: self.close())
        top.protocol("WM_DELETE_WINDOW", self.close)
        self.search_entry.focus_set()
        top.after(100, self._poll)
        self.reload()

    def alive(self) -> bool:
        try:
            return bool(self.top.winfo_exists())
        except tk.TclError:
            return False

    def close(self) -> None:
        if self.alive():
            self.top.destroy()

    def _current_model_id(self) -> str:
        s = self.comp.store.settings
        return {"claude_code": s.claude_model, "gemini": s.gemini_model}.get(self.provider, s.model)

    def _set_msg(self, text: str, ok: bool = True) -> None:
        if self.alive():
            self.msg.configure(text=text, fg=ACCENT if ok else WARN)

    def _set_action_buttons(self, enabled: bool) -> None:
        state = ["!disabled"] if (enabled and not self._applying) else ["disabled"]
        for b in (self.fav_btn, self.use_btn, self.route_btn):
            b.state(state)

    def reload(self) -> None:
        service = self.comp.service
        provider = self.provider

        def run():
            try:
                cat = service.model_catalog(provider, fresh=False)
                self.results.put(("catalog", True, cat))
            except Exception as e:
                self.results.put(("catalog", False, str(e)[:160]))
        threading.Thread(target=run, daemon=True).start()

    def refresh(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        self.refresh_btn.state(["disabled"])
        self.status_lbl.configure(text="Refreshing models…", fg=DIM)
        service = self.comp.service
        provider = self.provider

        def run():
            try:
                cat = service.refresh_models(provider)
                self.results.put(("refreshed", True, cat))
            except Exception as e:
                self.results.put(("refreshed", False, str(e)[:160]))
        threading.Thread(target=run, daemon=True).start()

    def apply_catalog(self, cat: dict) -> None:
        if not self.alive():
            return
        self.models = list(cat.get("models") or [])
        self._by_id = {m["id"]: m for m in self.models}
        self._order_idx = {m["id"]: i for i, m in enumerate(self.models)}
        self._catalog_meta = {
            "updated_at": cat.get("updated_at"),
            "live": bool(cat.get("live")),
            "error": cat.get("error"),
        }
        self._update_status_line()
        self._render()

    def _update_status_line(self) -> None:
        total = len(self.models)
        new_count = sum(1 for m in self.models if m.get("new"))
        parts = [f"{total} model{'s' if total != 1 else ''}"]
        if new_count:
            parts.append(f"{new_count} new")
        ts = self._catalog_meta.get("updated_at")
        if self._catalog_meta.get("live") and ts:
            parts.append("updated " + time.strftime("%H:%M", time.localtime(ts)))
        elif not self._catalog_meta.get("live"):
            parts.append("Offline fallback")
        err = self._catalog_meta.get("error")
        fg = WARN if (err and not self._catalog_meta.get("live")) else DIM
        text = " · ".join(parts)
        if err:
            text += f" · {err[:80]}"
        self.status_lbl.configure(text=text, fg=fg)

    def _filtered_models(self) -> list[dict]:
        terms = self.search_var.get().lower().split()
        only_fav = self.only_fav.get()
        only_free = self.provider == "openrouter" and self.only_free.get()
        only_image = self.only_image.get()
        only_tools = self.only_tools.get()
        only_new = self.only_new.get()
        out = []
        for m in self.models:
            if only_fav and not m.get("favorite"):
                continue
            if only_free and not m.get("free"):
                continue
            if only_image and not m.get("image"):
                continue
            if only_tools and not m.get("tools"):
                continue
            if only_new and not m.get("new"):
                continue
            if terms:
                hay = f"{m.get('name', '')} {m.get('id', '')} {m.get('description', '')}".lower()
                if not all(t in hay for t in terms):
                    continue
            out.append(m)
        mode = self.sort_var.get()
        if mode == "Newest":
            out.sort(key=lambda m: (-(m.get("created") or 0), self._order_idx.get(m["id"], 0)))
        elif mode == "Price (low–high)":
            def price_key(m: dict) -> tuple:
                if m.get("free"):
                    return (0, 0.0, 0.0, m["name"].lower())
                if m.get("in") is not None:
                    return (1, float(m["in"]), float(m.get("out") or 0), m["name"].lower())
                return (2, 0.0, 0.0, m["name"].lower())
            out.sort(key=price_key)
        elif mode == "Context":
            out.sort(key=lambda m: (-(m.get("ctx") or -1), m["name"].lower()))
        elif mode == "Name":
            out.sort(key=lambda m: (m["name"].lower(), m["id"].lower()))
        else:  # Recommended
            out.sort(key=lambda m: (0 if m.get("favorite") else 1, 0 if m.get("new") else 1,
                                    self._order_idx.get(m["id"], 0)))
        return out

    def _render(self) -> None:
        if not self.alive():
            return
        prev = self.tree.selection()
        prev_id = prev[0] if prev else None
        for item in self.tree.get_children():
            self.tree.delete(item)
        cur_id = self._current_model_id()
        rows = self._filtered_models()
        for m in rows:
            mid = m["id"]
            tags = []
            if m.get("new"):
                tags.append("new")
            if mid == cur_id:
                tags.append("current")
            star = "★" if m.get("favorite") else "☆"
            display = f"{m['name']} · NEW" if m.get("new") else m["name"]
            self.tree.insert("", "end", iid=mid, values=(
                star,
                display,
                mid,
                _format_ctx(m.get("ctx")),
                _format_caps(m),
                _format_price_short(m, self.provider),
            ), tags=tuple(tags))
        if prev_id and self.tree.exists(prev_id):
            self.tree.selection_set(prev_id)
        elif rows:
            self.tree.selection_set(rows[0]["id"])
        self._update_details()

    def _selected_id(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _update_details(self) -> None:
        if not self.alive():
            return
        mid = self._selected_id()
        m = self._by_id.get(mid) if mid else None
        if not m:
            self.details_title.configure(text="No matching models.")
            self.details_meta.configure(text="")
            self.details_desc.configure(text="")
            self.fav_btn.configure(text="★ Favorite")
            self._set_action_buttons(False)
            return
        cur_id = self._current_model_id()
        self.details_title.configure(text=f"{m['name']}  ({m['id']})")
        badges = []
        if m["id"] == cur_id:
            badges.append("Current")
        if m.get("new"):
            badges.append("New")
        if m.get("favorite"):
            badges.append("Favorite")
        badges.append(f"Context {_format_ctx(m.get('ctx'))}")
        badges.append(_format_caps(m))
        badges.append(m.get("price") or _format_price_short(m, self.provider))
        self.details_meta.configure(text=" · ".join(badges))
        desc = " ".join(str(m.get("description") or "").split())
        if len(desc) > 240:
            desc = desc[:237].rstrip() + "…"
        self.details_desc.configure(text=desc)
        self.fav_btn.configure(text="☆ Unfavorite" if m.get("favorite") else "★ Favorite")
        self._set_action_buttons(True)

    def _on_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        row = self.tree.identify_row(event.y)
        if region == "cell" and col == "#1" and row:
            self._toggle_favorite(row)
            return "break"
        return None

    def _on_double_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        row = self.tree.identify_row(event.y)
        if region == "cell" and col != "#1" and row:
            self.tree.selection_set(row)
            self._use_model("question")
            return "break"
        return None

    def _toggle_selected_favorite(self) -> None:
        mid = self._selected_id()
        if mid:
            self._toggle_favorite(mid)

    def _toggle_favorite(self, mid: str) -> None:
        m = self._by_id.get(mid)
        if not m:
            return
        new_val = not bool(m.get("favorite"))
        service = self.comp.service
        provider = self.provider

        def run():
            try:
                ok, text = service.set_favorite(provider, mid, new_val)
            except Exception as e:
                ok, text = False, str(e)[:120]
            self.results.put(("favorite", (mid, new_val), (ok, text)))
        threading.Thread(target=run, daemon=True).start()

    def _use_model(self, target: str) -> None:
        mid = self._selected_id()
        if not mid or self._applying:
            return
        if self.provider != self.comp.store.settings.provider:
            self._set_msg("Switch provider first in AI settings.", False)
            return
        self._applying = True
        self._set_action_buttons(False)
        self._set_msg("Applying…", True)
        service = self.comp.service
        method = "set_model" if target == "question" else "set_route_model"

        def run():
            try:
                ok, text = getattr(service, method)(mid)
            except Exception as e:
                ok, text = False, str(e)[:120]
            self.results.put((target, mid, (ok, text)))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        if not self.alive():
            return
        try:
            while True:
                what, *rest = self.results.get_nowait()
                if what == "catalog":
                    ok, payload = rest
                    if ok:
                        self.apply_catalog(payload)
                    else:
                        self.status_lbl.configure(text=f"Could not load models: {payload}", fg=WARN)
                elif what == "refreshed":
                    ok, payload = rest
                    self._refreshing = False
                    self.refresh_btn.state(["!disabled"])
                    if ok:
                        self.apply_catalog(payload)
                        new_ids = payload.get("newly_detected") or []
                        if new_ids:
                            self._set_msg(f"Found {len(new_ids)} new model{'s' if len(new_ids) != 1 else ''}.", True)
                        elif payload.get("error"):
                            self._set_msg(payload["error"], False)
                        else:
                            self._set_msg("Models are up to date.", True)
                        self.on_change()
                    else:
                        self._update_status_line()
                        self._set_msg(f"Refresh failed: {payload}", False)
                elif what == "favorite":
                    (mid, new_val), (ok, text) = rest
                    if ok and mid in self._by_id:
                        self._by_id[mid]["favorite"] = new_val
                        self._render()
                        self.on_change()
                    self._set_msg(text, ok)
                elif what in ("question", "route"):
                    _mid, (ok, text) = rest
                    self._applying = False
                    self._set_msg(text, ok)
                    if ok:
                        self.on_change()
                        if what == "question":
                            self.close()
                            return
                    self._update_details()
        except queue.Empty:
            pass
        if self.alive():
            self.top.after(100, self._poll)


class KeyDialog:
    """Connect an AI: Claude Code is checked first; without it the player enters an OpenRouter or a Google Gemini
    key, which is checked with the provider before it is saved. A signed-in Claude Code that is not in use can be
    switched back to."""

    LINKS = {"openrouter": "https://openrouter.ai/keys", "gemini": "https://aistudio.google.com/apikey"}

    def __init__(self, root: tk.Tk, comp, provider: str | None = None):
        from .gemini import KEY_URL
        self.LINKS = dict(self.LINKS, gemini=KEY_URL)
        self.comp = comp
        self.results: queue.Queue = queue.Queue()
        top = self.top = tk.Toplevel(root, bg=BG)
        top.title("ForeverAI — connect an AI")
        top.transient(root)
        top.resizable(False, False)
        pad = {"padx": 18}
        tk.Label(top, text="Connect an AI", bg=BG, fg=ACCENT, font=(UI, 13, "bold"), anchor="w").pack(
            fill="x", pady=(14, 4), **pad)
        self.claude_line = tk.Label(top, text=self._claude_text(), bg=BG, fg=DIM, font=(UI, 9), anchor="w",
                                    justify="left", wraplength=420)
        self.claude_line.pack(fill="x", **pad)
        self.claude_row = tk.Frame(top, bg=BG)
        self.claude_row.pack(fill="x", **pad)
        self.sign_in_btn = ttk.Button(self.claude_row, text="Sign in to Claude Code", command=self._sign_in)
        self.use_claude_btn = ttk.Button(self.claude_row, text="Use Claude Code", command=self._retry_claude)
        self._show_claude_button()
        tk.Label(top, text="Use an API key instead:", bg=BG, fg=FG, font=(UI, 10), anchor="w").pack(
            fill="x", pady=(12, 4), **pad)
        if provider not in self.LINKS:
            provider = "gemini" if comp.store.settings.provider == "gemini" else "openrouter"
        self.provider = tk.StringVar(value=provider)
        for value, text in (("openrouter", "OpenRouter — many models, pay per use or free"),
                            ("gemini", "Google Gemini — key from Google AI Studio")):
            row = tk.Frame(top, bg=BG)
            row.pack(fill="x", **pad)
            tk.Radiobutton(row, text=text, value=value, variable=self.provider, bg=BG, fg=FG, selectcolor=PANEL,
                           activebackground=BG, activeforeground=FG, font=(UI, 9), anchor="w",
                           highlightthickness=0).pack(side="left")
            link = tk.Label(row, text="Get a key ↗", bg=BG, fg=ACCENT, font=(UI, 9, "underline"), cursor="hand2")
            link.pack(side="right")
            link.bind("<Button-1>", lambda _e, v=value: open_path(self.LINKS[v]))
        # "*" and not "•": a Tk without fontconfig (core X fonts) draws "•" zero wide, so a pasted key looked empty
        self.entry = tk.Entry(top, show="*", width=52, bg=PANEL, fg=FG, insertbackground=FG, relief="flat",
                              font=(MONO, 10))
        self.entry.pack(fill="x", pady=(8, 2), ipady=4, **pad)
        self.entry.bind("<Return>", lambda _e: self._save())
        menu = tk.Menu(top, tearoff=False)
        menu.add_command(label="Paste", command=lambda: self.entry.event_generate("<<Paste>>"))
        menu.add_command(label="Clear", command=lambda: self.entry.delete(0, "end"))
        self.entry.bind("<Button-3>", lambda e: (self.entry.focus_set(), menu.tk_popup(e.x_root, e.y_root)))
        self.msg = tk.Label(top, text="", bg=BG, fg=DIM, font=(UI, 9), anchor="w", justify="left", wraplength=420)
        self.msg.pack(fill="x", pady=(4, 0), **pad)
        buttons = tk.Frame(top, bg=BG)
        buttons.pack(fill="x", pady=(10, 16), **pad)
        self.save_btn = ttk.Button(buttons, text="Save key", command=self._save)
        self.save_btn.pack(side="left")
        self.retry_btn = ttk.Button(buttons, text="Check Claude Code again", command=self._retry_claude)
        self.retry_btn.pack(side="left", padx=8)
        ttk.Button(buttons, text="Later", command=self.close).pack(side="right")
        top.protocol("WM_DELETE_WINDOW", self.close)
        self.entry.focus_set()
        top.after(100, self._poll)

    def alive(self) -> bool:
        try:
            return bool(self.top.winfo_exists())
        except tk.TclError:
            return False

    def close(self) -> None:
        if self.alive():
            self.top.destroy()

    @staticmethod
    def _claude_info() -> dict | None:
        return claude_code._detect_cache[0] if claude_code._detect_cache else None

    def _claude_text(self) -> str:
        info = self._claude_info()
        if info and info.get("loggedIn"):
            provider = self.comp.store.settings.provider
            if provider == "claude_code":
                return f"Claude Code {info.get('version') or ''} is signed in and in use — no key is needed."
            from .service import PROVIDER_NAMES
            return (f"Claude Code {info.get('version') or ''} is signed in, but ForeverAI uses "
                    f"{PROVIDER_NAMES.get(provider, provider)} now. Click \"Use Claude Code\" to switch back (no key "
                    "is needed).")
        if info:
            # the Claude desktop app signs in its own sessions only; the claude command keeps its own sign-in
            return ("Claude Code is installed but not signed in (signing in to the Claude desktop app does not sign "
                    "in Claude Code). Click \"Sign in to Claude Code\", finish in the browser, then click \"Check "
                    "Claude Code again\".")
        return "Claude Code was not found. With a Claude subscription, install Claude Code and sign in to use it."

    def _show_claude_button(self) -> None:
        """Installed but not signed in: "Sign in to Claude Code"; signed in but another provider in use: "Use Claude
        Code"."""
        info = self._claude_info()
        if info and not info.get("loggedIn"):
            self.sign_in_btn.pack(side="left", pady=(6, 0))
        else:
            self.sign_in_btn.pack_forget()
        if info and info.get("loggedIn") and self.comp.store.settings.provider != "claude_code":
            self.use_claude_btn.pack(side="left", pady=(6, 0))
        else:
            self.use_claude_btn.pack_forget()

    def _sign_in(self) -> None:
        info = self._claude_info()
        if info and open_terminal([info["path"], "auth", "login"]):
            self.msg.configure(text="Sign in in the terminal window and the browser, then click \"Check Claude Code "
                                    "again\".", fg=DIM)
        else:
            self.msg.configure(text="No terminal was found. Open one and run: claude auth login", fg=WARN)

    def _busy(self, text: str) -> None:
        self.msg.configure(text=text, fg=DIM)
        for b in (self.save_btn, self.retry_btn, self.use_claude_btn):
            b.state(["disabled"])

    def _save(self) -> None:
        key, provider = self.entry.get().strip(), self.provider.get()
        if not key:
            self.msg.configure(text="Paste the key first.", fg=WARN)
            return
        self._busy("Checking the key…")

        def run():
            ok, text = self.comp.service.save_key(provider, key, use=True)
            self.results.put(("key", ok, text))
        threading.Thread(target=run, daemon=True).start()

    def _retry_claude(self) -> None:
        self._busy("Checking Claude Code…")

        def run():  # the player asked for Claude Code: a signed-in one is used even when a key works too
            provider = self.comp.check_providers(prefer_claude=True)
            self.results.put(("claude", provider == "claude_code", provider))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        if not self.alive():
            return
        try:
            kind, ok, value = self.results.get_nowait()
        except queue.Empty:
            self.top.after(100, self._poll)
            return
        for b in (self.save_btn, self.retry_btn, self.use_claude_btn):
            b.state(["!disabled"])
        self.claude_line.configure(text=self._claude_text())
        self._show_claude_button()
        if kind == "key":
            self.msg.configure(text=value, fg=ACCENT if ok else WARN)
            if ok:
                self.comp.needs_key = False
                self.entry.delete(0, "end")
                self.top.after(1200, self.close)
        elif ok:
            self.msg.configure(text="Using Claude Code.", fg=ACCENT)
            self.top.after(1200, self.close)
        elif value:
            from .service import PROVIDER_NAMES
            self.msg.configure(text=f"Claude Code is still not available. Using {PROVIDER_NAMES.get(value, value)}.",
                               fg=WARN)
        else:
            self.msg.configure(text="Claude Code is still not available. Enter a key instead.", fg=WARN)
        self.top.after(100, self._poll)
