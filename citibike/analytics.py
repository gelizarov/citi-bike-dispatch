"""Replay two Citi Bike dispatch rules against archived station observations."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import tempfile
from contextlib import closing
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent.parent
NYC = ZoneInfo("America/New_York")
BBOX = (40.700, -74.020, 40.740, -73.970)
RADIUS_METERS = 500
HORIZON_SECONDS = 30 * 60
MAX_GAP_SECONDS = 25 * 60
STALE_SECONDS = 45 * 60
CLOCK_SKEW_SECONDS = 2 * 60
BUDGET = 5
RULES = ("baseline", "priority")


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
            clock_skew_seconds INTEGER, budget INTEGER
        );
        """
    )
    db.executemany("INSERT INTO analysis_times VALUES (?)", ((t,) for t in timeline))
    db.executemany("INSERT INTO decision_times VALUES (?, ?)", decisions)
    db.executemany("INSERT INTO focus_stations VALUES (?)", ((s["station_id"],) for s in focus))
    db.executemany("INSERT INTO context_stations VALUES (?)", ((station_id,) for station_id in context))
    db.executemany("INSERT INTO neighbors VALUES (?, ?)", neighbors)
    db.execute(
        "INSERT INTO run_settings VALUES (?, ?, ?, ?, ?)",
        (HORIZON_SECONDS, MAX_GAP_SECONDS, STALE_SECONDS, CLOCK_SKEW_SECONDS, BUDGET),
    )
    db.executescript((ROOT / "sql" / "station_mart.sql").read_text(encoding="utf-8"))
    return [
        {"id": s["station_id"], "name": s["name"], "lat": s["lat"], "lon": s["lon"]}
        for s in focus
    ], holdout, decisions


def outcome_statistics(
    db: sqlite3.Connection, frames: list[dict], selected: list[date]
) -> tuple[dict, list, dict]:
    outcomes = db.execute(
        """
        SELECT e.observed_at, e.isolated, e.isolation_unknown,
            MIN(a.observed_at) FILTER (WHERE a.rule = 'baseline') AS baseline,
            MIN(a.observed_at) FILTER (WHERE a.rule = 'priority') AS priority
        FROM depletion_episodes AS e
        LEFT JOIN selected_alerts AS a
            ON a.station_id = e.station_id AND a.observed_at < e.observed_at
            AND a.observed_at >= e.observed_at - ?
        GROUP BY e.station_id, e.observed_at, e.isolated, e.isolation_unknown
        ORDER BY e.observed_at, e.station_id
        """,
        (HORIZON_SECONDS,),
    ).fetchall()
    daily = {
        day: {
            "date": day.isoformat(),
            "episodes": 0,
            "baseline_caught": 0,
            "priority_caught": 0,
        }
        for day in selected
    }

    overlap_keys = {
        (True, True): "both",
        (True, False): "baseline_only",
        (False, True): "priority_only",
        (False, False): "neither",
    }
    overlap = dict.fromkeys(overlap_keys.values(), 0)
    overlap["isolation_unknown"] = 0
    for episode in outcomes:
        outcome_pair = (episode["baseline"] is not None, episode["priority"] is not None)
        overlap[overlap_keys[outcome_pair]] += 1
        overlap["isolation_unknown"] += episode["isolation_unknown"]
        row = daily[local_date(episode["observed_at"])]
        row["episodes"] += 1
        for rule in RULES:
            row[f"{rule}_caught"] += int(episode[rule] is not None)

    metrics = {}
    isolated_total = sum(episode["isolated"] for episode in outcomes)
    for rule in RULES:
        alerts = [alert["hit"] for frame in frames for alert in frame[rule]]
        checked_alerts = sum(hit is not None for hit in alerts)
        lead = [
            (episode["observed_at"] - episode[rule]) / 60
            for episode in outcomes
            if episode[rule] is not None
        ]
        metrics[rule] = {
            "episodes_total": len(outcomes),
            "episodes_caught": len(lead),
            "recall": len(lead) / len(outcomes) if outcomes else None,
            "median_lead_min": round(median(lead), 1) if lead else None,
            "alerts": len(alerts),
            "unverified_alerts": len(alerts) - checked_alerts,
            "alert_precision": sum(hit is True for hit in alerts) / checked_alerts if checked_alerts else None,
            "isolated_total": isolated_total,
            "isolated_caught": sum(
                episode["isolated"] for episode in outcomes if episode[rule] is not None
            ),
        }
    return metrics, list(daily.values()), overlap


def dashboard_frames(db: sqlite3.Connection, decisions: list[tuple[int, int]]) -> list[dict]:
    frames = {
        timestamp: {"ts": utc_iso(timestamp), "baseline": [], "priority": [], "availability": []}
        for timestamp, _ in decisions
    }
    for row in db.execute(
        "SELECT * FROM verified_alerts ORDER BY observed_at, rule, rank"
    ):
        frames[row["observed_at"]][row["rule"]].append(
            {
                "id": row["station_id"],
                "bikes": row["bikes"],
                "drop": row["drop_per_15"],
                "alternatives": row["alternatives"],
                "unknown_neighbors": row["unknown_neighbors"],
                "score": round(row["score"], 2),
                "hit": None if row["hit"] is None else bool(row["hit"]),
            }
        )
    for row in db.execute(
        """
        SELECT m.observed_at, m.station_id, m.bikes
        FROM station_mart AS m
        JOIN decision_times USING (observed_at)
        WHERE m.bikes IS NOT NULL
        ORDER BY m.observed_at, m.station_id
        """
    ):
        frames[row["observed_at"]]["availability"].append([row["station_id"], row["bikes"]])
    return list(frames.values())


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


def run(args: argparse.Namespace) -> None:
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA temp_store = MEMORY")
        observed_times = [
            row["observed_at"]
            for row in db.execute("SELECT DISTINCT observed_at FROM snapshots ORDER BY observed_at")
        ]
        selected = holdout_dates(observed_times, args.holdout_days)
        stations, holdout, decisions = prepare_mart(db, observed_times, selected)
        frames = dashboard_frames(db, decisions)
        metrics, daily, overlap = outcome_statistics(db, frames, selected)
        if args.mart_csv:
            export_mart(db, args.mart_csv)

    meta = {
        "study_area": "Нижний Манхэттен и соседние набережные",
        "timezone": NYC.key,
        "holdout_start": utc_iso(holdout[0]),
        "holdout_end": utc_iso(holdout[-1]),
        "holdout_days": [day.isoformat() for day in selected],
        "source_start": utc_iso(observed_times[0]),
        "source_end": utc_iso(observed_times[-1]),
        "radius_m": RADIUS_METERS,
        "horizon_min": HORIZON_SECONDS // 60,
        "stale_min": STALE_SECONDS // 60,
        "max_gap_min": MAX_GAP_SECONDS // 60,
        "budget": BUDGET,
        "station_count": len(stations),
        "status_coverage": sum(len(frame["availability"]) for frame in frames)
        / (len(frames) * len(stations)),
        "snapshot_count": len(holdout),
        "decision_count": len(decisions),
        "source_snapshots": len(observed_times),
        "bbox": list(BBOX),
    }
    summary = {"meta": meta, "metrics": metrics, "daily": daily, "overlap": overlap}
    payload = {**summary, "stations": stations, "frames": frames}
    summary_json = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
    dashboard_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    write_text(args.output, f"window.CITI_BIKE_DATA = {dashboard_json};\n")
    write_text(args.metrics, f"{summary_json}\n")
    print(summary_json)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "citibike.sqlite")
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "overview.js")
    parser.add_argument("--metrics", type=Path, default=ROOT / "build" / "metrics.json")
    parser.add_argument("--holdout-days", type=int, default=4, help="Maximum consecutive complete local days.")
    parser.add_argument("--mart-csv", type=Path, help="Optional export of the station-and-snapshot SQL mart.")
    args = parser.parse_args()
    if args.holdout_days < 1:
        parser.error("--holdout-days must be positive")
    try:
        run(args)
    except (sqlite3.Error, OSError, ValueError) as error:
        parser.exit(1, f"Analysis failed: {error}\n")


if __name__ == "__main__":
    main()
