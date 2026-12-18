"""Extend the external replay with point-in-time changes in station inventory."""

from __future__ import annotations

import sqlite3
from collections import deque
from pathlib import Path

from .analytics import MAX_GAP_SECONDS
from .study import load_period


LAGS = (15, 30, 60)
TOLERANCE = 3 * 60


def _readings(db: sqlite3.Connection, frames: dict[int, dict]):
    # prepare_mart carries one earlier snapshot across each block boundary.
    # Use its validated stock, including zero, without creating decision rows.
    prelude = {}
    for ts, station, bikes in db.execute("""
        SELECT t.observed_at, m.station_id, m.bikes
        FROM analysis_times AS t
        LEFT JOIN decision_times AS d USING (observed_at)
        LEFT JOIN station_mart AS m USING (observed_at)
        WHERE d.observed_at IS NULL
    """):
        stock = prelude.setdefault(ts, {})
        if bikes is not None:
            stock[station] = bikes
    for ts in sorted(frames.keys() | prelude.keys()):
        if ts in prelude:
            yield ts, prelude[ts], ()
        else:
            yield ts, dict(frames[ts]["availability"]), frames[ts]["candidates"]


def _add_changes(readings):
    """Every change is earlier stock minus current stock; replenishment is negative."""
    history = deque()
    last_seen = {}
    since = {}
    for ts, stock, candidates in readings:
        while history and ts - history[0][0] > max(LAGS) * 60 + TOLERANCE:
            history.popleft()
        for station in stock:
            if station not in last_seen or ts - last_seen[station] > MAX_GAP_SECONDS:
                since[station] = ts
            last_seen[station] = ts

        previous_ts, previous = history[-1] if history else (ts, {})
        elapsed = ts - previous_ts
        targets = {}
        for minutes in LAGS:
            target = ts - minutes * 60
            at, values = min(history, key=lambda pair: abs(pair[0] - target), default=(ts, {}))
            targets[f"drop{minutes}"] = at, values if abs(at - target) <= TOLERANCE else {}

        for candidate in candidates:
            station, now = candidate["id"], candidate["bikes"]
            valid = 0 < elapsed <= MAX_GAP_SECONDS and station in previous
            candidate["delta"] = previous[station] - now if valid else None
            candidate["elapsed"] = elapsed if valid else None
            for name, (at, values) in targets.items():
                candidate[name] = values[station] - now if at >= since[station] and station in values else None
        history.append((ts, stock))


def _enrich(db, frames):
    _add_changes(_readings(db, frames))


def load_history(db_path: str | Path, *, max_bikes: int | None = None) -> tuple[dict, list[dict]]:
    """Read the study with signed delta, elapsed seconds, and drop15/30/60 per candidate.

    Optional max_bikes limits current candidates only. Missing or stale earlier
    stock is unknown, never imputed as zero. No future observation is a feature.
    """
    if max_bikes is not None and (type(max_bikes) is not int or max_bikes < 1):
        raise ValueError("max_bikes должен быть положительным целым числом.")
    return load_period(Path(db_path), external=True, enrich=_enrich, max_bikes=max_bikes)
