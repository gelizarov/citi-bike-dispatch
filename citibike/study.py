"""Build the chronological station histories used by the dispatcher replay."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from statistics import median

from .analytics import (
    BBOX,
    HORIZON_SECONDS,
    MAX_GAP_SECONDS,
    NYC,
    RADIUS_METERS,
    STALE_SECONDS,
    complete_dates,
    local_date,
    prepare_mart,
    utc_iso,
)


AREAS = (
    ("manhattan", "Нижний Манхэттен", BBOX),
    ("queens", "Джексон-Хайтс и Элмхёрст", (40.730, -73.921, 40.780, -73.868)),
)
FrameEnricher = Callable[[sqlite3.Connection, dict[int, dict]], None]


def open_database(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA temp_store = MEMORY")
    return connection


def partition_history(
    db_path: Path,
    observed_times: list[int],
    dates: list[date],
    bbox: tuple[float, float, float, float],
    split: str,
    *,
    enrich: FrameEnricher | None = None,
    max_bikes: int | None = None,
) -> tuple[list[dict], list[dict], list[dict], int]:
    """Use a separate outcome window for each chronological partition."""
    with closing(open_database(db_path)) as db:
        stations, _, decisions = prepare_mart(
            db, observed_times, dates, bbox=bbox, include_censored=True,
        )
        station_ids = {station["id"]: station["id"] for station in stations}
        frames = {
            timestamp: {
                "ts": timestamp,
                "day": local_date(timestamp).isoformat(),
                "split": split,
                "availability": [],
                "candidates": [],
            }
            for timestamp, _ in decisions
        }
        for row in db.execute(
            """
            SELECT m.observed_at, m.station_id, m.bikes, m.drop_per_15,
                m.alternatives, m.unknown_neighbors, o.event_ts, o.outcome_unknown
            FROM station_mart AS m
            JOIN decision_times AS d USING (observed_at)
            LEFT JOIN candidate_outcomes AS o
                ON o.observed_at = m.observed_at AND o.station_id = m.station_id
                AND (:cap IS NULL OR m.bikes <= :cap)
            WHERE m.bikes IS NOT NULL
            ORDER BY m.observed_at, m.station_id
            """, {"cap": max_bikes},
        ):
            frame = frames[row["observed_at"]]
            station_id = station_ids[row["station_id"]]
            frame["availability"].append([station_id, row["bikes"]])
            if row["bikes"] > 0 and (max_bikes is None or row["bikes"] <= max_bikes):
                observed_onset = row["event_ts"] is not None
                frame["candidates"].append({
                    "id": station_id,
                    "bikes": row["bikes"],
                    "drop": row["drop_per_15"],
                    "alternatives": row["alternatives"],
                    "unknown_neighbors": row["unknown_neighbors"],
                    "event_ts": row["event_ts"],
                    "hit": None if row["outcome_unknown"] and not observed_onset else observed_onset,
                })

        if enrich is not None:
            enrich(db, frames)

        episodes = [
            {
                "id": row["station_id"],
                "ts": row["observed_at"],
                "day": local_date(row["observed_at"]).isoformat(),
                "split": split,
                "isolated": bool(row["isolated"]),
                "isolation_unknown": bool(row["isolation_unknown"]),
                "previous_ts": row["previous_ts"],
            }
            for row in db.execute("SELECT * FROM depletion_episodes ORDER BY observed_at, station_id")
        ]
    incomplete_windows = sum(future is None for _, future in decisions)
    return stations, list(frames.values()), episodes, incomplete_windows


def area_quality(stations, bbox, development, test, episodes, incomplete_test_windows) -> dict:
    south, west, north, east = bbox
    earth_radius_km = 6_371
    area_km2 = (
        earth_radius_km ** 2
        * math.radians(east - west)
        * (math.sin(math.radians(north)) - math.sin(math.radians(south)))
    )
    alternatives = [candidate["alternatives"] for frame in test for candidate in frame["candidates"]]
    intervals = [(after["ts"] - before["ts"]) / 60 for before, after in zip(test, test[1:])]
    return {
        "station_count": len(stations),
        "station_density_km2": round(len(stations) / area_km2, 1),
        "development_frames": len(development),
        "test_frames": len(test),
        "test_incomplete_windows": incomplete_test_windows,
        "test_median_interval_min": round(median(intervals), 1) if intervals else None,
        "test_median_alternatives": median(alternatives) if alternatives else None,
        "test_working_share": sum(len(frame["availability"]) for frame in test)
        / (len(test) * len(stations)),
        "test_observed_episodes": len(episodes),
        "test_observed_isolated_episodes": sum(episode["isolated"] for episode in episodes),
        "test_isolation_unknown": sum(episode["isolation_unknown"] for episode in episodes),
    }


def load_study(db_path: str | Path) -> tuple[dict, list[dict]]:
    """Use all eligible local days and keep the latest half as a time holdout."""
    return load_period(Path(db_path), external=False)


def load_external_study(db_path: str | Path) -> tuple[dict, list[dict]]:
    """Replay all eligible dates in the independent archive without fitting."""
    return load_period(Path(db_path), external=True)


def load_period(
    db_path: Path, *, external: bool, enrich: FrameEnricher | None = None, max_bikes: int | None = None,
) -> tuple[dict, list[dict]]:
    with closing(open_database(db_path)) as db:
        observed_times = [
            row["observed_at"]
            for row in db.execute("SELECT DISTINCT observed_at FROM snapshots ORDER BY observed_at")
        ]
    dates = complete_dates(observed_times)
    if not dates or (not external and len(dates) < 2):
        if external:
            raise ValueError("Для независимой проверки нужен хотя бы один полный день GBFS.")
        raise ValueError("Для настройки и проверки нужны хотя бы два полных дня GBFS.")
    boundary = 0 if external else len(dates) // 2
    development_dates, test_dates = dates[:boundary], dates[boundary:]
    meta = {
        "timezone": NYC.key,
        "source_start": utc_iso(observed_times[0]),
        "source_end": utc_iso(observed_times[-1]),
        "source_snapshots": len(observed_times),
        "development_days": [day.isoformat() for day in development_dates],
        "holdout_days": [day.isoformat() for day in test_dates],
        "radius_m": RADIUS_METERS,
        "horizon_min": HORIZON_SECONDS // 60,
        "max_gap_min": MAX_GAP_SECONDS // 60,
        "stale_min": STALE_SECONDS // 60,
    }
    if external:
        meta["source_name"] = "ctbk.dev GBFS Availability Archive"
        meta["source_url"] = "https://github.com/hudcostreets/ctbk.dev/blob/main/docs/pipeline.md#gbfs-availability-pipeline"
        meta["sampling_minutes"] = 5
    areas = []
    for area_id, name, bbox in AREAS:
        development, development_episodes = [], []
        if development_dates:
            _, development, development_episodes, _ = partition_history(
                db_path, observed_times, development_dates, bbox, "dev", enrich=enrich, max_bikes=max_bikes,
            )
        stations, test, test_episodes, incomplete_test_windows = partition_history(
            db_path, observed_times, test_dates, bbox, "test", enrich=enrich, max_bikes=max_bikes,
        )
        quality = area_quality(stations, bbox, development, test, test_episodes, incomplete_test_windows)
        if external:
            # The external export reports aggregate validation only.
            for frame in test:
                frame["availability"].clear()
        areas.append({
            "id": area_id,
            "name": name,
            "bbox": list(bbox),
            "stations": stations,
            "frames": development + test,
            "episodes": development_episodes + test_episodes,
            "quality": quality,
        })
    return meta, areas
