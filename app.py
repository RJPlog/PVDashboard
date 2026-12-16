from __future__ import annotations

import calendar
import csv
import ipaddress
import json
import math
import queue
import sqlite3
import threading
import tkinter as tk
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from zoneinfo import ZoneInfo

import economics
import energy_data
import rct_client


APP_VERSION = "3.0.0"
AUTO_REFRESH_INTERVAL_MS = 10 * 60 * 1000
BASE_DIR = Path(__file__).resolve().parent
SETTINGS_FILE = BASE_DIR / "settings.json"
DATABASE_FILE = BASE_DIR / "data" / "energy.sqlite3"
DEFAULT_SETTINGS = {"host": "", "port": 8899, "timezone": "Europe/Berlin"}

COLORS = {
    "background": "#f2f5f2",
    "surface": "#ffffff",
    "ink": "#20302e",
    "muted": "#687873",
    "border": "#d7e1da",
    "accent": "#087f75",
    "selected": "#edf5f1",
    "load": "#314642",
    "solar": "#dc9a37",
    "grid_import": "#5181b4",
    "grid_export": "#c96850",
}
SERIES = (
    ("load", "Hausverbrauch"),
    ("solar", "PV-Erzeugung"),
    ("grid_import", "Netzbezug"),
    ("grid_export", "Einspeisung"),
)
WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
MONTHS = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")


def load_settings() -> dict:
    if not SETTINGS_FILE.exists():
        return DEFAULT_SETTINGS.copy()
    with SETTINGS_FILE.open("r", encoding="utf-8") as settings_file:
        settings = json.load(settings_file)
    if not isinstance(settings, dict):
        raise ValueError("Die Einstellungsdatei enthält kein gültiges Objekt.")
    return {**DEFAULT_SETTINGS, **settings}


def save_settings(settings: dict) -> None:
    # Erst vollständig schreiben, dann die bisherige Datei ersetzen.
    temporary = SETTINGS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(SETTINGS_FILE)


def format_energy(value: float | None) -> str:
    if value is None:
        return "--"
    return f"{value / 1000:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def format_currency(value: float | None) -> str:
    if value is None:
        return "--"
    return f"{value:,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")


def chart_axis_step(maximum_wh: float) -> float:
    # Vier Achsenabschnitte in kWh, mit 12 % Freiraum über dem größten Balken.
    raw_step = (maximum_wh * 1.12 or 1000) / 4000
    magnitude = 10 ** math.floor(math.log10(raw_step))
    return next(factor * magnitude for factor in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if factor * magnitude >= raw_step)


def shift_month(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    year, month = divmod(month_index, 12)
    return date(year, month + 1, min(value.day, calendar.monthrange(year, month + 1)[1]))


def shift_year(value: date, years: int) -> date:
    year = value.year + years
    return date(year, value.month, min(value.day, calendar.monthrange(year, value.month)[1]))


def calendar_periods(selected: date, resolution: str) -> list[date]:
    if resolution == "year":
        return [date(selected.year - 11 + index, 1, 1) for index in range(12)]
    if resolution == "month":
        return [date(selected.year, month, 1) for month in range(1, 13)]
    monday = selected - timedelta(days=selected.weekday())
    return [monday + timedelta(days=offset) for offset in range(7)]


class Dashboard(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PV Dashboard")
        self.geometry("1180x800")
        self.minsize(760, 720)
        self.configure(background=COLORS["background"])
        self.settings = load_settings()
        self.selected = date.today()
        self.resolution = "day"
        self.history: dict[str, dict[str, float]] = {}
        self.snapshot = None
        self.snapshot_host = None
        self.messages: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.busy = False
        self.auto_refresh_var = tk.BooleanVar(value=True)
        self.auto_refresh_timer = None
        self.bar_regions = []
        self.card_values = {}
        self.card_periods = {}
        self._create_styles()
        self._create_widgets()
        self._update_economics_visibility()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._load_history()
        self.message_timer = self.after(150, self._drain_messages)
        if self.settings.get("host"):
            if rct_client.AVAILABLE:
                self.after(300, lambda: self._start_sync("recent", interactive=False))
            else:
                self._set_status("rctclient fehlt. Bitte zuerst install.bat ausführen.", error=True)
        else:
            self._set_status("Bitte die lokale IP-Adresse des Wechselrichters eintragen.")

    def _create_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), padding=(16, 8), background=COLORS["accent"], foreground="#ffffff", borderwidth=0)
        style.map("Primary.TButton", background=[("disabled", "#b3c9c1"), ("active", "#086a62")], foreground=[("disabled", "#e8efeb")])
        style.configure("Quiet.TButton", font=("Segoe UI", 10), padding=(12, 8), background=COLORS["surface"], foreground=COLORS["ink"], bordercolor=COLORS["border"], borderwidth=1)
        style.map("Quiet.TButton", background=[("disabled", "#f2f5f2"), ("active", "#e8f1eb")], foreground=[("disabled", "#9aa8a2")])
        style.configure("Nav.TButton", font=("Segoe UI", 12, "bold"), padding=(8, 3), background=COLORS["surface"], foreground=COLORS["ink"], bordercolor=COLORS["border"], borderwidth=1)
        style.map("Nav.TButton", foreground=[("disabled", "#aab6b0")])

    def _label(self, parent, text="", **kwargs):
        return tk.Label(parent, text=text, background=kwargs.pop("background", COLORS["background"]), foreground=kwargs.pop("foreground", COLORS["ink"]), font=kwargs.pop("font", ("Segoe UI", 10)), **kwargs)

    def _create_widgets(self) -> None:
        menu = tk.Menu(self)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label="Vorhandene Historie importieren ...", command=self._import_history)
        file_menu.add_command(label="Historie als CSV exportieren ...", command=self._export_history)
        file_menu.add_separator()
        file_menu.add_command(label="Beenden", command=self._close)
        menu.add_cascade(label="Datei", menu=file_menu)
        help_menu = tk.Menu(menu, tearoff=False)
        help_menu.add_command(label="Lizenz und Hinweise", command=self._show_license)
        menu.add_cascade(label="Hilfe", menu=help_menu)
        price_menu = tk.Menu(menu, tearoff=False)
        price_menu.add_command(label="Preiszeiträume verwalten ...", command=self._edit_price_periods)
        menu.add_cascade(label="Preise", menu=price_menu)
        self.config(menu=menu)

        outer = tk.Frame(self, background=COLORS["background"], padx=28, pady=20)
        outer.pack(fill="both", expand=True)

        header = tk.Frame(outer, background=COLORS["background"])
        header.pack(fill="x", pady=(0, 14))
        self._label(header, "PV", background=COLORS["accent"], foreground="#ffffff", font=("Segoe UI", 15, "bold"), width=3, height=1).pack(side="left", padx=(0, 12))
        title_box = tk.Frame(header, background=COLORS["background"])
        title_box.pack(side="left")
        self._label(title_box, "PV Dashboard", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        self._label(title_box, "ENERGIE  ·  LOKALE ANLAGE", foreground=COLORS["muted"], font=("Segoe UI", 9)).pack(anchor="w")
        self.connection_label = self._label(header, "Nicht verbunden", foreground=COLORS["muted"], font=("Segoe UI", 10))
        self.connection_label.pack(side="right", padx=4)

        setup = tk.Frame(outer, background="#e6f0eb", padx=14, pady=11)
        setup.pack(fill="x", pady=(0, 16))
        self._label(setup, "WECHSELRICHTER", background="#e6f0eb", foreground="#4f6b60", font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 12))
        self.host_var = tk.StringVar(value=self.settings.get("host", ""))
        self.port_var = tk.StringVar(value=str(self.settings.get("port", 8899)))
        self.host_entry = ttk.Entry(setup, textvariable=self.host_var, width=20, font=("Segoe UI", 10))
        self.host_entry.pack(side="left", ipady=5, padx=(0, 8))
        self.port_entry = ttk.Entry(setup, textvariable=self.port_var, width=7, font=("Segoe UI", 10))
        self.port_entry.pack(side="left", ipady=5, padx=(0, 8))
        self.save_button = ttk.Button(setup, text="IP speichern", style="Quiet.TButton", command=self._save_connection)
        self.save_button.pack(side="left")
        self.auto_refresh_frame = tk.Frame(setup, background="#e6f0eb")
        self.auto_refresh_frame.pack(side="right", padx=(12, 0))
        self.auto_refresh_check = ttk.Checkbutton(self.auto_refresh_frame, text="Automatisch aktualisieren", variable=self.auto_refresh_var, command=self._auto_refresh_changed)
        self.auto_refresh_check.pack(side="left")
        self.auto_status_label = self._label(self.auto_refresh_frame, "10 min", background="#e6f0eb", foreground=COLORS["muted"], font=("Segoe UI", 9))
        self.auto_status_label.pack(side="left", padx=(8, 0))
        self.refresh_button = ttk.Button(setup, text="Aktualisieren", style="Primary.TButton", command=lambda: self._start_sync("recent"))
        self.refresh_button.pack(side="right")
        self.connection_setup = setup
        self.auto_refresh_compact = None
        setup.bind("<Configure>", lambda _event: self._layout_auto_refresh())
        self.auto_status_label.bind("<Configure>", lambda _event: self._layout_auto_refresh())

        toolbar = tk.Frame(outer, background=COLORS["background"])
        toolbar.pack(fill="x", pady=(0, 12))
        self._label(toolbar, "ENERGIEVERLAUF", foreground=COLORS["muted"], font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 14))
        self.day_button = ttk.Button(toolbar, text="Tage", style="Primary.TButton", command=lambda: self._set_resolution("day"))
        self.day_button.pack(side="left", padx=(0, 3))
        self.month_button = ttk.Button(toolbar, text="Monate", style="Quiet.TButton", command=lambda: self._set_resolution("month"))
        self.month_button.pack(side="left", padx=(0, 3))
        self.year_button = ttk.Button(toolbar, text="Jahre", style="Quiet.TButton", command=lambda: self._set_resolution("year"))
        self.year_button.pack(side="left")
        self.history_button = ttk.Button(toolbar, text="Logger-Historie importieren", style="Quiet.TButton", command=lambda: self._start_sync("history"))
        self.history_button.pack(side="right")

        cards = tk.Frame(outer, background=COLORS["background"])
        cards.pack(fill="x", pady=(0, 14))
        for index, (metric, label) in enumerate(SERIES):
            cards.grid_columnconfigure(index, weight=1, uniform="metric")
            card = tk.Frame(cards, background=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1, padx=14, pady=12)
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 6, 0 if index == len(SERIES) - 1 else 6))
            heading = tk.Frame(card, background=COLORS["surface"])
            heading.pack(fill="x")
            tk.Frame(heading, background=COLORS[metric], width=9, height=9).pack(side="left", padx=(0, 8))
            self._label(heading, label, background=COLORS["surface"], foreground=COLORS["muted"], font=("Segoe UI", 9, "bold")).pack(side="left")
            value = self._label(card, "-- kWh", background=COLORS["surface"], font=("Segoe UI", 20))
            value.pack(anchor="w", pady=(10, 4))
            period = self._label(card, "", background=COLORS["surface"], foreground=COLORS["muted"], font=("Segoe UI", 9), height=2, anchor="nw", justify="left")
            period.pack(fill="x", anchor="w")
            self.card_values[metric] = value
            self.card_periods[metric] = period

        self.economics_slot = tk.Frame(outer, background=COLORS["background"])
        self.economics_slot.pack(fill="x")
        self.economics_frame = tk.Frame(self.economics_slot, background="#e6f0eb", padx=12, pady=7)
        self.economics_frame.grid_columnconfigure(0, weight=0)
        self.economics_frame.grid_columnconfigure(1, weight=1)
        self.economics_frame.grid_columnconfigure(2, weight=0)
        self.economics_title = self._label(self.economics_frame, "WIRTSCHAFTLICHKEIT", background="#e6f0eb", foreground="#4f6b60", font=("Segoe UI", 9, "bold"), anchor="w", justify="left", height=2)
        self.economics_title.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 12))
        self.economics_metrics = tk.Frame(self.economics_frame, background="#e6f0eb")
        self.economics_metrics.grid(row=0, column=1, sticky="")
        self.economics_values = {}
        for key, heading in (("self_consumption", "Vermiedener Bezug"), ("feed_revenue", "Einspeisevergütung"), ("annual", "Einsparung")):
            metric = tk.Frame(self.economics_metrics, background="#e6f0eb")
            metric.pack(side="left", padx=12)
            self._label(metric, heading, background="#e6f0eb", foreground=COLORS["muted"], font=("Segoe UI", 9), anchor="w").pack(anchor="w")
            value = self._label(metric, "--", background="#e6f0eb", font=("Segoe UI", 11, "bold"), anchor="w")
            value.pack(anchor="w")
            self.economics_values[key] = value
        self.economics_total = self._label(self.economics_frame, "", background="#e6f0eb", foreground=COLORS["accent"], font=("Segoe UI", 11, "bold"), anchor="e", justify="right", height=2)
        self.economics_total.grid(row=0, column=2, rowspan=2, sticky="e", padx=(12, 0))

        chart_header = tk.Frame(outer, background=COLORS["background"])
        chart_header.pack(fill="x", pady=(0, 6))
        self.chart_title = self._label(chart_header, "Tägliche Energiewerte", font=("Segoe UI", 12, "bold"))
        self.chart_title.pack(side="left")
        self.next_button = ttk.Button(chart_header, text="›", width=3, style="Nav.TButton", command=lambda: self._move_period(1))
        self.next_button.pack(side="right")
        self.range_label = self._label(chart_header, "", foreground=COLORS["muted"], font=("Segoe UI", 10), width=24)
        self.range_label.pack(side="right")
        self.previous_button = ttk.Button(chart_header, text="‹", width=3, style="Nav.TButton", command=lambda: self._move_period(-1))
        self.previous_button.pack(side="right")
        date_controls = tk.Frame(chart_header, background=COLORS["background"])
        date_controls.pack(side="right", padx=(0, 10))
        self.date_var = tk.StringVar(value=date.today().strftime("%d.%m.%Y"))
        self.date_entry = ttk.Entry(date_controls, textvariable=self.date_var, width=12, font=("Segoe UI", 10), justify="center")
        self.date_entry.grid(row=0, column=1, sticky="ns")
        self.date_entry.bind("<Return>", lambda _event: self._go_to_date())
        self.today_button = ttk.Button(date_controls, text="Heute", style="Quiet.TButton", command=self._go_to_today)
        self.today_button.grid(row=0, column=0, sticky="ns", padx=(0, 4))

        self.canvas = tk.Canvas(outer, background=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1, height=80, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self._draw_chart())
        self.canvas.bind("<Motion>", self._chart_motion)
        self.canvas.bind("<Leave>", lambda _event: self.chart_detail.config(text=""))
        self.canvas.bind("<Button-1>", self._chart_click)

        chart_footer = tk.Frame(outer, background=COLORS["background"])
        chart_footer.pack(fill="x", pady=(8, 4))
        for metric, label in SERIES:
            item = tk.Frame(chart_footer, background=COLORS["background"])
            item.pack(side="left", padx=(0, 14))
            tk.Frame(item, background=COLORS[metric], width=8, height=8).pack(side="left", padx=(0, 5))
            self._label(item, label, foreground=COLORS["muted"], font=("Segoe UI", 9)).pack(side="left")
        self.chart_detail = self._label(outer, "", foreground=COLORS["muted"], font=("Segoe UI", 9), anchor="w")
        self.chart_detail.pack(fill="x")
        self.status_label = self._label(outer, "", foreground=COLORS["muted"], font=("Segoe UI", 9), anchor="w", justify="left", wraplength=1050)
        self.status_label.pack(fill="x", pady=(6, 0))

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status_label.config(text=text, foreground="#a74736" if error else COLORS["muted"])

    def _save_connection(self, silent: bool = False) -> bool:
        host = self.host_var.get().strip()
        try:
            ipaddress.ip_address(host)
            port = int(self.port_var.get())
            if not 1 <= port <= 65535:
                raise ValueError("port")
        except ValueError:
            self._set_status("Bitte eine gültige IP-Adresse und Portnummer eingeben.", error=True)
            if not silent:
                messagebox.showwarning("Verbindung", "Bitte eine gültige IP-Adresse und Portnummer eingeben.", parent=self)
            return False
        try:
            settings = {**self.settings, "host": host, "port": port}
            save_settings(settings)
        except OSError as error:
            self._set_status(f"Einstellungen konnten nicht gespeichert werden: {error}", error=True)
            return False
        if (self.settings.get("host"), self.settings.get("port")) != (host, port):
            self.snapshot = None
            self.snapshot_host = None
        self.settings = settings
        self.connection_label.config(text="IP gespeichert", foreground=COLORS["muted"])
        self._schedule_auto_refresh()
        if not silent:
            self._set_status("IP-Adresse gespeichert.")
        return True

    def _auto_refresh_changed(self) -> None:
        if self.auto_refresh_var.get():
            self._set_status("Automatische Aktualisierung aktiviert (10 Minuten).")
            self._schedule_auto_refresh()
        else:
            if self.auto_refresh_timer is not None:
                self.after_cancel(self.auto_refresh_timer)
                self.auto_refresh_timer = None
            self.auto_status_label.config(text="deaktiviert")

    def _layout_auto_refresh(self) -> None:
        children = self.connection_setup.winfo_children()
        required_width = sum(widget.winfo_reqwidth() for widget in children) + 56
        compact = self.connection_setup.winfo_width() < required_width
        if compact == self.auto_refresh_compact:
            return
        self.auto_refresh_compact = compact
        self.auto_refresh_frame.pack_forget()
        if compact:
            self.auto_refresh_frame.pack(side="bottom", anchor="e", pady=(4, 0), before=children[0])
        else:
            self.auto_refresh_frame.pack(side="right", padx=(12, 0), before=self.refresh_button)

    def _schedule_auto_refresh(self) -> None:
        if self.auto_refresh_timer is not None:
            self.after_cancel(self.auto_refresh_timer)
            self.auto_refresh_timer = None
        if self.auto_refresh_var.get() and self.settings.get("host"):
            next_refresh = datetime.now() + timedelta(milliseconds=AUTO_REFRESH_INTERVAL_MS)
            self.auto_refresh_timer = self.after(AUTO_REFRESH_INTERVAL_MS, self._auto_refresh_tick)
            self.auto_status_label.config(text=f"Nächste Abfrage {next_refresh:%H:%M}")

    def _auto_refresh_tick(self) -> None:
        self.auto_refresh_timer = None
        if self.auto_refresh_var.get() and self.settings.get("host"):
            # Während einer laufenden Abfrage keine zweite Verbindung starten.
            if self.busy:
                self._schedule_auto_refresh()
            else:
                self._start_sync("current", interactive=False)

    def _set_resolution(self, resolution: str) -> None:
        if resolution == self.resolution:
            return
        self.resolution = resolution
        self.day_button.configure(style="Primary.TButton" if resolution == "day" else "Quiet.TButton")
        self.month_button.configure(style="Primary.TButton" if resolution == "month" else "Quiet.TButton")
        self.year_button.configure(style="Primary.TButton" if resolution == "year" else "Quiet.TButton")
        if resolution == "day":
            title = "Tägliche Energiewerte"
        elif resolution == "month":
            title = "Monatliche Energiewerte"
        else:
            title = "Jährliche Energiewerte"
        self.chart_title.config(text=title)
        self._update_economics_visibility()
        self._load_history()

    def _move_period(self, direction: int) -> None:
        if self.resolution == "day":
            self.selected += timedelta(days=direction)
        elif self.resolution == "month":
            self.selected = shift_month(self.selected, direction)
        else:
            self.selected = shift_year(self.selected, direction)
        self._render()

    def _go_to_date(self) -> None:
        try:
            target = datetime.strptime(self.date_var.get().strip(), "%d.%m.%Y").date()
        except ValueError:
            self._set_status("Bitte ein gültiges Datum im Format TT.MM.JJJJ eingeben.", error=True)
            self.date_entry.focus_set()
            return
        if target > date.today():
            self._set_status("Ein zukünftiges Datum kann nicht ausgewählt werden.", error=True)
            self.date_entry.focus_set()
            return
        self.selected = target
        self._set_status(f"Ausgewählt: {target:%d.%m.%Y}")
        self._render()

    def _go_to_today(self) -> None:
        self.selected = date.today()
        self._set_status(f"Ausgewählt: {self.selected:%d.%m.%Y}")
        self._render()

    def _period_key(self, value: date) -> str:
        if self.resolution == "day":
            return value.isoformat()
        if self.resolution == "month":
            return value.strftime("%Y-%m")
        return str(value.year)

    def _update_economics_visibility(self) -> None:
        self.economics_frame.pack(fill="x", pady=(0, 10))

    def _economics_data(self) -> tuple[dict, list[dict], int | None]:
        daily = energy_data.load_history(DATABASE_FILE, "day")
        monthly = energy_data.load_history(DATABASE_FILE, "month")
        if self.snapshot and self.snapshot_host == (self.settings.get("host"), self.settings.get("port")):
            today = date.today().isoformat()
            if self.snapshot.get("period") == today:
                current = daily.setdefault(today, {})
                for metric in ("solar_a", "solar_b", "grid_export"):
                    current.pop(metric, None)
                current.update(self.snapshot.get("values", {}))
        periods = economics.price_periods(self.settings)
        years = [int(period[:4]) for period in (*daily.keys(), *monthly.keys())]
        years.extend(int(period["start"][:4]) for period in periods if period["start"] <= date.today().isoformat())
        return daily, periods, min(years) if years else None

    def _render_economics(self, selected: date) -> None:
        daily, periods, first_year = self._economics_data()
        today = date.today()
        if self.resolution == "day":
            start = end = selected
            period_label = f"am Tag {selected:%d.%m.%y}"
        elif self.resolution == "month":
            start = selected.replace(day=1)
            end = min(shift_month(start, 1) - timedelta(days=1), today)
            period_label = f"im Monat {selected:%m/%y}"
        else:
            start = date(selected.year, 1, 1)
            end = min(date(selected.year, 12, 31), today)
            period_label = f"im Jahr {selected:%Y}"
        result = economics.calculate(daily, periods, start, end)
        self.economics_title.config(text=f"WIRTSCHAFTLICHKEIT\n{period_label}")
        for key, amount, count in (("self_consumption", result["avoided"], result["avoided_days"]), ("feed_revenue", result["revenue"], result["revenue_days"]), ("annual", result["avoided"] + result["revenue"], result["avoided_days"] + result["revenue_days"])):
            text = format_currency(amount) if count else "nicht berechenbar"
            self.economics_values[key].config(text=text)
        if first_year is None or first_year > today.year:
            total_text = "nicht berechenbar"
        else:
            total = economics.calculate(daily, periods, date(first_year, 1, 1), today)
            count = total["avoided_days"] + total["revenue_days"]
            total_text = format_currency(total["avoided"] + total["revenue"]) if count else "nicht berechenbar"
        self.economics_total.config(text=f"Gesamte Einsparung\n{total_text}")

    def _annual_history(self) -> dict:
        monthly = energy_data.load_history(DATABASE_FILE, "month")
        annual = {}
        for period, values in monthly.items():
            year = period[:4]
            annual.setdefault(year, {})
            for metric, value in values.items():
                # Einspeisung kann negativ gespeichert sein; Beträge vor dem Summieren vereinheitlichen.
                if metric == "grid_export":
                    value = abs(value)
                annual[year][metric] = annual[year].get(metric, 0) + value
        return annual

    def _effective_history(self) -> dict:
        if self.resolution == "year":
            return self._annual_history()
        data = {period: values.copy() for period, values in self.history.items()}
        # Den aktuellen Zwischenstand nur für den passenden Anschluss und Tag anzeigen;
        # gespeicherte Loggerwerte werden dabei nicht verändert.
        if self.resolution == "day" and self.snapshot and self.snapshot_host == (self.settings.get("host"), self.settings.get("port")):
            today = date.today().isoformat()
            if self.snapshot.get("period") == today:
                data.setdefault(today, {}).update(self.snapshot.get("values", {}))
        return data

    def _load_history(self) -> None:
        try:
            history_resolution = "month" if self.resolution == "year" else self.resolution
            self.history = energy_data.load_history(DATABASE_FILE, history_resolution)
        except Exception as error:
            self.history = {}
            self._set_status(f"Datenbank konnte nicht gelesen werden: {error}", error=True)
        self._render()

    def _value(self, records: dict, key: str, metric: str):
        values = records.get(key, {})
        if metric == "solar":
            solar_a = values.get("solar_a")
            solar_b = values.get("solar_b")
            return None if solar_a is None and solar_b is None else (solar_a or 0) + (solar_b or 0)
        value = values.get(metric)
        return abs(value) if metric == "grid_export" and value is not None else value

    def _render(self) -> None:
        self.date_var.set(self.selected.strftime("%d.%m.%Y"))
        records = self._effective_history()
        selected_key = self._period_key(self.selected)
        self._render_economics(self.selected)
        for metric, _label in SERIES:
            self.card_values[metric].config(text=f"{format_energy(self._value(records, selected_key, metric))} kWh")
            description = selected_key
            snapshot_metrics = self.snapshot.get("values", {}) if self.snapshot and self.snapshot_host == (self.settings.get("host"), self.settings.get("port")) and self.snapshot.get("period") == selected_key and self.snapshot.get("period") == date.today().isoformat() and self.resolution == "day" else {}
            snapshot_active = metric in snapshot_metrics or (metric == "solar" and "solar_a" in snapshot_metrics and "solar_b" in snapshot_metrics)
            if snapshot_active:
                observed = datetime.fromisoformat(self.snapshot["observed_at"])
                description += f"\nZwischenstand {observed:%H:%M}"
            self.card_periods[metric].config(text=description)
        periods = sorted(records)
        self.previous_button.configure(state="normal" if periods and selected_key > periods[0] else "disabled")
        self.next_button.configure(state="normal" if selected_key < self._period_key(date.today()) else "disabled")
        self._draw_chart()

    def _draw_chart(self) -> None:
        if not hasattr(self, "canvas"):
            return
        canvas = self.canvas
        canvas.delete("all")
        self.bar_regions = []
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        if width < 100 or height < 80:
            return
        left, right, top, bottom = 55, 18, 18, 42
        plot_width, plot_height = width - left - right, height - top - bottom
        records = self._effective_history()
        periods = calendar_periods(self.selected, self.resolution)
        keys = [self._period_key(value) for value in periods]
        values = [self._value(records, key, metric) for key in keys for metric, _label in SERIES]
        valid = [value for value in values if value is not None and value >= 0]
        axis_step = chart_axis_step(max(valid, default=0))
        maximum = axis_step * 4000
        decimals = max(0, -math.floor(math.log10(axis_step)))
        if not math.isclose(round(axis_step, decimals), axis_step, rel_tol=1e-9):
            decimals += 1
        for tick in range(5):
            axis_y = top + plot_height * tick / 4
            canvas.create_line(left, axis_y, width - right, axis_y, fill="#e9efeb")
            if valid:
                axis_value = axis_step * (4 - tick)
                label = f"{axis_value:.{decimals}f}".replace(".", ",")
                canvas.create_text(left - 8, axis_y, text=label, anchor="e", fill=COLORS["muted"], font=("Segoe UI", 9))
        group_width = plot_width / len(keys)
        bar_width = max(2, min(18, group_width * 0.68 / len(SERIES)))
        selected_key = self._period_key(self.selected)
        for index, key in enumerate(keys):
            group_x = left + index * group_width
            if key == selected_key:
                canvas.create_rectangle(group_x + 2, top, group_x + group_width - 2, top + plot_height, fill=COLORS["selected"], outline="")
            start_x = group_x + (group_width - bar_width * len(SERIES)) / 2
            for series_index, (metric, label) in enumerate(SERIES):
                value = self._value(records, key, metric)
                if value is None or value < 0:
                    continue
                bar_height = max(1, value / maximum * plot_height)
                x1 = start_x + series_index * bar_width
                x2 = x1 + max(1, bar_width - 2)
                y1 = top + plot_height - bar_height
                y2 = top + plot_height
                canvas.create_rectangle(x1, y1, x2, y2, fill=COLORS[metric], outline="")
                self.bar_regions.append((x1, y1, x2, y2, key, label, value))
            if self.resolution == "year":
                label = str(periods[index].year)
            elif self.resolution == "day":
                label = WEEKDAYS[index]
            else:
                label = MONTHS[index]
            canvas.create_text(group_x + group_width / 2, height - 19, text=label, fill=COLORS["muted"], font=("Segoe UI", 9))
        if not valid:
            canvas.create_text(width / 2, height / 2, text="Keine Werte für diesen Zeitraum", fill=COLORS["muted"], font=("Segoe UI", 10))
        if self.resolution == "day":
            self.range_label.config(text=f"{periods[0]:%d.%m.%Y} – {periods[-1]:%d.%m.%Y}")
        elif self.resolution == "month":
            self.range_label.config(text=str(self.selected.year))
        else:
            self.range_label.config(text=f"{periods[0].year} – {periods[-1].year}")

    def _chart_motion(self, event) -> None:
        for x1, y1, x2, y2, period, label, value in self.bar_regions:
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                self.chart_detail.config(text=f"{period}  ·  {label}: {format_energy(value)} kWh")
                return
        self.chart_detail.config(text="")

    def _chart_click(self, event) -> None:
        width = self.canvas.winfo_width()
        plot_width = width - 55 - 18
        periods = calendar_periods(self.selected, self.resolution)
        if plot_width <= 0 or not 55 <= event.x <= width - 18:
            return
        index = min(len(periods) - 1, int((event.x - 55) / (plot_width / len(periods))))
        candidate = periods[index]
        if self._period_key(candidate) <= self._period_key(date.today()):
            self.selected = candidate
            self._render()

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for widget in (self.refresh_button, self.history_button, self.save_button, self.host_entry, self.port_entry, self.auto_refresh_check):
            widget.configure(state="disabled" if busy else "normal")

    def _start_sync(self, mode: str, interactive: bool = True) -> None:
        if self.busy or not self._save_connection(silent=not interactive):
            return
        if not rct_client.AVAILABLE:
            self._set_status("rctclient fehlt. Bitte zuerst install.bat ausführen.", error=True)
            return
        self._set_busy(True)
        self.connection_label.config(text="Lese Daten ...", foreground=COLORS["accent"])
        settings = self.settings.copy()
        self.stop_event.clear()

        # Tk-Widgets nur im Hauptthread ändern; der Worker meldet Ergebnisse per Queue.
        def worker():
            try:
                result = rct_client.synchronize(settings, DATABASE_FILE, mode, lambda text: self.messages.put(("progress", text)), self.stop_event, lambda snapshot: self.messages.put(("snapshot", snapshot)))
                self.messages.put(("finished", result))
            except Exception as error:
                self.messages.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _drain_messages(self) -> None:
        # Tkinter-Timer leert die Queue; er ist keine Wechselrichter-Abfrage.
        if self.message_timer is not None:
            self.after_cancel(self.message_timer)
            self.message_timer = None
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "progress":
                    self._set_status(payload)
                elif kind == "snapshot":
                    self.snapshot = payload
                    self.snapshot_host = (self.settings.get("host"), self.settings.get("port"))
                    self._render()
                elif kind == "error":
                    self._set_busy(False)
                    self.connection_label.config(text="Nicht erreichbar", foreground="#a74736")
                    self._set_status(f"Aktualisierung fehlgeschlagen: {payload}", error=True)
                elif kind == "finished":
                    self._set_busy(False)
                    self.snapshot = payload.get("snapshot")
                    self.snapshot_host = (self.settings.get("host"), self.settings.get("port"))
                    self.connection_label.config(text="Zuletzt verbunden", foreground=COLORS["accent"])
                    self.auto_status_label.config(text=f"letzte Abfrage {datetime.now():%H:%M}")
                    self._schedule_auto_refresh()
                    self._load_history()
                    if payload["errors"]:
                        self._set_status(f"Teilweise aktualisiert: {'; '.join(payload['errors'])}", error=True)
                    else:
                        self._set_status(f"Aktualisiert um {datetime.now():%H:%M} · {payload['count']} historische Werte eingelesen.")
        except queue.Empty:
            pass
        self.message_timer = self.after(150, self._drain_messages)

    def _import_history(self) -> None:
        if self.busy:
            messagebox.showinfo("Import", "Bitte warten, bis die Aktualisierung abgeschlossen ist.", parent=self)
            return
        selected = filedialog.askopenfilename(parent=self, title="Bisherige energy.sqlite3 auswählen", filetypes=[("SQLite-Datenbank", "*.sqlite3 *.db"), ("Alle Dateien", "*.*")])
        if not selected:
            return
        try:
            count = energy_data.import_history(Path(selected), DATABASE_FILE)
        except Exception as error:
            messagebox.showerror("Import fehlgeschlagen", str(error), parent=self)
            return
        self._load_history()
        self._set_status(f"{count} bisher fehlende Werte importiert. Vorhandene Werte wurden nicht überschrieben.")

    def _export_history(self) -> None:
        selected = filedialog.asksaveasfilename(parent=self, title="Historie exportieren", defaultextension=".csv", filetypes=[("CSV-Datei", "*.csv")])
        if not selected:
            return
        try:
            with energy_data.open_database(DATABASE_FILE) as connection:
                rows = connection.execute("SELECT resolution, period, metric, value_wh FROM energy_history ORDER BY resolution, period, metric").fetchall()
            with open(selected, "w", encoding="utf-8-sig", newline="") as output:
                writer = csv.writer(output, delimiter=";")
                writer.writerow(["Zeitraumtyp", "Zeitraum", "Messgröße", "Wert (Wh)"])
                writer.writerows(rows)
        except (OSError, ValueError, sqlite3.Error) as error:
            messagebox.showerror("Export fehlgeschlagen", str(error), parent=self)
            return
        self._set_status(f"{len(rows)} gespeicherte Werte exportiert.")

    def _edit_price_periods(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Preiszeiträume verwalten")
        dialog.transient(self)
        dialog.grab_set()
        dialog.configure(background=COLORS["background"])
        dialog.geometry("820x600")
        dialog.minsize(650, 480)
        content = tk.Frame(dialog, background=COLORS["background"], padx=20, pady=18)
        content.pack(fill="both", expand=True)
        self._label(content, "Preiszeiträume", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        self._label(content, "Strompreis und Einspeisevergütung in ct/kWh", foreground=COLORS["muted"]).pack(anchor="w", pady=(2, 12))
        table_frame = tk.Frame(content, background=COLORS["background"])
        table_frame.pack(fill="both", expand=True)
        table = ttk.Treeview(table_frame, columns=("start", "end", "kind", "price"), show="headings", selectmode="browse", height=7)
        for column, heading, width in (("start", "Von", 120), ("end", "Bis", 120), ("kind", "Art", 220), ("price", "Preis", 130)):
            table.heading(column, text=heading)
            table.column(column, width=width, minwidth=80)
        table_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=table_scroll.set)
        table_scroll.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        buttons = tk.Frame(content, background=COLORS["background"])
        buttons.pack(fill="x", pady=(10, 18))
        self._label(content, "Fehlende Angaben und Tageswerte", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 7))
        missing_range = self._label(content, "", foreground=COLORS["muted"], font=("Segoe UI", 9))
        missing_range.pack(anchor="w", pady=(0, 5))
        missing_frame = tk.Frame(content, background=COLORS["background"])
        missing_frame.pack(fill="both", expand=True)
        missing_text = tk.Text(missing_frame, height=6, wrap="word", background="#fff7e8", foreground=COLORS["ink"], font=("Segoe UI", 10), relief="flat", padx=10, pady=8)
        missing_scroll = ttk.Scrollbar(missing_frame, orient="vertical", command=missing_text.yview)
        missing_text.configure(yscrollcommand=missing_scroll.set)
        missing_scroll.pack(side="right", fill="y")
        missing_text.pack(side="left", fill="both", expand=True)
        ttk.Button(content, text="Schließen", command=dialog.destroy).pack(anchor="e", pady=(14, 0))

        def refresh():
            table.delete(*table.get_children())
            daily, periods, first_year = self._economics_data()
            for index, period in sorted(enumerate(periods), key=lambda item: (item[1]["start"], item[1]["kind"])):
                first = date.fromisoformat(period["start"]).strftime("%d.%m.%Y")
                last = date.fromisoformat(period["end"]).strftime("%d.%m.%Y") if period.get("end") else "offen"
                table.insert("", "end", iid=str(index), values=(first, last, economics.PRICE_TYPES[period["kind"]], f"{float(period['price']):.2f} ct/kWh".replace(".", ",")))
            lines = []
            if first_year is not None:
                missing_range.config(text=f"Prüfzeitraum: 01.01.{first_year} bis {date.today():%d.%m.%Y}")
                result = economics.calculate(daily, periods, date(first_year, 1, 1), date.today())
                for key, label in (("electricity", "Preis fehlt: Strompreis"), ("feed_in", "Preis fehlt: Einspeisevergütung"), ("solar_a", "Tageswert fehlt: PV String A"), ("solar_b", "Tageswert fehlt: PV String B"), ("grid_export", "Tageswert fehlt: Einspeisung")):
                    for first, last in economics.date_ranges(result["missing"][key]):
                        span = first.strftime("%d.%m.%Y")
                        if last != first:
                            span += " – " + last.strftime("%d.%m.%Y")
                        lines.append(f"{label} · {span}")
            else:
                missing_range.config(text="")
            missing_text.configure(state="normal")
            missing_text.delete("1.0", "end")
            missing_text.insert("1.0", "\n".join(lines) if lines else ("Keine fehlenden Angaben im betrachteten Zeitraum." if first_year is not None else "Noch keine Daten oder Preise vorhanden."))
            missing_text.configure(state="disabled")

        def store(periods):
            settings = {**self.settings, "price_periods": periods}
            try:
                economics.validate_periods(periods)
                save_settings(settings)
            except (OSError, ValueError) as error:
                messagebox.showerror("Preiszeiträume", str(error), parent=dialog)
                return False
            self.settings = settings
            self._render()
            refresh()
            self._set_status("Preiszeiträume gespeichert.")
            return True

        def edit(index=None):
            periods = economics.price_periods(self.settings)
            period = periods[index] if index is not None else {"start": date.today().isoformat(), "end": "", "kind": "electricity", "price": ""}
            editor = tk.Toplevel(dialog)
            editor.title("Zeitraum bearbeiten" if index is not None else "Zeitraum hinzufügen")
            editor.transient(dialog)
            editor.grab_set()
            editor.configure(background=COLORS["background"])
            fields = tk.Frame(editor, background=COLORS["background"], padx=20, pady=18)
            fields.pack(fill="both", expand=True)
            start_var = tk.StringVar(value=date.fromisoformat(period["start"]).strftime("%d.%m.%Y"))
            end_var = tk.StringVar(value=date.fromisoformat(period["end"]).strftime("%d.%m.%Y") if period.get("end") else "")
            kind_var = tk.StringVar(value=economics.PRICE_TYPES[period["kind"]])
            price_var = tk.StringVar(value=str(period["price"]).replace(".", ","))
            for row, (label, variable) in enumerate((("Von (TT.MM.JJJJ)", start_var), ("Bis (leer = offen)", end_var), ("Art", kind_var), ("Preis (ct/kWh)", price_var))):
                self._label(fields, label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=5)
                widget = ttk.Combobox(fields, textvariable=variable, values=list(economics.PRICE_TYPES.values()), state="readonly", width=25) if row == 2 else ttk.Entry(fields, textvariable=variable, width=27)
                widget.grid(row=row, column=1, sticky="ew", pady=5)

            def close_editor():
                editor.destroy()
                dialog.grab_set()

            def save():
                try:
                    start = datetime.strptime(start_var.get().strip(), "%d.%m.%Y").date().isoformat()
                    end = datetime.strptime(end_var.get().strip(), "%d.%m.%Y").date().isoformat() if end_var.get().strip() else ""
                    kind = next(key for key, label in economics.PRICE_TYPES.items() if label == kind_var.get())
                    price = float(price_var.get().strip().replace(",", "."))
                    new_period = {"start": start, "end": end, "kind": kind, "price": price}
                    updated = periods.copy()
                    if index is None:
                        updated.append(new_period)
                    else:
                        updated[index] = new_period
                    economics.validate_periods(updated)
                except (ValueError, StopIteration) as error:
                    messagebox.showwarning("Preiszeitraum", str(error) or "Bitte gültige Angaben eingeben.", parent=editor)
                    return
                if store(updated):
                    close_editor()

            editor.protocol("WM_DELETE_WINDOW", close_editor)
            actions = tk.Frame(fields, background=COLORS["background"])
            actions.grid(row=4, column=0, columnspan=2, sticky="e", pady=(14, 0))
            ttk.Button(actions, text="Abbrechen", command=close_editor).pack(side="left", padx=(0, 8))
            ttk.Button(actions, text="Speichern", style="Primary.TButton", command=save).pack(side="left")

        def selected_index():
            selection = table.selection()
            if not selection:
                messagebox.showinfo("Preiszeiträume", "Bitte zuerst einen Zeitraum auswählen.", parent=dialog)
                return None
            return int(selection[0])

        def edit_selected():
            index = selected_index()
            if index is not None:
                edit(index)

        def delete_selected():
            index = selected_index()
            if index is not None and messagebox.askyesno("Preiszeitraum löschen", "Diesen Zeitraum wirklich löschen?", parent=dialog):
                periods = economics.price_periods(self.settings)
                del periods[index]
                store(periods)

        ttk.Button(buttons, text="+ Zeitraum hinzufügen", style="Primary.TButton", command=edit).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Bearbeiten", style="Quiet.TButton", command=edit_selected).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Löschen", style="Quiet.TButton", command=delete_selected).pack(side="left")
        table.bind("<Double-1>", lambda _event: edit_selected())
        refresh()

    def _show_license(self) -> None:
        messagebox.showinfo(
            "Lizenz und Hinweise",
            f"PV Dashboard {APP_VERSION}\n"
            "Copyright (C) 2026 RJPlog\n\n"
            "Dieses Programm steht unter der GNU General Public License, Version 3 oder einer späteren Version.\n"
            "Es wird ohne Gewährleistung bereitgestellt. Sie dürfen es unter den\n"
            "Bedingungen dieser Lizenz weitergeben und verändern.\n\n"
            f"Lizenzdatei: {BASE_DIR / 'LICENSE'}\n"
            "Vollständiger Lizenztext: https://www.gnu.org/licenses/gpl-3.0.txt\n"
            f"Drittanbieter-Hinweise: {BASE_DIR / 'THIRD_PARTY_NOTICES.md'}\n\n"
            "Dieses unabhängige Projekt wird vom Gerätehersteller nicht unterstützt.",
            parent=self,
        )

    def _close(self) -> None:
        if self.busy and not messagebox.askyesno("Aktualisierung läuft", "Die laufende Aktualisierung abbrechen und das Fenster schließen?", parent=self):
            return
        self.stop_event.set()
        if self.auto_refresh_timer is not None:
            self.after_cancel(self.auto_refresh_timer)
            self.auto_refresh_timer = None
        if self.message_timer is not None:
            self.after_cancel(self.message_timer)
            self.message_timer = None
        self.destroy()


def main() -> None:
    try:
        application = Dashboard()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("PV Dashboard", f"Einstellungen konnten nicht geladen werden: {error}", parent=root)
        root.destroy()
        return
    application.mainloop()


if __name__ == "__main__":
    main()