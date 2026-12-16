from __future__ import annotations

import math
from datetime import date, timedelta


PRICE_TYPES = {"electricity": "Strompreis", "feed_in": "Einspeisevergütung"}


def price_periods(settings: dict) -> list[dict]:
    if "price_periods" in settings:
        return [period.copy() for period in settings["price_periods"]]
    periods = []
    for year, values in settings.get("yearly_prices", {}).items():
        for kind, field in (("electricity", "electricity_price_ct"), ("feed_in", "feed_in_tariff_ct")):
            if values.get(field) is not None:
                periods.append({"start": f"{year}-01-01", "end": f"{year}-12-31", "kind": kind, "price": values[field]})
    return periods


def validate_periods(periods: list[dict]) -> None:
    parsed = []
    for period in periods:
        try:
            start = date.fromisoformat(period["start"])
            end = date.fromisoformat(period["end"]) if period.get("end") else date.max
            price = float(period["price"])
            kind = period["kind"]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Bitte gültige Datumsangaben und einen gültigen Preis eingeben.") from error
        if end < start or kind not in PRICE_TYPES or not math.isfinite(price) or price < 0:
            raise ValueError("Bitte einen gültigen Zeitraum und einen nicht negativen Preis eingeben.")
        if any(other_kind == kind and start <= other_end and other_start <= end for other_start, other_end, other_kind in parsed):
            raise ValueError(f"Zeiträume für {PRICE_TYPES[kind]} dürfen sich nicht überschneiden.")
        parsed.append((start, end, kind))


def calculate(daily: dict, periods: list[dict], start: date, end: date) -> dict:
    validate_periods(periods)
    ranges = [(date.fromisoformat(item["start"]), date.fromisoformat(item["end"]) if item.get("end") else date.max, item["kind"], float(item["price"])) for item in periods]
    missing = {"electricity": [], "feed_in": [], "solar_a": [], "solar_b": [], "grid_export": []}
    avoided = revenue = 0.0
    avoided_days = revenue_days = 0
    day = start
    while day <= end:
        values = daily.get(day.isoformat(), {})
        prices = {kind: price for first, last, kind, price in ranges if first <= day <= last}
        solar_parts = [values.get("solar_a"), values.get("solar_b")]
        solar = sum(solar_parts) if all(value is not None for value in solar_parts) else None
        exported = values.get("grid_export")
        for key in ("electricity", "feed_in"):
            if key not in prices:
                missing[key].append(day)
        for key in ("solar_a", "solar_b"):
            if values.get(key) is None:
                missing[key].append(day)
        if exported is None:
            missing["grid_export"].append(day)
        if solar is not None and exported is not None and "electricity" in prices:
            avoided += max(0.0, solar - abs(exported)) * prices["electricity"] / 100000
            avoided_days += 1
        if exported is not None and "feed_in" in prices:
            revenue += abs(exported) * prices["feed_in"] / 100000
            revenue_days += 1
        day += timedelta(days=1)
    return {"avoided": avoided, "revenue": revenue, "avoided_days": avoided_days, "revenue_days": revenue_days, "missing": missing}


def date_ranges(days: list[date]) -> list[tuple[date, date]]:
    ranges = []
    for day in days:
        if ranges and day == ranges[-1][1] + timedelta(days=1):
            ranges[-1] = (ranges[-1][0], day)
        else:
            ranges.append((day, day))
    return ranges