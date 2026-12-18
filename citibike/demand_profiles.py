"""Build half-hour demand profiles from Citi Bike's November 2026 trip archive.

Source: https://s3.amazonaws.com/tripdata/202611-citibike-tripdata.zip
Timestamps in the trip files are New York wall times. Only completed rentals
are observed. There is no record of a customer who found an empty station.
"""

import csv
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from io import TextIOWrapper
from pathlib import Path
from zipfile import ZipFile

from .analytics import ROOT, write_text
from .external_archive import metadata_rows

ARCHIVE = ROOT / "build" / "202611-citibike-tripdata.zip"
DASHBOARD = ROOT / "dashboard"
MONTH = "2026-11"
SHA256 = "4e3bd07c89f2836503fb2a3940562a802485ff540a8cb00c6def3cf4fb8e7275"


def station_codes(rows, known):
    """Match exact text codes (including trailing zeroes), never names or floats."""
    by_code = defaultdict(set)
    locations = {}
    for row in rows:
        sid = row["station_id"]
        code = row.get("short_name")
        if code:
            by_code[code].add(sid)
        if sid in known:
            locations[sid] = [row["lat"], row["lon"]]
    codes = {code: next(iter(ids)) for code, ids in by_code.items() if len(ids) == 1 and ids <= known}
    return codes, locations


def catalog(cache: Path, known: set[str]):
    # These are the daily metadata files already pinned for the GBFS experiment.
    paths = [cache / f"2026-11-{day:02d}-info.json" for day in range(9, 31)]
    codes, locations = station_codes((row for path in paths for row in metadata_rows(path)), known)
    # E 20 St & FDR Dr had disappeared by November. Retain its last coordinates,
    # but never transfer a trip code from another month to a missing station.
    for row in metadata_rows(cache / "2026-10-26-info.json"):
        if row["station_id"] in known:
            locations.setdefault(row["station_id"], [row["lat"], row["lon"]])
    return codes, locations


def read_events(archive: Path, codes: dict):
    """Read each end independently. A trip may cross a half-hour, day or month."""
    events = defaultdict(lambda: defaultdict(list))
    trips = 0
    with ZipFile(archive) as source:
        for member in sorted(source.namelist()):
            if not Path(member).name.startswith("202611-citibike-tripdata") or not member.endswith(".csv"):
                continue
            with source.open(member) as raw, TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                rows = csv.reader(stream)
                header = next(rows)
                fields = [(header.index("start_station_id"), header.index("started_at"), 1),
                          (header.index("end_station_id"), header.index("ended_at"), -1)]
                for row in rows:
                    trips += 1
                    for station, timestamp, delta in fields:
                        sid = codes.get(row[station])
                        if sid is None or not row[timestamp].startswith(MONTH + "-"):
                            continue
                        moment = datetime.fromisoformat(row[timestamp])
                        # Nov 1 has two 01:00 hours. The file provides no UTC offset.
                        if moment.day == 1 and moment.hour == 1:
                            continue
                        slot = moment.hour * 2 + moment.minute // 30
                        events[sid][moment.day, slot].append((moment, delta))
    if not trips or not events:
        raise ValueError("В архиве нет поездок за ноябрь по выбранным станциям.")
    return events, trips


def profile(events: dict) -> list:
    """[days, starts, returns, histogram of peak net departures] per slot.

    Use the span of each station's observed activity. Keep intervals with no
    rides inside that span, including silent days. This approximates exposure:
    temporary closures within the span are not identifiable from rides alone.
    """
    slots = [None] * 96
    if not events:
        return slots
    for day in range(min(events)[0], max(events)[0] + 1):
        offset = 48 if date(2026, 11, day).weekday() >= 5 else 0
        for period in range(48):
            if day == 1 and period in (2, 3):
                continue
            idx = offset + period
            if slots[idx] is None:
                slots[idx] = [0, 0, 0, [0]]
            stats = slots[idx]
            stats[0] += 1
            peak = net = 0
            # A simultaneous return (-1) is usable before a departure (+1).
            for _, delta in sorted(events.get((day, period), ())):
                stats[1 if delta == 1 else 2] += 1
                net += delta
                peak = max(peak, net)
            histogram = stats[3]
            if peak >= len(histogram):
                histogram.extend([0] * (peak + 1 - len(histogram)))
            histogram[peak] += 1
    return slots


def main():
    with ARCHIVE.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != SHA256:
        raise ValueError(f"Контрольная сумма архива поездок не совпала. Получена {digest}.")
    source = (DASHBOARD / "history-data.js").read_text(encoding="utf-8")
    models = json.loads(source.removeprefix("window.CITI_STATIONS = ").strip().removesuffix(";"))["models"]
    known = {sid for model in models.values() for sid in model["stations"]}
    codes, locations = catalog(ROOT / "build" / "ctbk", known)
    events, trips = read_events(ARCHIVE, codes)
    stations = {sid: {"location": locations.get(sid), "slots": profile(events.get(sid, {}))}
                for sid in sorted(known)}
    body = json.dumps({"month": MONTH, "stations": stations}, separators=(",", ":"), allow_nan=False)
    write_text(DASHBOARD / "demand-data.js", "window.CITI_DEMAND = " + body.replace("<", "\\u003c") + ";\n")
    print(f"Архив за {MONTH} · поездок {trips}, станций с историей {len(events)} из {len(known)}")
    totals = [sum(slot[index] for s in stations.values() for slot in s["slots"] if slot) for index in (1, 2)]
    print(f"Выдач {totals[0]}, возвратов {totals[1]}, SHA-256 {digest}")


if __name__ == "__main__":
    main()
