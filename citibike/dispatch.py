"""Fit and replay scarce Citi Bike dispatch decisions on archived GBFS snapshots."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from .analytics import ROOT, utc_iso, write_text


RULE_NAMES = {
    "stock": "Текущий остаток",
    "trend": "Остаток и динамика",
    "neighbors": "Остаток, динамика и соседи",
}
BUDGETS = (5, 10, 20)
DEFAULT_BUDGET = 10
SHIFT_HOURS = 8
MIN_LEAD_MIN = 10
COOLDOWN_MIN = 30
UTILITY_GAIN = 9
NEIGHBOR_SCALE = 3
THRESHOLDS = (None, *(n / 4 for n in range(49)))


@dataclass(frozen=True)
class Decision:
    timestamp: int
    day: str
    shift_hour: int
    elapsed: int
    duration: int

    @property
    def shift(self) -> tuple[str, int]:
        return self.day, self.shift_hour

    def released(self, budget: int) -> int:
        return min(budget, 1 + budget * self.elapsed // self.duration)


@dataclass(frozen=True)
class Call:
    decision: Decision
    candidate: dict
    score: float

    def episode_key(self) -> tuple[str, int] | None:
        event_ts = self.candidate["event_ts"]
        if self.candidate["hit"] is True and event_ts is not None:
            return self.candidate["id"], event_ts
        return None

    def outcome(self, min_lead_seconds: int) -> str:
        if self.candidate["hit"] is None:
            return "unknown"
        event = self.episode_key()
        if event is None:
            return "none"
        return "timely" if event[1] - self.decision.timestamp >= min_lead_seconds else "late"


def decision_at(frame: dict, tz: ZoneInfo) -> Decision:
    t = frame["ts"]
    now = datetime.fromtimestamp(t, tz)
    shift_hour = (now.hour // SHIFT_HOURS) * SHIFT_HOURS
    start = now.replace(hour=shift_hour, minute=0, second=0, microsecond=0, fold=0)
    finish = start + timedelta(hours=SHIFT_HOURS)
    start_epoch = int(start.timestamp())
    return Decision(t, frame["day"], shift_hour, t - start_epoch, int(finish.timestamp()) - start_epoch)


def score(rule: str, candidate: dict, horizon_min: int) -> float:
    bikes = candidate["bikes"]
    if rule == "stock":
        return float(bikes)
    projected = max(0.0, bikes - candidate["drop"] * horizon_min / 15)
    if rule == "trend":
        return projected
    alternatives = candidate["alternatives"]
    return projected + NEIGHBOR_SCALE * alternatives / (alternatives + NEIGHBOR_SCALE)


def rank_frames(
    frames: list[dict], decisions: list[Decision], rule: str, horizon_min: int
) -> list[tuple[Decision, list[tuple[float, dict]]]]:
    ranked = []
    for frame, decision in zip(frames, decisions, strict=True):
        candidates = sorted(
            ((score(rule, candidate, horizon_min), candidate) for candidate in frame["candidates"]),
            key=lambda row: (
                row[0], row[1]["bikes"], -row[1]["drop"] if rule != "stock" else 0, row[1]["id"]
            ),
        )
        ranked.append((decision, candidates))
    return ranked


def queue_calls(
    ranked: list[tuple[Decision, list[tuple[float, dict]]]], budget: int, threshold: float | None
) -> list[Call]:
    """Apply live-available scores, quota and cooldown without consulting outcomes."""
    if threshold is None:
        return []
    counts = Counter()
    active_until = {}
    calls = []
    for decision, candidates in ranked:
        if counts[decision.shift] >= decision.released(budget):
            continue
        for risk, candidate in candidates:
            if risk > threshold:
                break
            station_id = candidate["id"]
            if active_until.get(station_id, 0) > decision.timestamp:
                continue
            calls.append(Call(decision, candidate, risk))
            counts[decision.shift] += 1
            active_until[station_id] = decision.timestamp + COOLDOWN_MIN * 60
            break
    return calls


def first_timely_calls(calls: list[Call]) -> dict[tuple[str, int], Call]:
    timely = {}
    for call in calls:
        if call.outcome(MIN_LEAD_MIN * 60) == "timely":
            timely.setdefault(call.episode_key(), call)
    return timely


def fit_cutoff(ranked: list[tuple[Decision, list[tuple[float, dict]]]], budget: int) -> dict:
    """A timely episode is worth nine unsuccessful dispatches; ties favor fewer calls."""
    best = {"threshold": None, "utility": 0, "issued": 0, "timely_caught": 0}
    for threshold in THRESHOLDS[1:]:
        calls = queue_calls(ranked, budget, threshold)
        captured = len(first_timely_calls(calls))
        utility = (UTILITY_GAIN + 1) * captured - len(calls)
        if (utility, -len(calls)) > (best["utility"], -best["issued"]):
            best = {"threshold": threshold, "utility": utility, "issued": len(calls), "timely_caught": captured}
    return best


def observable_episodes(frames: list[dict], episodes: list[dict], horizon_min: int) -> dict:
    potential = set()
    for frame in frames:
        seen_at = frame["ts"]
        for candidate in frame["candidates"]:
            event_ts = candidate["event_ts"]
            if (candidate["hit"] is True and event_ts is not None
                    and MIN_LEAD_MIN * 60 <= event_ts - seen_at <= horizon_min * 60):
                potential.add((candidate["id"], event_ts))
    return {(event["id"], event["ts"]): event for event in episodes if (event["id"], event["ts"]) in potential}


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def summarize(
    calls: list[Call], timely: dict[tuple[str, int], Call], events: dict,
    observed: int, shifts: set[tuple[str, int]], budget: int, threshold: float | None,
) -> dict:
    captured = events.keys() & timely.keys()
    isolated = {key for key, event in events.items() if event["isolated"]}
    outcomes = Counter(call.outcome(MIN_LEAD_MIN * 60) for call in calls)
    by_shift = Counter(call.decision.shift for call in calls)
    leads = [(key[1] - timely[key].decision.timestamp) / 60 for key in captured]
    confirmed = sum(
        events[key]["previous_ts"] - timely[key].decision.timestamp >= MIN_LEAD_MIN * 60
        for key in captured
    )
    verified = len(calls) - outcomes["unknown"]
    return {
        "episodes_observed": observed,
        "episodes_total": len(events),
        "timely_caught": len(captured),
        "recall": ratio(len(captured), len(events)),
        "issued": len(calls),
        "timely_dispatches": outcomes["timely"],
        "late": outcomes["late"],
        "false": outcomes["none"],
        "unknown": outcomes["unknown"],
        "verified": verified,
        "precision": ratio(outcomes["timely"], verified),
        "median_lead_min": median(leads) if leads else None,
        "isolated_total": len(isolated),
        "isolated_caught": len(isolated & captured),
        "confirmed_caught": confirmed,
        "shifts": len(shifts),
        "false_per_shift": ratio(outcomes["none"], len(shifts)),
        "full_budget_shifts": sum(issued == budget for issued in by_shift.values()),
        "threshold": threshold,
    }


def serialize_call(call: Call) -> dict:
    candidate = call.candidate
    event = call.episode_key()
    return {
        **{key: candidate[key] for key in ("id", "bikes", "drop", "alternatives", "unknown_neighbors")},
        "score": round(call.score, 3),
        "result": call.outcome(MIN_LEAD_MIN * 60),
        "event_ts": utc_iso(event[1]) if event else None,
        "lead_min": (event[1] - call.decision.timestamp) / 60 if event else None,
    }


def subset_metrics(
    group: dict, budget: int, rule: str, *, calls: list[Call], timely: dict, threshold: float | None
) -> None:
    group["output"]["metrics"][str(budget)][rule] = summarize(
        calls, timely, group["events"], group["observed"], group["shifts"], budget, threshold
    )


def make_group(decisions: list[Decision], events: dict, episodes: list[dict], key) -> dict:
    return {
        "events": {eid: event for eid, event in events.items() if key(event)},
        "observed": sum(key(event) for event in episodes),
        "shifts": {decision.shift for decision in decisions},
        "output": {"metrics": {str(budget): {} for budget in BUDGETS}},
    }


def run_area(
    area: dict, meta: dict, cutoffs: dict, tz: ZoneInfo, *, include_playback: bool = True
) -> tuple[dict, list]:
    frames = [frame for frame in area["frames"] if frame["split"] == "test"]
    episodes = [event for event in area["episodes"] if event["split"] == "test"]
    decisions = [decision_at(frame, tz) for frame in frames]
    if not frames:
        raise ValueError(f"Area {area['id']} has no evaluation snapshots")
    horizon_min = meta["horizon_min"]
    events = observable_episodes(frames, episodes, horizon_min)
    summary = {"id": area["id"], "name": area["name"], "bbox": area["bbox"], "quality": area["quality"]}
    overall = make_group(decisions, events, episodes, lambda _event: True)
    daily = {
        day: make_group([d for d in decisions if d.day == day], events, episodes, lambda e: e["day"] == day)
        for day in meta["holdout_days"]
    }
    by_shift = {
        hour: make_group(
            [d for d in decisions if d.shift_hour == hour], events, episodes,
            lambda e: decision_at(e, tz).shift_hour == hour,
        )
        for hour in range(0, 24, SHIFT_HOURS)
    }
    playback = {}
    if include_playback:
        playback = {
            frame["ts"]: {
                "ts": utc_iso(frame["ts"]),
                "day": frame["day"],
                "shift": decision.shift_hour,
                "availability": frame["availability"],
                "picks": {str(budget): {} for budget in BUDGETS},
            }
            for frame, decision in zip(frames, decisions, strict=True)
        }
    for rule in RULE_NAMES:
        ranked = rank_frames(frames, decisions, rule, horizon_min)
        for budget in BUDGETS:
            threshold = cutoffs[str(budget)][rule]["threshold"]
            calls = queue_calls(ranked, budget, threshold)
            timely = first_timely_calls(calls)
            if not timely.keys() <= events.keys():
                raise ValueError(f"An observed hit has no eligible episode in {area['id']}")
            subset_metrics(overall, budget, rule, calls=calls, timely=timely, threshold=threshold)
            calls_by_day = defaultdict(list)
            calls_by_shift = defaultdict(list)
            for call in calls:
                calls_by_day[call.decision.day].append(call)
                calls_by_shift[call.decision.shift_hour].append(call)
            for day, group in daily.items():
                subset_metrics(group, budget, rule, calls=calls_by_day[day], timely=timely, threshold=threshold)
            for hour, group in by_shift.items():
                subset_metrics(group, budget, rule, calls=calls_by_shift[hour], timely=timely, threshold=threshold)
            if include_playback:
                calls_by_time = {call.decision.timestamp: serialize_call(call) for call in calls}
                for t, frame in playback.items():
                    frame["picks"][str(budget)][rule] = [calls_by_time[t]] if t in calls_by_time else []
    summary.update(overall["output"])
    summary["daily"] = [{"date": day, **group["output"]} for day, group in daily.items()]
    summary["by_shift"] = [{"hour": hour, **group["output"]} for hour, group in by_shift.items()]
    return summary, list(playback.values())


def validate_external(source: dict, external: dict, areas: list[dict], external_areas: list[dict]) -> None:
    for key in ("timezone", "horizon_min", "radius_m"):
        if source[key] != external[key]:
            raise ValueError(f"External archive must use the same {key} as the March replay")
    if not external["holdout_days"] or min(external["holdout_days"]) <= max(source["holdout_days"]):
        raise ValueError("External validation must start after the March replay")
    if external["development_days"]:
        raise ValueError("All dates in the external archive must be held out")
    bounds = {area["id"]: tuple(area["bbox"]) for area in areas}
    external_bounds = {area["id"]: tuple(area["bbox"]) for area in external_areas}
    if bounds != external_bounds:
        raise ValueError("External validation must use the same geographic study areas")


def run_dispatch(
    meta: dict, areas: list[dict], *, external: tuple[dict, list[dict]] | None = None
) -> tuple[dict, dict]:
    tz = ZoneInfo(meta["timezone"])
    training_area = next(area for area in areas if area["id"] == "manhattan")
    training_frames = [frame for frame in training_area["frames"] if frame["split"] == "dev"]
    if not training_frames:
        raise ValueError("Manhattan has no development snapshots to fit thresholds")
    training_decisions = [decision_at(frame, tz) for frame in training_frames]
    cutoffs = {str(budget): {} for budget in BUDGETS}
    for rule in RULE_NAMES:
        ranked = rank_frames(training_frames, training_decisions, rule, meta["horizon_min"])
        for budget in BUDGETS:
            cutoffs[str(budget)][rule] = fit_cutoff(ranked, budget)
    policy = {
        "shift_hours": SHIFT_HOURS,
        "budgets": BUDGETS,
        "default_budget": DEFAULT_BUDGET,
        "min_lead_min": MIN_LEAD_MIN,
        "cooldown_min": COOLDOWN_MIN,
        "utility_gain": UTILITY_GAIN,
        "neighbor_scale": NEIGHBOR_SCALE,
        "fit_area_id": training_area["id"],
        "rules": [{"id": rule, "name": name} for rule, name in RULE_NAMES.items()],
        "calibration": cutoffs,
    }
    config = {**meta, **policy}
    metrics = {"meta": config, "areas": []}
    dashboard = {"meta": config, "areas": []}
    for area in areas:
        summary, frames = run_area(area, config, cutoffs, tz)
        metrics["areas"].append(summary)
        dashboard["areas"].append({**summary, "stations": area["stations"], "frames": frames})
    if external is not None:
        external_meta, external_areas = external
        validate_external(meta, external_meta, areas, external_areas)
        external_config = {
            **external_meta,
            **policy,
            "calibration_development_days": meta["development_days"],
        }
        validation = {
            "meta": external_config,
            "areas": [run_area(area, external_config, cutoffs, tz, include_playback=False)[0]
                      for area in external_areas],
        }
        metrics["external_validation"] = validation
        dashboard["external_validation"] = validation
    return metrics, dashboard


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "citibike.sqlite")
    parser.add_argument("--external-db", type=Path, help="Optional independent archive for a frozen-policy evaluation.")
    parser.add_argument("--dashboard", type=Path, default=ROOT / "dashboard" / "operations.js")
    parser.add_argument("--metrics", type=Path, default=ROOT / "build" / "dispatch-metrics.json")
    args = parser.parse_args()

    from .study import load_study

    meta, areas = load_study(args.db)
    external = None
    if args.external_db:
        from .study import load_external_study

        external = load_external_study(args.external_db)
    metrics, dashboard = run_dispatch(meta, areas, external=external)
    summary = json.dumps(metrics, ensure_ascii=False, indent=2, allow_nan=False)
    payload = json.dumps(dashboard, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    write_text(args.metrics, f"{summary}\n")
    write_text(args.dashboard, f"window.CITI_BIKE_DISPATCH = {payload};\n")
    print(f"Replay results: {args.metrics}\nDashboard data: {args.dashboard}")


if __name__ == "__main__":
    main()
