"""Calibrate a dispatch workload on October data and replay it on November."""

from __future__ import annotations

import argparse
import gc
import json
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .analytics import ROOT, write_text
from .dispatch import (
    COOLDOWN_MIN,
    DEFAULT_BUDGET,
    MIN_LEAD_MIN,
    SHIFT_HOURS,
    THRESHOLDS,
    decision_at,
    first_timely_calls,
    observable_episodes,
    queue_calls,
    rank_frames,
    ratio,
    summarize,
    validate_external,
)
from .study import load_external_study


FALSE_LIMITS = (1, 2, 4)
REFERENCE_THRESHOLD = 1.0
PRIOR_WEIGHT = 120
RULES = {
    "stock": "Остаток",
    "trend": "Остаток и динамика",
    "bucket": "Риск по остатку, динамике и времени смены",
    "none": "Без заявок",
}
OCTOBER_START = date(2026, 10, 12)
NOVEMBER_START = date(2026, 11, 9)
PERIOD_DAYS = 14


def expected_days(start: date) -> list[str]:
    return [(start + timedelta(days=offset)).isoformat() for offset in range(PERIOD_DAYS)]


def validate_dates(meta: dict, start: date) -> None:
    if meta["holdout_days"] != expected_days(start):
        expected = expected_days(start)
        raise ValueError(f"Ожидались полные даты {expected[0]}–{expected[-1]}, получены {meta['holdout_days']}.")


def confirmed(candidate: dict, timestamp: int, events: dict) -> bool:
    if candidate["hit"] is not True:
        return False
    event = events.get((candidate["id"], candidate["event_ts"]))
    return event is not None and event["previous_ts"] - timestamp >= MIN_LEAD_MIN * 60


def bucket(candidate: dict, shift_hour: int) -> tuple[int, bool, int]:
    return min(candidate["bikes"], 4), candidate["drop"] > 0, shift_hour


def fit_risk(frames: list[dict], events: dict, tz: ZoneInfo) -> dict:
    """Keep the counts that determine the model so every estimate can be explained."""
    observed = Counter()
    successes = Counter()
    for frame in frames:
        timestamp = frame["ts"]
        shift_hour = decision_at(frame, tz).shift_hour
        for candidate in frame["candidates"]:
            if candidate["hit"] is None:
                continue
            key = bucket(candidate, shift_hour)
            observed[key] += 1
            successes[key] += confirmed(candidate, timestamp, events)
    if not observed:
        raise ValueError("В первой неделе октября нет проверяемых состояний станций.")
    groups = []
    for key, count in sorted(observed.items()):
        bikes, falling, hour = key
        groups.append({"bikes": bikes, "falling": falling, "hour": hour, "n": count, "k": successes[key]})
    return {
        "prior": sum(successes.values()) / sum(observed.values()),
        "weight": PRIOR_WEIGHT,
        "groups": groups,
    }


def model_from_risk(risk: dict) -> tuple[float, dict]:
    prior, weight = risk["prior"], risk["weight"]
    probabilities = {
        (row["bikes"], row["falling"], row["hour"]): (row["k"] + weight * prior) / (row["n"] + weight)
        for row in risk["groups"]
    }
    return prior, probabilities


def fit_bucket(frames: list[dict], events: dict, tz: ZoneInfo) -> tuple[float, dict]:
    return model_from_risk(fit_risk(frames, events, tz))


def risk_thresholds(model: tuple[float, dict]) -> set[float]:
    prior, probabilities = model
    return {1 - rate for rate in (*probabilities.values(), prior)}


def rank_policy(frames, decisions, rule, horizon, model):
    if rule in ("stock", "trend"):
        ordered = rank_frames(frames, decisions, rule, horizon)
        thresholds = range(1, 13) if rule == "stock" else THRESHOLDS[1:]
        return ordered, thresholds
    prior, probabilities = model
    ordered = []
    for frame, decision in zip(frames, decisions, strict=True):
        candidates = sorted(
            ((1 - probabilities.get(bucket(candidate, decision.shift_hour), prior), candidate)
             for candidate in frame["candidates"]),
            key=lambda row: (row[0], row[1]["bikes"], -row[1]["drop"], row[1]["id"]),
        )
        ordered.append((decision, candidates))
    return ordered, sorted(risk_thresholds(model))


def count_confirmed(calls, events):
    return len({call.episode_key() for call in calls if confirmed(call.candidate, call.decision.timestamp, events)})


def evaluation_data(frames, episodes, tz, horizon):
    if not frames:
        raise ValueError("Нет снимков для выбранного периода.")
    decisions = [decision_at(frame, tz) for frame in frames]
    shifts = {decision.shift for decision in decisions}
    events = observable_episodes(frames, episodes, horizon)
    opportunities = {
        (candidate["id"], candidate["event_ts"])
        for frame in frames
        for candidate in frame["candidates"]
        if confirmed(candidate, frame["ts"], events)
    }
    return decisions, shifts, events, len(opportunities)


def metrics_for(calls, shifts, events, opportunities, observed, threshold):
    metrics = summarize(calls, first_timely_calls(calls), events, observed, shifts, DEFAULT_BUDGET, threshold)
    if metrics["confirmed_caught"] != count_confirmed(calls, events):
        raise ValueError("Число подтверждённых эпизодов расходится с пересчётом.")
    if metrics["confirmed_caught"] > opportunities:
        raise ValueError("Подтверждённых эпизодов больше, чем доступных возможностей предупредить.")
    metrics.update({
        "active_shifts": len({call.decision.shift for call in calls}),
        "confirmed_total": opportunities,
        "confirmed_recall": ratio(metrics["confirmed_caught"], opportunities),
        "confirmed_precision": ratio(metrics["confirmed_caught"], metrics["verified"]),
        "operational_precision": ratio(metrics["confirmed_caught"], metrics["issued"]),
        "issued_per_shift": ratio(metrics["issued"], len(shifts)),
        "without_confirmed_per_shift": ratio(metrics["issued"] - metrics["confirmed_caught"], len(shifts)),
    })
    return metrics


def default_scenario(area):
    """Choose the strictest active October policy without inspecting test outcomes."""
    scenarios = sorted(area["scenarios"], key=lambda item: item["false_limit"])
    return next((row for row in scenarios if row["policy"]["rule"] != "none"), scenarios[0])


def best_policies(frames, episodes, tz, horizon, model):
    decisions, shifts, events, opportunities = evaluation_data(frames, episodes, tz, horizon)
    observed = len(episodes)
    abstain = {"rule": "none", "threshold": None}
    empty = metrics_for([], shifts, events, opportunities, observed, None)
    best = {limit: ((0, 0, 0), abstain, empty) for limit in FALSE_LIMITS}
    for rule in ("stock", "trend", "bucket"):
        ranked, thresholds = rank_policy(frames, decisions, rule, horizon, model)
        for threshold in thresholds:
            calls = queue_calls(ranked, DEFAULT_BUDGET, threshold)
            false = sum(call.candidate["hit"] is False for call in calls)
            if false > max(FALSE_LIMITS) * len(shifts):
                continue
            objective = count_confirmed(calls, events), -false, -len(calls)
            improved = [limit for limit in FALSE_LIMITS if false <= limit * len(shifts)
                        and objective > best[limit][0]]
            if improved:
                metrics = metrics_for(calls, shifts, events, opportunities, observed, threshold)
                for limit in improved:
                    best[limit] = objective, {"rule": rule, "threshold": threshold}, metrics
        del ranked
    return [
        {"false_limit": limit, "policy": best[limit][1], "calibration": {**best[limit][2], "false_limit_met": True}}
        for limit in FALSE_LIMITS
    ]


def fit_october(meta, areas):
    tz = ZoneInfo(meta["timezone"])
    fit_days, selection_days = meta["holdout_days"][:7], meta["holdout_days"][7:]
    boundary = datetime.combine(date.fromisoformat(selection_days[0]), time.min, tz).timestamp()
    # Drop probability-fit exposures whose outcome windows would touch cutoff selection.
    max_fit_timestamp = boundary - 1 - meta["horizon_min"] * 60
    results = {}
    for area in areas:
        bucket_frames = [frame for frame in area["frames"] if frame["day"] in fit_days
                         and frame["ts"] <= max_fit_timestamp]
        bucket_events = {(event["id"], event["ts"]): event for event in area["episodes"]
                         if event["day"] in fit_days}
        risk = fit_risk(bucket_frames, bucket_events, tz)
        model = model_from_risk(risk)
        frames = [frame for frame in area["frames"] if frame["day"] in selection_days]
        episodes = [event for event in area["episodes"] if event["day"] in selection_days]
        scenarios = best_policies(frames, episodes, tz, meta["horizon_min"], model)
        results[area["id"]] = {"name": area["name"], "bbox": area["bbox"], "model": model,
                               "risk": risk, "scenarios": scenarios}
    return results, fit_days, selection_days


def run_november(meta, areas, frozen):
    tz = ZoneInfo(meta["timezone"])
    results = []
    for area in areas:
        model = frozen[area["id"]]["model"]
        frames, episodes = area["frames"], area["episodes"]
        decisions, shifts, events, opportunities = evaluation_data(frames, episodes, tz, meta["horizon_min"])
        if len(shifts) != len(meta["holdout_days"]) * (24 // SHIFT_HOURS):
            raise ValueError(f"В ноябре неполный набор смен для {area['id']}.")
        scenarios = [dict(scenario) for scenario in frozen[area["id"]]["scenarios"]]
        selected = defaultdict(list)
        for scenario in scenarios:
            selected[scenario["policy"]["rule"]].append(scenario)
        baseline = None
        for rule in ("stock", "trend", "bucket", "none"):
            if rule != "stock" and rule not in selected:
                continue
            ranked = [] if rule == "none" else rank_policy(frames, decisions, rule, meta["horizon_min"], model)[0]
            if rule == "stock":
                old = queue_calls(ranked, DEFAULT_BUDGET, REFERENCE_THRESHOLD)
                baseline = metrics_for(old, shifts, events, opportunities, len(episodes), REFERENCE_THRESHOLD)
            for scenario in selected[rule]:
                threshold = scenario["policy"]["threshold"]
                calls = queue_calls(ranked, DEFAULT_BUDGET, threshold)
                row = metrics_for(calls, shifts, events, opportunities, len(episodes), threshold)
                row["false_limit_met"] = row["false"] <= scenario["false_limit"] * len(shifts)
                scenario["test"] = row
            del ranked
        results.append({"id": area["id"], "name": area["name"], "risk": frozen[area["id"]]["risk"],
                        "baseline": baseline, "scenarios": scenarios})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibration-db", type=Path, default=ROOT / "build" / "ctbk.sqlite")
    parser.add_argument("--test-db", type=Path, default=ROOT / "build" / "ctbk-november.sqlite")
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "tuning-metrics.json")
    parser.add_argument("--calibration-only", action="store_true", help="Select thresholds without evaluating November.")
    args = parser.parse_args()
    try:
        october, areas = load_external_study(args.calibration_db)
        validate_dates(october, OCTOBER_START)
        frozen, fit_days, selection_days = fit_october(october, areas)
        areas_for_validation = [{"id": key, "bbox": item["bbox"]} for key, item in frozen.items()]
        del areas
        gc.collect()
        print("Октябрьские пороги зафиксированы.", flush=True)
        metadata = {
            "source_name": october["source_name"],
            "source_url": october["source_url"],
            "timezone": october["timezone"],
            "calibration_days": october["holdout_days"],
            "fit_days": fit_days,
            "threshold_fit_days": selection_days,
            "holdout_days": [],
            "dispatch_cap": DEFAULT_BUDGET,
            "false_limits": FALSE_LIMITS,
            "shift_hours": SHIFT_HOURS,
            "min_lead_min": MIN_LEAD_MIN,
            "horizon_min": october["horizon_min"],
            "cooldown_min": COOLDOWN_MIN,
            "sampling_minutes": october["sampling_minutes"],
            "risk_prior_weight": PRIOR_WEIGHT,
            "baseline": {"rule": "stock", "threshold": REFERENCE_THRESHOLD},
            "rules": [{"id": rule, "name": name} for rule, name in RULES.items()],
        }
        if args.calibration_only:
            results = [{"id": key, "name": item["name"], "risk": item["risk"], "scenarios": item["scenarios"]}
                       for key, item in frozen.items()]
        else:
            november, areas = load_external_study(args.test_db)
            validate_dates(november, NOVEMBER_START)
            validate_external(october, november, areas_for_validation, areas)
            metadata["holdout_days"] = november["holdout_days"]
            results = run_november(november, areas, frozen)
        write_text(args.output, json.dumps({"metadata": metadata, "areas": results}, ensure_ascii=False,
                                          indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Не удалось проверить пороги: {error}\n")
    print(f"Результат сохранён в {args.output}")


if __name__ == "__main__":
    main()
