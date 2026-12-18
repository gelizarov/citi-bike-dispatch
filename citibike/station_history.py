"""Interpretable prioritisation of stations that have exactly one bicycle left."""

from datetime import datetime

from .analytics import NYC, HORIZON_SECONDS
from .tune_dispatch import confirmed


# Pseudo-observation counts. Fixed before inspecting the final replay.
WEIGHTS = {"station": 40, "clock": 100, "local": 24, "trend": 60}
LAGS = (5, 15, 30, 60)
VARIANTS = ("station", "calendar", "full")
CONTROLS = ("stock", "no_station")


def bucket(change):
    """Previous stock minus one. Distinguish returns from a stable level."""
    return min(change, 3) if change is not None else None


def changes(candidate):
    """Only treat the preceding snapshot as a five-minute reading when close enough."""
    valid = abs((candidate["elapsed"] or 0) - 300) <= 180
    return (candidate["delta"] if valid else None, *(candidate[f"drop{lag}"] for lag in LAGS[1:]))


def features(when, deltas):
    # Local weekday starts with Monday=0. One window is four local hours.
    clock = when.weekday() * 24 + when.hour
    window = 6 * (when.weekday() >= 5) + when.hour // 4
    trend = [f"{window}:{minutes}:{bucket(d)}" for minutes, d in zip(LAGS, deltas, strict=True)
             if d is not None]
    return str(clock), str(window), trend


def new_area():
    return {"totals": [0, 0, 0], "clock": {}, "trend": {}, "stations": {}}


def new_station(name):
    return {"name": name, "totals": [0, 0, 0], "local": {}, "loss15": [0, 0]}


def increment(counts, early, depleted):
    counts[0] += 1
    counts[1] += int(early)
    counts[2] += int(depleted)


def add_period(model, area):
    """Accumulate comparable one-bike observations. Never learn across a split."""
    events = {(e["id"], e["ts"]): e for e in area["episodes"]}
    names = {s["id"]: s["name"] for s in area["stations"]}
    for sid, name in names.items():
        if sid not in model["stations"]:
            model["stations"][sid] = new_station(name)
        model["stations"][sid]["name"] = name
    # Exclude right-censored windows even if an early positive is already observable.
    end = area["frames"][-1]["ts"]
    for frame in area["frames"]:
        ts = frame["ts"]
        if ts + HORIZON_SECONDS > end:
            continue
        when = datetime.fromtimestamp(ts, NYC)
        for c in frame["candidates"]:
            if c["bikes"] != 1 or c["hit"] is None:
                continue
            station = model["stations"][c["id"]]
            clock, window, groups = features(when, changes(c))
            early = confirmed(c, ts, events)
            for counts in (model["totals"], station["totals"],
                           model["clock"].setdefault(clock, [0, 0, 0]),
                           station["local"].setdefault(window, [0, 0, 0])):
                increment(counts, early, c["hit"])
            for key in groups:
                increment(model["trend"].setdefault(key, [0, 0, 0]), early, c["hit"])
            if c["drop15"] is not None:
                station["loss15"][0] += 1
                station["loss15"][1] += max(0, c["drop15"])


def smooth(counts, prior, weight):
    n, early, _ = counts or (0, 0, 0)
    return (early + weight * prior) / (n + weight)


def estimate(model, candidate, when, variant="full"):
    """Ranking index, not a calibrated probability. Outcomes are never read here."""
    if candidate["bikes"] != 1 or variant not in (*VARIANTS, "no_station"):
        raise ValueError("Для сравнения нужен один велосипед и известный режим.")
    n, k, _ = model["totals"]
    if not n:
        raise ValueError("Нет проверяемых наблюдений по району.")
    prior = k / n
    station = model["stations"].get(candidate["id"])
    by_station = smooth(station["totals"] if station else None, prior, WEIGHTS["station"])
    if variant == "station":
        return by_station
    clock, window, groups = features(when, changes(candidate))
    by_clock = smooth(model["clock"].get(clock), prior, WEIGHTS["clock"])
    if station and station["totals"][0] and variant != "no_station":
        local = smooth(station["local"].get(window), (by_station + by_clock) / 2, WEIGHTS["local"])
    else:
        local = by_clock
    if variant == "calendar" or not groups:
        return local
    trends = [smooth(model["trend"].get(g), by_clock, WEIGHTS["trend"]) for g in groups]
    return (2 * local + sum(trends) / len(trends)) / 3
