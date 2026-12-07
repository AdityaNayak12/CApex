"""Tkinter window for the connector. All logic lives in viewmodel.ConnectorVM."""

from __future__ import annotations

import logging
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any, Callable, List, Optional

from . import __version__, logfile
from .auth import get_store, redact
from .config import ConfigError, load_config
from .viewmodel import CUSTOM, ConnectorVM

POLL_MS = 100
REPAIR_TEXT = ("The server no longer accepts this connector token (it may have been revoked).\n\n"
               "Generate a new connector token in the web app, paste it here and press Pair.")


class ConnectorApp:
    def __init__(self, root: tk.Misc, vm: ConnectorVM, warn: Optional[Callable[..., Any]] = None):
        self.root = root
        self.vm = vm
        self._warn = warn or messagebox.showwarning
        self._pair_requested = False
        self._repair_prompted = False
        self._cache: dict = {}
        if hasattr(root, "title"):
            root.title("Tally Connector {}".format(__version__))
        self._build()
        self.root.after(POLL_MS, self._poll)

    # --- layout -------------------------------------------------------------------

    def _build(self) -> None:
        frame = ttk.Frame(self.root, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        vm = self.vm

        self.url_var = tk.StringVar(value=vm.cfg.ingest_base_url)
        self.token_var = tk.StringVar()
        ttk.Label(frame, text="Server URL").grid(row=0, column=0, sticky="w")
        self.url_entry = ttk.Entry(frame, textvariable=self.url_var)
        self.url_entry.grid(row=0, column=1, columnspan=3, sticky="ew", pady=2)

        ttk.Label(frame, text="Connector token").grid(row=1, column=0, sticky="w")
        self.token_entry = ttk.Entry(frame, textvariable=self.token_var, show="*")
        self.token_entry.grid(row=1, column=1, sticky="ew", pady=2)
        self.pair_button = ttk.Button(frame, text="Pair", command=self._on_pair)
        self.pair_button.grid(row=1, column=2, padx=(6, 0))
        self.clear_button = ttk.Button(frame, text="Clear", command=self._on_clear)
        self.clear_button.grid(row=1, column=3, padx=(6, 0))
        self.status_label = ttk.Label(frame, text="")
        self.status_label.grid(row=2, column=1, columnspan=3, sticky="w")

        ttk.Label(frame, text="Tally company").grid(row=3, column=0, sticky="w")
        self.company_combo = ttk.Combobox(frame, state="readonly", width=48)
        self.company_combo.grid(row=3, column=1, columnspan=2, sticky="ew", pady=2)
        self.company_combo.bind("<<ComboboxSelected>>", self._on_company)
        self.refresh_button = ttk.Button(frame, text="Refresh", command=self._on_refresh)
        self.refresh_button.grid(row=3, column=3, padx=(6, 0))

        ttk.Label(frame, text="Entity").grid(row=4, column=0, sticky="w")
        self.entity_combo = ttk.Combobox(frame, state="readonly", width=48)
        self.entity_combo.grid(row=4, column=1, columnspan=2, sticky="ew", pady=2)
        self.entity_combo.bind("<<ComboboxSelected>>", self._on_entity)
        self.entity_note = ttk.Label(frame, text="")
        self.entity_note.grid(row=4, column=3, sticky="w", padx=(6, 0))

        ttk.Label(frame, text="Period").grid(row=5, column=0, sticky="w")
        self.fy_combo = ttk.Combobox(frame, state="readonly", values=vm.fy_choices, width=16)
        self.fy_combo.set(vm.period_label)
        self.fy_combo.grid(row=5, column=1, sticky="w", pady=2)
        self.fy_combo.bind("<<ComboboxSelected>>", self._on_period)
        dates = ttk.Frame(frame)
        dates.grid(row=6, column=1, columnspan=3, sticky="w")
        self.from_var, self.to_var = tk.StringVar(), tk.StringVar()
        ttk.Label(dates, text="From").pack(side="left")
        self.from_entry = ttk.Entry(dates, textvariable=self.from_var, width=12)
        self.from_entry.pack(side="left", padx=(4, 12))
        ttk.Label(dates, text="To").pack(side="left")
        self.to_entry = ttk.Entry(dates, textvariable=self.to_var, width=12)
        self.to_entry.pack(side="left", padx=4)
        ttk.Label(dates, text="(YYYY-MM-DD, used with Custom)").pack(side="left", padx=8)
        self.from_var.trace_add("write", self._on_period)
        self.to_var.trace_add("write", self._on_period)

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=4, sticky="w", pady=(8, 2))
        self.check_button = ttk.Button(buttons, text="Check", command=self._on_check)
        self.check_button.pack(side="left")
        self.sync_button = ttk.Button(buttons, text="Sync", command=self._on_sync)
        self.sync_button.pack(side="left", padx=6)
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.vm.cancel)
        self.cancel_button.pack(side="left")
        self.hint_label = ttk.Label(frame, text="", foreground="#8a4b00")
        self.hint_label.grid(row=8, column=0, columnspan=4, sticky="w")

        self.log_text = ScrolledText(frame, height=14, width=90, state="disabled", wrap="word")
        self.log_text.grid(row=9, column=0, columnspan=4, sticky="nsew", pady=(6, 0))
        frame.rowconfigure(9, weight=1)

    # --- handlers -----------------------------------------------------------------

    def _on_pair(self) -> None:
        token, url = self.token_var.get().strip(), self.url_var.get().strip()
        self._pair_requested = self.vm.background(lambda: self.vm.pair(token, url or None))

    def _on_clear(self) -> None:
        self.token_var.set("")
        self.vm.clear_token()

    def _on_refresh(self) -> None:
        def work() -> None:
            self.vm.refresh_companies()
            self.vm.refresh_entities()
        self.vm.background(work)

    def _on_company(self, _event: Any = None) -> None:
        index = self.company_combo.current()
        if 0 <= index < len(self.vm.companies):
            self.vm.select_company(self.vm.companies[index].guid)

    def _on_entity(self, _event: Any = None) -> None:
        index = self.entity_combo.current()
        if 0 <= index < len(self.vm.entities):
            self.vm.select_entity(self.vm.entities[index].get("id"))

    def _on_period(self, *_args: Any) -> None:
        self.vm.set_period(self.fy_combo.get(), self.from_var.get(), self.to_var.get())

    def _on_check(self) -> None:
        self.vm.background(self.vm.check)

    def _on_sync(self) -> None:
        self.vm.start_sync()

    # --- polling / rendering ------------------------------------------------------

    def _poll(self) -> None:
        try:
            self._tick()
        finally:
            try:
                self.root.after(POLL_MS, self._poll)
            except tk.TclError:  # window destroyed
                pass

    def _tick(self) -> None:
        self._append_log(self.vm.drain_log())
        self._render()
        self._finish_pairing()
        if self.vm.needs_repair and not self._repair_prompted:
            self._repair_prompted = True
            self._warn("Pair the connector again", REPAIR_TEXT)
        elif not self.vm.needs_repair:
            self._repair_prompted = False

    def _finish_pairing(self) -> None:
        """The token never stays in the Entry once pairing has finished."""
        if self._pair_requested and not self.vm.busy:
            self._pair_requested = False
            if self.vm.token_present or self.vm.needs_repair:
                self.token_var.set("")

    def _append_log(self, lines: List[str]) -> None:
        if not lines:
            return
        self.log_text.configure(state="normal")
        self.log_text.insert("end", "\n".join(lines) + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _apply(self, key: str, value: Any, apply: Callable[[Any], None]) -> None:
        """Touch a widget only when its desired value changed (avoids flicker and lost focus)."""
        if self._cache.get(key) != value:
            self._cache[key] = value
            apply(value)

    def _render(self) -> None:
        vm = self.vm
        busy = vm.busy
        can_sync, reason = vm.can_sync()

        self._apply("status", vm.status_text(), lambda v: self.status_label.configure(text=v))
        self._apply("hint", "" if can_sync or busy else reason, lambda v: self.hint_label.configure(text=v))

        labels = ["{}  [{}]".format(c.name, c.guid or "no GUID") for c in vm.companies]
        index = next((i for i, c in enumerate(vm.companies) if c.guid == vm.selected_company), -1)

        def set_companies(_value: Any) -> None:
            self.company_combo.configure(values=labels)
            self.company_combo.current(index) if index >= 0 else self.company_combo.set("")

        self._apply("company", (tuple(labels), index), set_companies)

        entity_labels = ["{}: {}".format(e.get("id"), e.get("name")) +
                         (" (bound to {})".format(e.get("tally_company_name")) if e.get("tally_company_guid") else "")
                         for e in vm.entities]
        eindex = next((i for i, e in enumerate(vm.entities) if e.get("id") == vm.selected_entity), -1)

        def set_entities(_value: Any) -> None:
            self.entity_combo.configure(values=entity_labels)
            self.entity_combo.current(eindex) if eindex >= 0 else self.entity_combo.set("")

        self._apply("entity", (tuple(entity_labels), eindex), set_entities)
        self._apply("entity_state", vm.entity_locked,
                    lambda v: self.entity_combo.configure(state="disabled" if v else "readonly"))
        self._apply("entity_note", "bound - locked" if vm.entity_locked else "",
                    lambda v: self.entity_note.configure(text=v))

        custom = vm.period_label == CUSTOM
        self._apply("custom", custom, lambda v: [w.configure(state="normal" if v else "disabled")
                                                 for w in (self.from_entry, self.to_entry)])

        def state(enabled: bool) -> str:
            return "normal" if enabled else "disabled"

        self._apply("b_pair", not busy, lambda v: self.pair_button.configure(state=state(v)))
        self._apply("b_clear", not busy, lambda v: self.clear_button.configure(state=state(v)))
        self._apply("b_refresh", not busy, lambda v: self.refresh_button.configure(state=state(v)))
        self._apply("b_check", not busy, lambda v: self.check_button.configure(state=state(v)))
        self._apply("b_sync", can_sync, lambda v: self.sync_button.configure(state=state(v)))
        self._apply("b_cancel", busy, lambda v: self.cancel_button.configure(state=state(v)))

    def start(self) -> None:
        """Startup work (token check, company list) off the UI thread."""
        self.vm.background(self.vm.initialize)


def build_app(selftest: bool = False) -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(str(exc))
        # The windowed exe has no console, so print() alone would fail silently.
        if not selftest:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Tally Connector", str(exc), parent=root)
            root.destroy()
        return 1
    log_path = logfile.setup(cfg.config_dir)
    vm = ConnectorVM(cfg, get_store(cfg.config_dir))
    vm._log("Debug log: {}".format(log_path or "not writable"))
    root = tk.Tk()

    def on_callback_error(kind, value, tb) -> None:
        logging.getLogger("tally_connector.gui").error("window callback failed", exc_info=(kind, value, tb))
        messagebox.showerror("Tally Connector", redact("Unexpected error: {}: {}".format(kind.__name__, value)),
                             parent=root)

    root.report_callback_exception = on_callback_error
    app = ConnectorApp(root, vm)
    if selftest:
        root.after(500, root.destroy)  # no Tally/server traffic in a selftest
    else:
        app.start()
    root.mainloop()
    return 0
