import pathlib
import sqlite3
import tempfile
import threading
import tkinter.font
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import app
import energy_data
import rct_client


class FakeInverter:
    def __init__(self, missing=None):
        self.missing = missing

    def query_value(self, name):
        if name == self.missing:
            raise TimeoutError("not available")
        return {
            "energy.e_load_day": 5000,
            "energy.e_dc_day[0]": 1234,
            "energy.e_dc_day[1]": 2345,
            "energy.e_grid_load_day": 500,
            "energy.e_grid_feed_day": -900,
        }[name]


class CalendarTests(unittest.TestCase):
    def test_chart_axis_uses_rounded_steps(self):
        self.assertEqual(app.chart_axis_step(150000), 50)
        self.assertEqual(app.chart_axis_step(56000), 20)
        self.assertEqual(app.chart_axis_step(10200000), 3000)
        self.assertEqual(app.chart_axis_step(10000000), 3000)
        self.assertAlmostEqual(app.chart_axis_step(10), 0.003)
        self.assertAlmostEqual(app.chart_axis_step(0), 0.25)

    def test_chart_axis_utilizes_upper_third(self):
        for exponent in range(-4, 10):
            for mantissa in (1, 1.1, 1.49, 1.99, 2.49, 2.99, 3.99, 4.99, 5.99, 7.99, 9.99):
                maximum_wh = mantissa * 10 ** exponent
                axis_maximum_wh = app.chart_axis_step(maximum_wh) * 4000
                with self.subTest(maximum_wh=maximum_wh):
                    self.assertLessEqual(maximum_wh, axis_maximum_wh)
                    self.assertGreaterEqual(maximum_wh / axis_maximum_wh, 2 / 3)

    def test_calendar_week_crosses_year(self):
        periods = app.calendar_periods(date(2027, 1, 1), "day")
        self.assertEqual(periods[0], date(2026, 12, 28))
        self.assertEqual(periods[-1], date(2027, 1, 3))
        self.assertEqual(len(periods), 7)

    def test_calendar_year_and_leap_month(self):
        periods = app.calendar_periods(date(2028, 3, 10), "month")
        self.assertEqual(len(periods), 12)
        self.assertEqual(periods[0], date(2028, 1, 1))
        self.assertEqual(periods[-1], date(2028, 12, 1))
        self.assertEqual(app.shift_month(date(2028, 1, 31), 1), date(2028, 2, 29))
        years = app.calendar_periods(date(2028, 6, 1), "year")
        self.assertEqual(years[0], date(2017, 1, 1))
        self.assertEqual(years[-1], date(2028, 1, 1))
        self.assertEqual(app.shift_year(date(2028, 2, 29), 1), date(2029, 2, 28))
        self.assertEqual(app.format_energy(12345), "12,35")


class DatabaseTests(unittest.TestCase):
    def test_import_preserves_source_and_existing_values(self):
        with tempfile.TemporaryDirectory(prefix="pvd-import-test-") as folder:
            source = pathlib.Path(folder) / "old.sqlite3"
            destination = pathlib.Path(folder) / "new.sqlite3"
            energy_data.store_points(source, "day", "load", {"2026-12-01": 100, "2026-12-02": 200})
            energy_data.store_points(destination, "day", "load", {"2026-12-01": 999})
            self.assertEqual(energy_data.import_history(source, destination), 1)
            self.assertEqual(energy_data.load_history(destination, "day")["2026-12-01"]["load"], 999)
            self.assertEqual(energy_data.load_history(destination, "day")["2026-12-02"]["load"], 200)
            self.assertEqual(energy_data.load_history(source, "day")["2026-12-01"]["load"], 100)
            with self.assertRaises(ValueError):
                energy_data.import_history(source, source)

    def test_invalid_source_does_not_change_destination(self):
        with tempfile.TemporaryDirectory(prefix="pvd-import-invalid-") as folder:
            source = pathlib.Path(folder) / "invalid.sqlite3"
            destination = pathlib.Path(folder) / "history.sqlite3"
            connection = sqlite3.connect(source)
            connection.close()
            energy_data.store_points(destination, "day", "load", {"2026-12-01": 999})
            with self.assertRaises(sqlite3.Error):
                energy_data.import_history(source, destination)
            self.assertEqual(energy_data.load_history(destination, "day")["2026-12-01"]["load"], 999)


class CurrentDayTests(unittest.TestCase):
    def test_connection_and_socket_timeouts_are_ten_seconds(self):
        with patch.object(rct_client, "AVAILABLE", True), patch.object(rct_client.socket, "create_connection") as create_connection:
            with rct_client.RctSession("192.0.2.1", 8899):
                create_connection.assert_called_once_with(("192.0.2.1", 8899), timeout=10)
                create_connection.return_value.settimeout.assert_called_once_with(10)
            create_connection.return_value.close.assert_called_once()

    def test_answer_timeout_is_ten_seconds(self):
        fake_socket = SimpleNamespace(sendall=lambda _payload: None)
        session = rct_client.RctSession("192.0.2.1", 8899)
        session.sock = fake_socket
        registry = SimpleNamespace(get_by_name=lambda _name: SimpleNamespace(object_id=42))
        commands = SimpleNamespace(READ="read")
        with patch.object(rct_client, "Command", commands, create=True), patch.object(rct_client, "REGISTRY", registry, create=True), patch.object(rct_client, "ReceiveFrame", lambda: None, create=True), patch.object(rct_client, "make_frame", return_value=b"request", create=True), patch.object(rct_client.time, "monotonic", return_value=100), patch.object(rct_client.select, "select", return_value=([], [], [])) as select_call:
            with self.assertRaises(TimeoutError):
                session.query_value("energy.e_load_day")
        select_call.assert_called_once_with([fake_socket], [], [], 10)

    def test_current_mode_does_not_import_history_after_failure(self):
        with patch.object(rct_client, "RctSession"), patch.object(rct_client, "ZoneInfo", return_value=timezone.utc), patch.object(rct_client, "read_current_day", side_effect=RuntimeError("Tageswechsel")), patch.object(rct_client, "query_history") as query_history, patch.object(rct_client, "store_points") as store_points:
            result = rct_client.synchronize({"host": "192.0.2.1"}, pathlib.Path("unused.sqlite3"), "current", lambda _message: None, threading.Event())
        query_history.assert_not_called()
        store_points.assert_not_called()
        self.assertIsNone(result["snapshot"])
        self.assertIn("Tageswechsel", result["errors"][0])

    def test_recent_mode_still_imports_history_after_current_failure(self):
        with patch.object(rct_client, "RctSession"), patch.object(rct_client, "ZoneInfo", return_value=timezone.utc), patch.object(rct_client, "read_current_day", side_effect=RuntimeError("Tageswechsel")), patch.object(rct_client, "query_history", return_value={}) as query_history, patch.object(rct_client, "store_points", return_value=0):
            result = rct_client.synchronize({"host": "192.0.2.1"}, pathlib.Path("unused.sqlite3"), "recent", lambda _message: None, threading.Event())
        self.assertEqual(query_history.call_count, len(rct_client.METRICS) * 2)
        self.assertIn("Tageswechsel", result["errors"][0])

    def test_current_counters_and_partial_pv(self):
        snapshot, errors = rct_client.read_current_day(FakeInverter(), timezone.utc)
        self.assertFalse(errors)
        self.assertEqual(snapshot["values"]["solar_a"] + snapshot["values"]["solar_b"], 3579)
        self.assertEqual(snapshot["values"]["grid_export"], 900)
        partial, errors = rct_client.read_current_day(FakeInverter("energy.e_dc_day[1]"), timezone.utc)
        self.assertTrue(errors)
        self.assertNotIn("solar_a", partial["values"])
        self.assertNotIn("solar_b", partial["values"])

    def test_day_change_does_not_mislabel_counters(self):
        class MidnightClock(datetime):
            calls = 0

            @classmethod
            def now(cls, tz=None):
                cls.calls += 1
                return cls(2026, 12, 10 + (cls.calls > 1), tzinfo=timezone.utc)

        with patch.object(rct_client, "datetime", MidnightClock):
            with self.assertRaisesRegex(RuntimeError, "Tageswechsel"):
                rct_client.read_current_day(FakeInverter(), timezone.utc)

    def test_logger_wall_time_does_not_shift_dates(self):
        class FakeLogger:
            def __init__(self):
                self.calls = 0

            def query_series(self, _name, _timestamp):
                self.calls += 1
                if self.calls > 1:
                    return (None, {})
                return (None, {datetime(2026, 12, 9, 23, 30, tzinfo=timezone.utc): 1234})

        result = rct_client.query_history(FakeLogger(), "logger.day_ea_log_ts", "day", datetime(2026, 12, 8), timezone(timedelta(hours=1)))
        self.assertEqual(result, {"2026-12-09": 1234})

    def test_read_request_reassembles_network_fragments(self):
        class FakeFrame:
            def __init__(self):
                self.parts = bytearray()
                self.id = 42
                self.command = "response"
                self.data = b""

            def consume(self, pending):
                count = len(pending)
                self.parts.extend(pending)
                if self.parts == b"ab":
                    self.data = b"value"
                return count

            def complete(self):
                return self.parts == b"ab"

        class FakeSocket:
            def __init__(self):
                self.fragments = [b"a", b"b"]
                self.sent = []

            def sendall(self, value):
                self.sent.append(value)

            def recv(self, _size):
                return self.fragments.pop(0)

        fake_socket = FakeSocket()
        session = rct_client.RctSession("127.0.0.1", 8899)
        session.sock = fake_socket
        commands = SimpleNamespace(READ="read", WRITE="write", is_response=lambda value: value == "response")
        registry = SimpleNamespace(get_by_name=lambda _name: SimpleNamespace(object_id=42, response_data_type="float"))
        frames = []

        def fake_make_frame(**kwargs):
            frames.append(kwargs)
            return b"request"

        with patch.object(rct_client, "Command", commands, create=True), patch.object(rct_client, "REGISTRY", registry, create=True), patch.object(rct_client, "ReceiveFrame", FakeFrame, create=True), patch.object(rct_client, "make_frame", fake_make_frame, create=True), patch.object(rct_client, "decode_value", lambda _data_type, data: 1234.5 if data == b"value" else None, create=True), patch.object(rct_client.select, "select", lambda *_args: ([fake_socket], [], [])):
            self.assertEqual(session.query_value("energy.e_dc_day[0]"), 1234.5)
        self.assertEqual(frames, [{"command": "read", "id": 42, "payload": b""}])
        self.assertEqual(fake_socket.sent, [b"request"])


class WindowTests(unittest.TestCase):
    def test_chart_draws_fractional_axis_labels(self):
        with tempfile.TemporaryDirectory(prefix="pvd-axis-test-") as folder:
            root = pathlib.Path(folder)
            database = root / "energy.sqlite3"
            energy_data.store_points(database, "day", "load", {date.today().isoformat(): 800})
            with patch.object(app, "DATABASE_FILE", database), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    window.update()
                    labels = [window.canvas.itemcget(item, "text") for item in window.canvas.find_all() if window.canvas.type(item) == "text"]
                    self.assertTrue(all(label in labels for label in ("0,00", "0,25", "0,50", "0,75", "1,00")))
                finally:
                    window.update_idletasks()
                    window._close()

    def test_auto_refresh_displays_scheduled_time(self):
        class FixedClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 14, 23, 55, tzinfo=tz)

        with tempfile.TemporaryDirectory(prefix="pvd-auto-time-test-") as folder:
            root = pathlib.Path(folder)
            with patch.object(app, "DATABASE_FILE", root / "energy.sqlite3"), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    window.settings["host"] = "192.0.2.1"
                    with patch.object(app, "datetime", FixedClock):
                        window._schedule_auto_refresh()
                    window.geometry("760x720")
                    window.update()
                    self.assertIsNotNone(window.auto_refresh_timer)
                    self.assertEqual(window.auto_status_label.cget("text"), "Nächste Abfrage 00:05")
                    self.assertTrue(window.refresh_button.winfo_ismapped())
                    self.assertGreaterEqual(window.auto_status_label.winfo_width(), window.auto_status_label.winfo_reqwidth())
                    self.assertTrue(window.status_label.winfo_ismapped())
                    self.assertTrue(window.auto_refresh_compact)
                    window.geometry("1180x800")
                    window.update()
                    self.assertFalse(window.auto_refresh_compact)
                    self.assertTrue(window.refresh_button.winfo_ismapped())
                    self.assertGreaterEqual(window.auto_status_label.winfo_width(), window.auto_status_label.winfo_reqwidth())
                    window.auto_refresh_var.set(False)
                    window._auto_refresh_changed()
                    self.assertIsNone(window.auto_refresh_timer)
                    self.assertEqual(window.auto_status_label.cget("text"), "deaktiviert")
                finally:
                    window.update_idletasks()
                    window._close()

    def test_auto_refresh_starts_current_mode_after_ten_minutes(self):
        with tempfile.TemporaryDirectory(prefix="pvd-auto-refresh-test-") as folder:
            root = pathlib.Path(folder)
            with patch.object(app, "DATABASE_FILE", root / "energy.sqlite3"), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    calls = []
                    window.settings["host"] = "192.0.2.1"
                    window._start_sync = lambda mode, interactive=True: calls.append((mode, interactive))
                    window._auto_refresh_tick()
                    self.assertEqual(app.AUTO_REFRESH_INTERVAL_MS, 600000)
                    self.assertEqual(calls, [("current", False)])
                finally:
                    window.update_idletasks()
                    window._close()

    def test_year_economics_uses_saved_prices_and_total(self):
        with tempfile.TemporaryDirectory(prefix="pvd-economics-test-") as folder:
            root = pathlib.Path(folder)
            database = root / "energy.sqlite3"
            year = date.today().year
            for metric, value in (("solar_a", 1000), ("solar_b", 1000), ("grid_export", -500)):
                energy_data.store_points(database, "month", metric, {f"{year}-01": value})
            with patch.object(app, "DATABASE_FILE", database), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    window.settings["yearly_prices"] = {str(year): {"electricity_price_ct": 30.0, "feed_in_tariff_ct": 8.0}}
                    window._set_resolution("year")
                    window.update()
                    self.assertEqual(window.economics_values["electricity"].cget("text"), "30,00 ct/kWh")
                    self.assertEqual(window.economics_values["feed_in"].cget("text"), "8,00 ct/kWh")
                    self.assertEqual(window.economics_values["annual"].cget("text"), "0,49 €")
                    self.assertEqual(window.economics_total.cget("text"), "Gesamte Einsparung\n0,49 €")
                    self.assertEqual(window.economics_frame.winfo_ismapped(), 1)
                finally:
                    window.update_idletasks()
                    window._close()

    def test_grid_export_is_positive_in_cards_and_charts(self):
        with tempfile.TemporaryDirectory(prefix="pvd-export-test-") as folder:
            root = pathlib.Path(folder)
            database = root / "energy.sqlite3"
            energy_data.store_points(database, "day", "grid_export", {"2024-01-15": -1200, "2024-01-16": 500})
            energy_data.store_points(database, "month", "grid_export", {"2024-01": -12000, "2024-02": 3000})
            with patch.object(app, "DATABASE_FILE", database), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    window.update()
                    window.selected = date(2024, 1, 15)
                    window._render()
                    self.assertEqual(window.card_values["grid_export"].cget("text"), "1,20 kWh")
                    self.assertIn(("2024-01-15", "Einspeisung", 1200), [bar[4:] for bar in window.bar_regions])
                    self.assertIn(("2024-01-16", "Einspeisung", 500), [bar[4:] for bar in window.bar_regions])
                    export_bar = next(bar for bar in window.bar_regions if bar[4] == "2024-01-15" and bar[5] == "Einspeisung")
                    window._chart_motion(SimpleNamespace(x=(export_bar[0] + export_bar[2]) / 2, y=(export_bar[1] + export_bar[3]) / 2))
                    self.assertIn("1,20 kWh", window.chart_detail.cget("text"))
                    self.assertIsNone(window._value({}, "2024-01-15", "grid_export"))
                    self.assertEqual(window._value({"period": {"grid_export": 0, "load": -500}}, "period", "grid_export"), 0)
                    self.assertEqual(window._value({"period": {"load": -500}}, "period", "load"), -500)
                    window._set_resolution("month")
                    self.assertEqual(window.card_values["grid_export"].cget("text"), "12,00 kWh")
                    self.assertIn(("2024-01", "Einspeisung", 12000), [bar[4:] for bar in window.bar_regions])
                    window._set_resolution("year")
                    self.assertEqual(window.card_values["grid_export"].cget("text"), "15,00 kWh")
                    self.assertIn(("2024", "Einspeisung", 15000), [bar[4:] for bar in window.bar_regions])
                    self.assertEqual(energy_data.load_history(database, "day")["2024-01-15"]["grid_export"], -1200)
                    self.assertEqual(energy_data.load_history(database, "month")["2024-01"]["grid_export"], -12000)
                finally:
                    window.update_idletasks()
                    window._close()

    def test_license_dialog_shows_program_version(self):
        with tempfile.TemporaryDirectory(prefix="pvd-version-test-") as folder:
            root = pathlib.Path(folder)
            with patch.object(app, "DATABASE_FILE", root / "energy.sqlite3"), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    with patch.object(app.messagebox, "showinfo") as showinfo:
                        window._show_license()
                    self.assertEqual(app.APP_VERSION, "2.2.1")
                    self.assertIn(f"PV Dashboard {app.APP_VERSION}", showinfo.call_args.args[1])
                finally:
                    window.update_idletasks()
                    window._close()

    def test_enter_date_and_today_button(self):
        with tempfile.TemporaryDirectory(prefix="pvd-date-test-") as folder:
            root = pathlib.Path(folder)
            with patch.object(app, "DATABASE_FILE", root / "energy.sqlite3"), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    window.geometry("760x650")
                    window.update()
                    self.assertEqual(window.date_entry.winfo_height(), window.today_button.winfo_height())
                    window.date_entry.focus_force()
                    window.update()
                    window.date_var.set("15.05.2024")
                    window.date_entry.event_generate("<Return>")
                    window.update()
                    self.assertEqual(window.selected, date(2024, 5, 15))
                    self.assertEqual(window.date_var.get(), "15.05.2024")
                    window.date_var.set("32.01.2024")
                    window.date_entry.event_generate("<Return>")
                    window.update()
                    self.assertEqual(window.selected, date(2024, 5, 15))
                    self.assertIn("gültiges Datum", window.status_label.cget("text"))
                    for resolution in ("day", "month", "year"):
                        window._set_resolution(resolution)
                        window.today_button.invoke()
                        self.assertEqual(window.selected, date.today())
                        self.assertEqual(window.date_var.get(), date.today().strftime("%d.%m.%Y"))
                        self.assertEqual(window.resolution, resolution)
                finally:
                    window.update_idletasks()
                    window._close()

    def test_window_renders_days_months_and_years(self):
        with tempfile.TemporaryDirectory(prefix="pvd-window-test-") as folder:
            root = pathlib.Path(folder)
            database = root / "energy.sqlite3"
            today = date.today()
            yesterday = today - timedelta(days=1)
            energy_data.store_points(database, "day", "load", {today.isoformat(): 12345, yesterday.isoformat(): 23456})
            energy_data.store_points(database, "month", "load", {today.strftime("%Y-%m"): 56789})
            with patch.object(app, "DATABASE_FILE", database), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", False):
                window = app.Dashboard()
                try:
                    window.geometry("760x650")
                    window.update()
                    self.assertEqual(window.card_values["load"].cget("text"), "12,35 kWh")
                    self.assertTrue(window.economics_frame.winfo_ismapped())
                    self.assertIn(str(today.year), window.economics_title.cget("text"))
                    day_labels = [window.canvas.itemcget(item, "text") for item in window.canvas.find_all() if window.canvas.type(item) == "text"]
                    self.assertTrue(all(label in day_labels for label in app.WEEKDAYS))
                    window._move_period(-1)
                    self.assertEqual(window.card_values["load"].cget("text"), "23,46 kWh")
                    window._set_resolution("month")
                    window.update()
                    self.assertTrue(window.economics_frame.winfo_ismapped())
                    self.assertIn(str(today.year), window.economics_title.cget("text"))
                    month_labels = [window.canvas.itemcget(item, "text") for item in window.canvas.find_all() if window.canvas.type(item) == "text"]
                    self.assertTrue(all(label in month_labels for label in app.MONTHS))
                    self.assertTrue(all(label in month_labels for label in ("0", "20", "40", "60", "80")))
                    self.assertEqual(window.card_values["load"].cget("text"), "56,79 kWh")
                    window.date_var.set("15.05.2024")
                    window._go_to_date()
                    window._set_resolution("month")
                    self.assertEqual(window.selected, date(2024, 5, 15))
                    self.assertEqual(window.date_var.get(), "15.05.2024")
                    window._set_resolution("year")
                    self.assertEqual(window.selected, date(2024, 5, 15))
                    self.assertEqual(window.date_var.get(), "15.05.2024")
                    window.update()
                    year_labels = [window.canvas.itemcget(item, "text") for item in window.canvas.find_all() if window.canvas.type(item) == "text"]
                    self.assertIn("2024", year_labels)
                    self.assertIn("Jährliche Energiewerte", window.chart_title.cget("text"))
                    self.assertEqual(window.card_values["load"].cget("text"), "-- kWh")
                    self.assertFalse(window.busy)
                    self.assertTrue(window.status_label.winfo_ismapped())
                    self.assertGreaterEqual(window.canvas.winfo_height(), 80)
                    self.assertLessEqual(window.status_label.winfo_rooty() + window.status_label.winfo_height(), window.winfo_rooty() + window.winfo_height())
                    window._set_resolution("day")
                    window.date_var.set("01.01.2024")
                    window._go_to_date()
                    self.assertEqual(window.selected, date(2024, 1, 1))
                    window.date_var.set("32.01.2024")
                    window._go_to_date()
                    self.assertEqual(window.selected, date(2024, 1, 1))
                    window.selected = today
                    window._render()
                    window.settings.update(host="192.0.2.80", port=8899)
                    window.snapshot_host = ("192.0.2.80", 8899)
                    window.snapshot = {"period": today.isoformat(), "values": {"load": 12345}, "observed_at": datetime.now().astimezone().isoformat()}
                    window._render()
                    window.update()
                    period_label = window.card_periods["load"]
                    label_font = tkinter.font.Font(font=period_label.cget("font"))
                    self.assertIn("\nZwischenstand", period_label.cget("text"))
                    self.assertLessEqual(max(label_font.measure(line) for line in period_label.cget("text").splitlines()), period_label.winfo_width())
                finally:
                    window.update_idletasks()
                    window._close()

    def test_synchronization_runs_off_ui_thread_and_shows_snapshot(self):
        with tempfile.TemporaryDirectory(prefix="pvd-worker-test-") as folder:
            root = pathlib.Path(folder)
            started = threading.Event()
            release = threading.Event()
            workers = []
            thread_class = threading.Thread
            snapshot = {"period": date.today().isoformat(), "values": {"solar_a": 1234, "solar_b": 2345}, "observed_at": datetime.now().astimezone().isoformat()}

            def create_thread(*args, **kwargs):
                thread = thread_class(*args, **kwargs)
                workers.append(thread)
                return thread

            def fake_sync(_settings, _database, _mode, _report, _stop, on_snapshot):
                on_snapshot(snapshot)
                started.set()
                if not release.wait(5):
                    raise TimeoutError("test synchronization timed out")
                return {"snapshot": snapshot, "count": 0, "errors": [], "cancelled": False}

            with patch.object(app, "DATABASE_FILE", root / "energy.sqlite3"), patch.object(app, "SETTINGS_FILE", root / "settings.json"), patch.object(rct_client, "AVAILABLE", True), patch.object(rct_client, "synchronize", fake_sync), patch.object(app.threading, "Thread", side_effect=create_thread):
                window = app.Dashboard()
                try:
                    window.host_var.set("192.0.2.80")
                    window._start_sync("recent", interactive=False)
                    self.assertTrue(started.wait(5))
                    self.assertTrue(window.busy)
                    window._drain_messages()
                    self.assertEqual(window.card_values["solar"].cget("text"), "3,58 kWh")
                    self.assertIn("Zwischenstand", window.card_periods["solar"].cget("text"))
                    window._set_resolution("month")
                    self.assertEqual(window.resolution, "month")
                    release.set()
                    workers[0].join(timeout=5)
                    self.assertFalse(workers[0].is_alive())
                    window._drain_messages()
                    self.assertFalse(window.busy)
                finally:
                    release.set()
                    if workers:
                        workers[0].join(timeout=5)
                    window._set_busy(False)
                    window.update_idletasks()
                    window._close()


if __name__ == "__main__":
    unittest.main()