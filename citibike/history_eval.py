"""Replay station rankings under the existing shift quota, then evaluate outcomes."""

from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from math import inf, isfinite
from statistics import median

from .analytics import HORIZON_SECONDS, NYC
from .comparison import FIELDS, interval, shift_counts
from .dispatch import (
    COOLDOWN_MIN, DEFAULT_BUDGET, SHIFT_HOURS, decision_at, observable_episodes, queue_calls,
)
from .tune_dispatch import confirmed


Score = Callable[[dict, datetime], float]
HOURS = range(0, 24, SHIFT_HOURS)


def _rank(frame, score_fn, max_bikes, reverse):
    # queue_calls consumes this generator only when a slot is available.
    local_time = datetime.fromtimestamp(frame["ts"], NYC)
    ranked = []
    for candidate in frame["candidates"]:
        if not 0 < candidate["bikes"] <= max_bikes:
            continue
        score = 0.0
        if score_fn is not None:
            features = candidate.copy()
            features.pop("hit", None)
            features.pop("event_ts", None)
            score = score_fn(features, local_time)
            if not isfinite(score):
                raise ValueError("Оценка станции должна быть конечным числом.")
        ranked.append((-score, candidate))
    # Stable second sort leaves the chosen ID order only within equal priorities.
    ranked.sort(key=lambda pair: pair[1]["id"], reverse=reverse)
    ranked.sort(key=lambda pair: (pair[0], pair[1]["bikes"]))
    yield from ranked


def _issue(area, score_fn, max_bikes=1, reverse=False):
    """Run all shifts continuously. None always denotes the one-bike baseline."""
    if type(max_bikes) is not int or max_bikes < 1:
        raise ValueError("Максимальный остаток должен быть целым положительным числом.")
    limit = 1 if score_fn is None else max_bikes
    shifts = set()

    def timeline():
        last_ts = None
        for frame in area["frames"]:
            decision = decision_at(frame, NYC)
            if last_ts is not None and decision.timestamp <= last_ts:
                raise ValueError("Замеры должны идти по возрастанию времени.")
            if datetime.fromtimestamp(decision.timestamp, NYC).date().isoformat() != decision.day:
                raise ValueError("Дата замера должна соответствовать времени Нью-Йорка.")
            last_ts = decision.timestamp
            shifts.add(decision.shift)
            yield decision, _rank(frame, score_fn, limit, reverse)

    calls = queue_calls(timeline(), DEFAULT_BUDGET, inf)
    if not shifts or len(shifts) != len({day for day, _ in shifts}) * len(HOURS):
        raise ValueError("В данных отсутствуют замеры за целую смену.")
    return calls, shifts


def compare_choices(area: dict, score_fn: Score) -> dict:
    """Compare actual selections and distinct events after both queues have run."""
    frames = {f["ts"]: f for f in area["frames"]}
    events = {(e["id"], e["ts"]): e for e in area["episodes"]}

    def trace(scoring):
        calls, _ = _issue(area, scoring)
        choices, selected, early, ready = [], {}, set(), {}
        for call in calls:
            ts = call.decision.timestamp
            sid = call.candidate["id"]
            # Each policy has its own cooldown history. Count only eligible stations
            # at the instant a quota slot was actually used.
            eligible = {c["id"] for c in frames[ts]["candidates"]
                        if c["bikes"] == 1 and ready.get(c["id"], 0) <= ts}
            if sid not in eligible:
                raise ValueError("В очередь попала недоступная станция.")
            choices.append(len(eligible))
            selected[ts] = sid
            ready[sid] = ts + COOLDOWN_MIN * 60
            if confirmed(call.candidate, ts, events):
                early.add(call.episode_key())
        counts = {"single": choices.count(1), "median": median(choices) if choices else None}
        return selected, early, counts

    base, before, base_choices = trace(None)
    ranked, after, ranked_choices = trace(score_fn)
    common = base.keys() & ranked.keys()
    return {
        "baseline": base_choices, "ranked": ranked_choices,
        "sameTime": len(common), "sameStationAtSameTime": sum(base[t] == ranked[t] for t in common),
        "earlyBoth": len(before & after), "earlyBaselineOnly": len(before - after),
        "earlyRankedOnly": len(after - before),
    }


def replay(area: dict, score_fn: Score | None, *, max_bikes: int = 1, reverse: bool = False) -> list[dict]:
    """Count outcomes for each shift under the selected policy."""
    calls, shifts = _issue(area, score_fn, max_bikes, reverse)
    # Only selected stations need their outcomes looked up. Off-shift outcomes
    # still belong to the shift that generated the original call.
    selected = [{"ts": call.decision.timestamp, "candidates": [call.candidate]} for call in calls]
    events = observable_episodes(selected, area["episodes"], HORIZON_SECONDS // 60)
    counts = shift_counts(calls, events)
    return [
        {"date": day, "area": area["id"], "hour": hour,
         **{key: counts[day, hour][key] for key in FIELDS}}
        for day, hour in sorted(shifts)
    ]


def _index(rows):
    indexed = {}
    for row in rows:
        key = (row["date"], row["area"], row["hour"])
        if key in indexed:
            raise ValueError(f"Дублируется смена {key}.")
        if date.fromisoformat(key[0]).isoformat() != key[0] or key[2] not in HOURS:
            raise ValueError(f"Неверная дата или час начала смены {key}.")
        if (any(type(row[k]) is not int or row[k] < 0 for k in FIELDS)
                or row["issued"] != sum(row[k] for k in FIELDS[1:])
                or row["issued"] > DEFAULT_BUDGET):
            raise ValueError(f"Не сходится число заявок за смену {key}.")
        indexed[key] = row
    return indexed


def paired_summary(baseline: list[dict], other: list[dict]) -> dict:
    """Resample whole local dates jointly. Deltas are totals at the same quota.

    Equal issued volume per shift is warranted only when matching_shifts equals
    total_shifts. Never condition the bootstrap sample on matching volumes.
    """
    before, after = _index(baseline), _index(other)
    if not before or before.keys() != after.keys():
        raise ValueError("Для сравнения нужны одни и те же даты, районы и смены.")
    days = sorted({key[0] for key in before})
    areas = {key[1] for key in before}
    if len(before) != len(days) * len(areas) * len(HOURS):
        raise ValueError("Для каждой даты и района нужны все три смены.")
    output = {
        "days": len(days),
        "matching_shifts": sum(before[k]["issued"] == after[k]["issued"] for k in before),
        "total_shifts": len(before),
    }
    for metric in ("early", "no_zero"):
        differences = Counter()
        for key in before:
            differences[key[0]] += after[key][metric] - before[key][metric]
        output[f"delta_{metric}"] = sum(differences.values())
        output[f"interval_{metric}"] = list(interval([differences[day] for day in days]))
    return output
