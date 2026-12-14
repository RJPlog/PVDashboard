from __future__ import annotations

import math
import select
import socket
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from energy_data import store_points


NETWORK_TIMEOUT_SECONDS = 10

# Loggerreihen und Tageszähler verwenden dieselben internen Messgrößen (in Wh).
METRICS = {
    "load": {"label": "Hausverbrauch", "day": "logger.day_eload_log_ts", "month": "logger.month_eload_log_ts", "current_day": "energy.e_load_day"},
    "solar_a": {"label": "PV String A", "day": "logger.day_ea_log_ts", "month": "logger.month_ea_log_ts", "current_day": "energy.e_dc_day[0]"},
    "solar_b": {"label": "PV String B", "day": "logger.day_eb_log_ts", "month": "logger.month_eb_log_ts", "current_day": "energy.e_dc_day[1]"},
    "grid_import": {"label": "Netzbezug", "day": "logger.day_egrid_load_log_ts", "month": "logger.month_egrid_load_log_ts", "current_day": "energy.e_grid_load_day"},
    "grid_export": {"label": "Einspeisung", "day": "logger.day_egrid_feed_log_ts", "month": "logger.month_egrid_feed_log_ts", "current_day": "energy.e_grid_feed_day"},
}

try:
    from rctclient.exceptions import FrameCRCMismatch, FrameLengthExceeded, InvalidCommand
    from rctclient.frame import ReceiveFrame, make_frame
    from rctclient.registry import REGISTRY
    from rctclient.types import Command, DataType
    from rctclient.utils import decode_value, encode_value
    AVAILABLE = True
except ImportError:
    AVAILABLE = False


class RctSession:
    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock: socket.socket | None = None

    def __enter__(self) -> "RctSession":
        if not AVAILABLE:
            raise RuntimeError("Das Paket rctclient ist nicht installiert. Bitte install.bat ausführen.")
        self.sock = socket.create_connection((self.host, self.port), timeout=NETWORK_TIMEOUT_SECONDS)
        self.sock.settimeout(NETWORK_TIMEOUT_SECONDS)
        return self

    def __exit__(self, *_args) -> None:
        if self.sock is not None:
            self.sock.close()

    def query_value(self, name: str):
        return self._query(name, Command.READ)

    def query_series(self, name: str, timestamp: int):
        # Der Logger erwartet den Abfragezeitpunkt als WRITE-Nutzlast, nicht als Konfigurationsänderung.
        return self._query(name, Command.WRITE, encode_value(DataType.INT32, timestamp))

    def _query(self, name: str, command, payload: bytes = b""):
        if self.sock is None:
            raise RuntimeError("Keine Verbindung zum Wechselrichter")
        info = REGISTRY.get_by_name(name)
        self.sock.sendall(make_frame(command=command, id=info.object_id, payload=payload))
        # TCP kann Antworten auf mehrere Pakete verteilen; Frames schrittweise zusammensetzen.
        pending = bytearray()
        frame = ReceiveFrame()
        deadline = time.monotonic() + NETWORK_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.sock], [], [], max(0, deadline - time.monotonic()))
            if not ready:
                break
            data = self.sock.recv(8192)
            if not data:
                raise ConnectionError("Der Wechselrichter hat die Verbindung geschlossen")
            pending.extend(data)
            while pending:
                try:
                    consumed = frame.consume(pending)
                except (FrameCRCMismatch, FrameLengthExceeded, InvalidCommand) as error:
                    # Fehlerhafte Daten verwerfen und ab dem nächsten möglichen Frame fortfahren.
                    del pending[:max(getattr(error, "consumed_bytes", 0), 1)]
                    frame = ReceiveFrame()
                    continue
                if consumed:
                    del pending[:consumed]
                if not frame.complete():
                    break
                if frame.id != info.object_id or not Command.is_response(frame.command):
                    frame = ReceiveFrame()
                    continue
                return decode_value(info.response_data_type, frame.data)
        raise TimeoutError(f"Keine vollständige Antwort für {name}")


def read_current_day(session: RctSession, device_timezone: ZoneInfo) -> tuple[dict, list[str]]:
    day = datetime.now(device_timezone).date()
    values = {}
    errors = []
    for metric, definition in METRICS.items():
        try:
            value = float(session.query_value(definition["current_day"]))
            if not math.isfinite(value) or (metric != "grid_export" and value < 0):
                raise ValueError("Ungültiger Zählerstand")
            values[metric] = abs(value) if metric == "grid_export" else value
        except Exception as error:
            errors.append(f"{definition['label']} heute: {error}")
    # Ein einzelner PV-String darf nicht als vollständiger Tagesertrag erscheinen.
    if ("solar_a" in values) != ("solar_b" in values):
        values.pop("solar_a", None)
        values.pop("solar_b", None)
        errors.append("PV heute: Mindestens ein String konnte nicht gelesen werden")
    observed_at = datetime.now(device_timezone)
    if observed_at.date() != day:
        raise RuntimeError("Tageswechsel während der Abfrage; bitte erneut aktualisieren")
    return {"period": day.isoformat(), "values": values, "observed_at": observed_at.isoformat(timespec="seconds")}, errors


def query_history(session: RctSession, name: str, resolution: str, cutoff: datetime, device_timezone: ZoneInfo) -> dict[str, float]:
    cursor = datetime.now(device_timezone).replace(tzinfo=None)
    points = {}
    # Der Logger liefert ältere Einträge; der Cursor wandert blockweise rückwärts.
    for _ in range(20000):
        if cursor <= cutoff:
            break
        timestamp = int(cursor.replace(tzinfo=timezone.utc).timestamp())
        result = session.query_series(name, timestamp)
        if not isinstance(result, tuple) or len(result) != 2 or not result[1]:
            break
        oldest = None
        for sample_time, value in result[1].items():
            # Loggerzeiten sind Geräte-Wanduhrzeiten und dürfen nicht aus UTC umgerechnet werden.
            sample_time = sample_time.replace(tzinfo=device_timezone).replace(tzinfo=None)
            if oldest is None or sample_time < oldest:
                oldest = sample_time
            if sample_time >= cutoff:
                period = sample_time.strftime("%Y-%m-%d" if resolution == "day" else "%Y-%m")
                points[period] = float(value)
        if oldest is None or oldest >= cursor:
            break
        cursor = oldest - timedelta(seconds=1)
    return points


def synchronize(settings: dict, database_path, mode: str, report, stop_event, on_snapshot=None) -> dict:
    if mode not in {"current", "recent", "history"}:
        raise ValueError("Ungültiger Aktualisierungsmodus")
    host = settings.get("host", "").strip()
    if not host:
        raise ValueError("Bitte zuerst die IP-Adresse des Wechselrichters eintragen.")
    device_timezone = ZoneInfo(settings.get("timezone", "Europe/Berlin"))
    now = datetime.now(device_timezone)
    month_index = now.year * 12 + now.month - 1 - 24
    year, month = divmod(month_index, 12)
    work = [
        ("day", datetime(2000, 1, 1) if mode == "history" else (now - timedelta(days=30)).replace(tzinfo=None)),
        ("month", datetime(2000, 1, 1) if mode == "history" else datetime(year, month + 1, 1)),
    ]
    errors = []
    snapshot = None
    count = 0
    report("Verbindung zum Wechselrichter wird aufgebaut ...")
    with RctSession(host, int(settings.get("port", 8899))) as session:
        report("Aktuelle Tageswerte werden gelesen ...")
        try:
            snapshot, current_errors = read_current_day(session, device_timezone)
            errors.extend(current_errors)
            # Zwischenstände sofort melden, bevor gegebenenfalls die Historie geladen wird.
            if on_snapshot is not None and snapshot["values"]:
                on_snapshot(snapshot)
        except Exception as error:
            errors.append(f"Aktuelle Tageswerte: {error}")
        if mode == "current":
            return {"snapshot": snapshot, "count": 0, "errors": errors, "cancelled": False}
        for resolution, cutoff in work:
            for metric, definition in METRICS.items():
                if stop_event.is_set():
                    return {"snapshot": snapshot, "count": count, "errors": errors, "cancelled": True}
                report(f"{'Tage' if resolution == 'day' else 'Monate'}: {definition['label']}")
                try:
                    points = query_history(session, definition[resolution], resolution, cutoff, device_timezone)
                    count += store_points(database_path, resolution, metric, points)
                except Exception as error:
                    errors.append(f"{definition['label']} ({resolution}): {error}")
    return {"snapshot": snapshot, "count": count, "errors": errors, "cancelled": False}