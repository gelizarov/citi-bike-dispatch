"""Export an offline dispatch example and its separately observed follow-up."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime

from .analytics import CLOCK_SKEW_SECONDS, NYC, ROOT, STALE_SECONDS, open_database, write_text


# Use the actual archive timestamp, without rounding it to the displayed minute.
SAMPLE_AT = int(datetime(2026, 12, 9, 9, 40, 7, tzinfo=NYC).timestamp())
AFTER_AT = int(datetime(2026, 12, 9, 10, 0, 7, tzinfo=NYC).timestamp())
DASHBOARD = ROOT / "dashboard"


def snapshot(db: sqlite3.Connection, timestamp: int, station_ids: set[str]) -> dict:
    """Match the freshness and rental checks in sql/station_mart.sql."""
    rows = db.execute("""
        SELECT station_id, bikes, reported_at, lat, lon
        FROM snapshots JOIN stations USING (station_id)
        WHERE observed_at = ?
          AND is_installed = 1 AND is_renting = 1 AND bikes >= 0
          AND reported_at BETWEEN ? AND ?
          AND lat BETWEEN -90 AND 90 AND lon BETWEEN -180 AND 180
        ORDER BY station_id
    """, (timestamp, timestamp - STALE_SECONDS, timestamp + CLOCK_SKEW_SECONDS))
    stations = {
        sid: [bikes, reported, lat, lon]
        for sid, bikes, reported, lat, lon in rows if sid in station_ids
    }
    if not stations:
        raise ValueError("Нет доступных станций для заданного момента.")
    return {"timestamp": timestamp, "stations": stations}


def build_sample(db: sqlite3.Connection, known: set[str]) -> dict:
    # Include the 600 m buffer as possible alternatives, never as targets.
    all_ids = {row[0] for row in db.execute("SELECT station_id FROM stations")}
    data = snapshot(db, SAMPLE_AT, all_ids)
    data["nearby"] = {sid: s for sid, s in data["stations"].items()
                      if sid not in known and s[0] > 0 and s[1] >= SAMPLE_AT - 600}
    data["stations"] = {sid: s for sid, s in data["stations"].items() if sid in known}
    # A cached pre-decision reading may still satisfy the 45-minute freshness check.
    later = snapshot(db, AFTER_AT, set(data["stations"]))
    data["afterTimestamp"] = later["timestamp"]
    data["after"] = {
        sid: bikes for sid, (bikes, reported, _, _) in later["stations"].items()
        if reported > data["timestamp"]
    }
    return data


def main():
    source = (DASHBOARD / "history-data.js").read_text(encoding="utf-8")
    models = json.loads(source.removeprefix("window.CITI_STATIONS = ").strip().removesuffix(";"))["models"]
    known = {sid for model in models.values() for sid in model["stations"]}
    with closing(open_database(ROOT / "build" / "ctbk-december.sqlite")) as db:
        data = build_sample(db, known)
    for area, model in models.items():
        count = len(model["stations"].keys() & data["stations"].keys())
        if not count:
            raise ValueError(f"Нет данных в районе {area}.")
        following = len(model["stations"].keys() & data["after"].keys())
        print(f"{area}: {count}, повторных замеров: {following}")
    body = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    write_text(DASHBOARD / "dispatch-sample.js", "window.CITI_DISPATCH_SAMPLE = " + body + ";\n")


if __name__ == "__main__":
    main()
