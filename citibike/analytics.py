"""Prepare the SQLite station mart used by the replays and export observations to CSV."""

from __future__ import annotations

import argparse
import csv
import math
import sqlite3
import tempfile
from contextlib import closing
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent.parent
NYC = ZoneInfo("America/New_York")
BBOX = (40.700, -74.020, 40.740, -73.970)
RADIUS_METERS = 500
HORIZON_SECONDS = 30 * 60
MAX_GAP_SECONDS = 25 * 60
STALE_SECONDS = 45 * 60
CLOCK_SKEW_SECONDS = 2 * 60


def open_database(path: Path) -> sqlite3.Connection:
    """Keep the archive read-only and the temporary analysis tables in memory."""
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA temp_store = MEMORY")
    return connection


def snapshot_times(db: sqlite3.Connection) -> list[int]:
    rows = db.execute("SELECT DISTINCT observed_at FROM snapshots ORDER BY observed_at")
    return [row["observed_at"] for row in rows]


def utc_iso(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def local_date(timestamp: int) -> date:
    return datetime.fromtimestamp(timestamp, NYC).date()


def local_midnight(day: date) -> int:
    return int(datetime.combine(day, time.min, tzinfo=NYC).timestamp())


def complete_dates(observed_times: list[int]) -> list[date]:
    """Find local days with observations near both edges and 75% gap coverage."""
    dates: dict[date, list[int]] = defaultdict(list)
    for timestamp in observed_times:
        dates[local_date(timestamp)].append(timestamp)

    complete = []
    for day, samples in sorted(dates.items()):
        start = local_midnight(day)
        end = local_midnight(day + timedelta(days=1))
        covered = sum(
            later - earlier
            for earlier, later in zip(samples, samples[1:])
            if later - earlier <= MAX_GAP_SECONDS
        )
        if (
            samples[0] - start <= MAX_GAP_SECONDS
            and end - samples[-1] <= MAX_GAP_SECONDS
            and covered >= 0.75 * (end - start)
        ):
            complete.append(day)

    return complete


def holdout_dates(observed_times: list[int], limit: int) -> list[date]:
    """Use the last consecutive eligible calendar days in New York time."""
    complete = complete_dates(observed_times)
    if not complete:
        raise ValueError("No complete local day. Collect more GBFS snapshots or load the archive.")
    selected = [complete[-1]]
    for day in reversed(complete[:-1]):
        if len(selected) == limit or day + timedelta(days=1) != selected[-1]:
            break
        selected.append(day)
    return list(reversed(selected))


def replay_times(samples: list[int]) -> list[tuple[int, int]]:
    """Allow an evaluation only when the feed covers its full outcome window."""
    result = []
    for index, timestamp in enumerate(samples):
        end_index = bisect_left(samples, timestamp + HORIZON_SECONDS, lo=index + 1)
        if end_index == len(samples):
            break
        window = samples[index : end_index + 1]
        if all(later - earlier <= MAX_GAP_SECONDS for earlier, later in zip(window, window[1:])):
            result.append((timestamp, samples[end_index]))
    return result


def distance_m(a: sqlite3.Row, b: sqlite3.Row) -> float:
    lat_a, lat_b = math.radians(a["lat"]), math.radians(b["lat"])
    delta_lat = lat_b - lat_a
    delta_lon = math.radians(b["lon"] - a["lon"])
    component = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat_a) * math.cos(lat_b) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(min(1.0, math.sqrt(component)))


def prepare_mart(
    db: sqlite3.Connection,
    observed_times: list[int],
    selected: list[date],
    *,
    bbox: tuple[float, float, float, float] = BBOX,
    include_censored: bool = False,
) -> tuple[list[dict], list[int], list[tuple[int, int | None]]]:
    start = local_midnight(selected[0])
    stop = local_midnight(selected[-1] + timedelta(days=1))
    first = bisect_left(observed_times, start)
    last = bisect_left(observed_times, stop)
    selected_days = set(selected)
    indices = [index for index in range(first, last) if local_date(observed_times[index]) in selected_days]
    holdout = [observed_times[index] for index in indices]
    # Keep one past reading at the start of each admitted date block for lagged features.
    # Observations from excluded days are never decision frames or future outcomes.
    history = set(indices)
    history.update(index - 1 for index in indices if index > 0)
    timeline = [observed_times[index] for index in sorted(history)]
    verified_windows = dict(replay_times(holdout))
    decisions = (
        [(timestamp, verified_windows.get(timestamp)) for timestamp in holdout]
        if include_censored else list(verified_windows.items())
    )
    if not decisions:
        raise ValueError("The chosen dates have no decision with a fully observed 30-minute feed window.")

    stations = db.execute(
        """
        SELECT station_id, name, lat, lon FROM stations
        WHERE lat BETWEEN -90 AND 90 AND lon BETWEEN -180 AND 180
        ORDER BY station_id
        """
    ).fetchall()
    south, west, north, east = bbox
    focus = [s for s in stations if south <= s["lat"] <= north and west <= s["lon"] <= east]
    if not focus:
        raise ValueError(f"No geocoded stations in the study area {bbox}.")
    neighbors = [
        (a["station_id"], b["station_id"])
        for a in focus
        for b in stations
        if a["station_id"] != b["station_id"] and distance_m(a, b) <= RADIUS_METERS
    ]
    context = {s["station_id"] for s in focus} | {neighbor_id for _, neighbor_id in neighbors}

    db.executescript(
        """
        CREATE TEMP TABLE analysis_times (observed_at INTEGER PRIMARY KEY);
        CREATE TEMP TABLE decision_times (observed_at INTEGER PRIMARY KEY, replay_through INTEGER);
        CREATE TEMP TABLE focus_stations (station_id TEXT PRIMARY KEY);
        CREATE TEMP TABLE context_stations (station_id TEXT PRIMARY KEY);
        CREATE TEMP TABLE neighbors (
            station_id TEXT, neighbor_id TEXT, PRIMARY KEY (station_id, neighbor_id)
        );
        CREATE TEMP TABLE run_settings (
            horizon_seconds INTEGER, max_gap_seconds INTEGER, stale_seconds INTEGER,
            clock_skew_seconds INTEGER
        );
        """
    )
    db.executemany("INSERT INTO analysis_times VALUES (?)", ((t,) for t in timeline))
    db.executemany("INSERT INTO decision_times VALUES (?, ?)", decisions)
    db.executemany("INSERT INTO focus_stations VALUES (?)", ((s["station_id"],) for s in focus))
    db.executemany("INSERT INTO context_stations VALUES (?)", ((station_id,) for station_id in context))
    db.executemany("INSERT INTO neighbors VALUES (?, ?)", neighbors)
    db.execute(
        "INSERT INTO run_settings VALUES (?, ?, ?, ?)",
        (HORIZON_SECONDS, MAX_GAP_SECONDS, STALE_SECONDS, CLOCK_SKEW_SECONDS),
    )
    db.executescript((ROOT / "sql" / "station_mart.sql").read_text(encoding="utf-8"))
    return [
        {"id": s["station_id"], "name": s["name"], "lat": s["lat"], "lon": s["lon"]}
        for s in focus
    ], holdout, decisions


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def export_mart(db: sqlite3.Connection, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        rows = db.execute(
            """
            SELECT m.*, CASE WHEN d.observed_at IS NOT NULL THEN 1 ELSE 0 END AS decision
            FROM station_mart AS m LEFT JOIN decision_times AS d USING (observed_at)
            ORDER BY m.observed_at, m.station_id
            """
        )
        writer = csv.writer(handle)
        writer.writerow([column[0] for column in rows.description])
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "citibike.sqlite")
    parser.add_argument("--holdout-days", type=int, default=4, help="Maximum consecutive complete local days.")
    parser.add_argument("--mart-csv", type=Path, required=True, help="Destination for the station mart.")
    args = parser.parse_args()
    if args.holdout_days < 1:
        parser.error("--holdout-days must be positive")
    if args.mart_csv.resolve() == args.db.resolve():
        parser.error("Choose a CSV destination other than the source database.")
    try:
        with closing(open_database(args.db)) as db:
            times = snapshot_times(db)
            prepare_mart(db, times, holdout_dates(times, args.holdout_days))
            export_mart(db, args.mart_csv)
    except (sqlite3.Error, OSError, ValueError) as error:
        parser.exit(1, f"Export failed: {error}\n")


if __name__ == "__main__":
    main()
