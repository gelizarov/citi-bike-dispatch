"""Check which station each rule would select, without simulating deliveries."""

import json
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta

from .analytics import NYC, ROOT, local_midnight, open_database
from .demand import load_profiles, metres, score


FIRST, LAST = date(2026, 12, 8), date(2026, 12, 16)
RADII = (200, 300, 400)
HALF_HOUR = 1800
FRESH = """is_installed = 1 AND is_renting = 1 AND bikes >= 0
           AND reported_at BETWEEN observed_at - 600 AND observed_at"""


def clock(ts):
    return datetime.fromtimestamp(ts, NYC).isoformat()


def slots(db, first, last):
    """Keep the entire 30-minute outcome window within one local date."""
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        end = local_midnight(day + timedelta(days=1))
        for start in range(local_midnight(day), end, HALF_HOUR):
            if start + HALF_HOUR >= end:
                yield None, "skip_midnight"
                continue
            ts, = db.execute("""
                SELECT MIN(observed_at) FROM snapshots
                WHERE observed_at >= ? AND observed_at < ?
            """, (start, start + 120)).fetchone()
            yield ts, "skip_no_snapshot" if ts is None else None


def observed(db, sid, ts):
    """A later poll repeating the pre-decision status is not a new outcome."""
    rows = db.execute(f"""
        SELECT observed_at, bikes FROM snapshots
        WHERE station_id = ? AND observed_at > ? AND observed_at <= ?
          AND reported_at > ? AND {FRESH}
        ORDER BY observed_at
    """, (sid, ts, ts + HALF_HOUR, ts)).fetchall()
    if not rows:
        return None
    return {"first_zero": next((clock(t) for t, stock in rows if stock == 0), None),
            "last_at": clock(rows[-1][0]), "last_stock": rows[-1][1]}


def candidates(station_ids, stock, distances, profiles, index):
    for sid in station_ids:
        if sid not in stock or sid not in profiles:
            continue
        slot = profiles[sid]["slots"][index]
        if not slot:
            continue
        # All available stations, even outside the district, can be alternatives.
        nearby, closest = [], None
        for distance, other in distances[sid]:
            if stock.get(other, 0) > 0:
                if closest is None:
                    closest = (distance, other)
                if distance > max(RADII):
                    break
                nearby.append((distance, stock[other]))
        scores = {r: score(stock[sid], slot, nearby, r) for r in RADII}
        if scores[300] is not None:
            yield sid, closest, scores


def replay(db, zones, profiles, first=FIRST, last=LAST):
    rows = db.execute("SELECT station_id, name, lat, lon FROM stations").fetchall()
    names = {sid: name for sid, name, *_ in rows}
    coords = {sid: (lat, lon) for sid, _, lat, lon in rows}
    targets = set().union(*zones.values()) & coords.keys()
    distances = {sid: sorted((metres(coords[sid], point), other)
                             for other, point in coords.items() if other != sid)
                 for sid in targets}
    fields = ("slots", "skip_midnight", "skip_no_snapshot", "skip_no_empty",
              "skip_no_positive_score", "paired", "changed_vs_empty", "changed_at_200m",
              "changed_at_400m", "picked_two_plus", "two_plus_followed", "two_plus_zero")
    totals = {zone: Counter(dict.fromkeys(fields, 0)) for zone in zones}
    example = None
    for ts, skip in slots(db, first, last):
        if not skip:
            local = datetime.fromtimestamp(ts, NYC)
            index = (48 if local.weekday() >= 5 else 0) + local.hour * 2 + local.minute // 30
            stock = dict(db.execute(f"""
                SELECT station_id, bikes FROM snapshots WHERE observed_at = ? AND {FRESH}
            """, (ts,)))
        for zone, ids in zones.items():
            counts = totals[zone]
            counts["slots"] += 1
            if skip:
                counts[skip] += 1
                continue
            ranked = {sid: (near, scores) for sid, near, scores in
                      candidates(targets.intersection(ids), stock, distances, profiles, index)}
            empty = [sid for sid in ids if stock.get(sid) == 0]
            if not empty:
                counts["skip_no_empty"] += 1
                continue
            # Baseline uses all empty stations, also those without November trips.
            nearest = {s: next(((d, other) for d, other in distances[s] if stock.get(other, 0) > 0), None)
                       for s in empty}
            baseline = min(empty, key=lambda s: (-(nearest[s] or (-1,))[0], names[s].casefold(), s))

            def choose(radius):
                sid = min(ranked, key=lambda s: (-ranked[s][1][radius], stock[s], s))
                return sid if ranked[sid][1][radius] > 0 else None

            selected = choose(300) if ranked else None
            if selected is None:
                counts["skip_no_positive_score"] += 1
                continue
            counts["paired"] += 1
            counts["changed_vs_empty"] += selected != baseline
            for radius in (200, 400):
                counts[f"changed_at_{radius}m"] += choose(radius) != selected
            if stock[selected] < 2:
                continue
            counts["picked_two_plus"] += 1
            outcome = observed(db, selected, ts)
            if outcome:
                counts["two_plus_followed"] += 1
                counts["two_plus_zero"] += outcome["first_zero"] is not None
            # Use the first such decision, independent of how it turned out.
            if zone == "queens" and example is None:
                example = {"at": clock(ts)}
                for label, sid in (("empty_first", baseline), ("demand", selected)):
                    near, scores = ranked.get(sid, (nearest.get(sid), {300: None}))
                    example[label] = {
                        "name": names[sid], "stock": stock[sid], "score": scores[300],
                        "nearest": {"name": names[near[1]], "metres": near[0],
                                    "stock": stock[near[1]]} if near else None,
                        "follow_up": outcome if sid == selected else observed(db, sid, ts),
                    }
    return {"from": first.isoformat(), "to": last.isoformat(), "zones": totals, "queens_example": example}


def main():
    source = (ROOT / "dashboard/history-data.js").read_text(encoding="utf-8")
    models = json.loads(source.removeprefix("window.CITI_STATIONS = ").strip().removesuffix(";"))["models"]
    with closing(open_database(ROOT / "build/ctbk-december.sqlite")) as db:
        result = replay(db, {zone: set(m["stations"]) for zone, m in models.items()}, load_profiles())
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
