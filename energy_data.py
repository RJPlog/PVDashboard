from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def open_database(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=15)
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS energy_history (
                resolution TEXT NOT NULL,
                period TEXT NOT NULL,
                metric TEXT NOT NULL,
                value_wh REAL NOT NULL,
                PRIMARY KEY (resolution, period, metric)
            )"""
        )
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def load_history(path: Path, resolution: str) -> dict[str, dict[str, float]]:
    if resolution not in {"day", "month"}:
        raise ValueError("Invalid resolution")
    with open_database(path) as connection:
        rows = connection.execute(
            "SELECT period, metric, value_wh FROM energy_history WHERE resolution = ? ORDER BY period",
            (resolution,),
        ).fetchall()
    history: dict[str, dict[str, float]] = {}
    for period, metric, value in rows:
        history.setdefault(period, {})[metric] = value
    return history


def store_points(path: Path, resolution: str, metric: str, points: dict[str, float]) -> int:
    if not points:
        return 0
    with open_database(path) as connection:
        connection.executemany(
            """INSERT INTO energy_history (resolution, period, metric, value_wh)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(resolution, period, metric)
               DO UPDATE SET value_wh = excluded.value_wh""",
            [(resolution, period, metric, value) for period, value in points.items()],
        )
    return len(points)


def import_history(source: Path, destination: Path) -> int:
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if source == destination:
        raise ValueError("Die Quelldatenbank ist bereits die Datenbank dieser Anwendung")
    connection = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=15)
    try:
        rows = connection.execute(
            "SELECT resolution, period, metric, value_wh FROM energy_history "
            "WHERE resolution IN ('day', 'month')"
        ).fetchall()
    finally:
        connection.close()
    with open_database(destination) as target:
        before = target.total_changes
        target.executemany(
            "INSERT OR IGNORE INTO energy_history (resolution, period, metric, value_wh) VALUES (?, ?, ?, ?)",
            rows,
        )
        return target.total_changes - before