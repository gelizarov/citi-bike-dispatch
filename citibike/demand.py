"""Experimental, interpretable dispatcher priority. No supervised learning."""

import json
from collections.abc import Iterable
from math import floor

from .analytics import ROOT, distance_m

RADIUS_M = 300
MIN_WINDOWS = 5


def load_profiles() -> dict:
    source = (ROOT / 'dashboard' / 'demand-data.js').read_text(encoding='utf-8')
    return json.loads(source.removeprefix('window.CITI_DEMAND = ').strip().removesuffix(';'))['stations']


def metres(point1, point2) -> int:
    a, b = (dict(zip(('lat', 'lon'), p)) for p in (point1, point2))
    return floor(distance_m(a, b) + 0.5)


def score(stock: int, slot: list | None, neighbors: Iterable[tuple[int, int]], radius: int = RADIUS_M) -> float | None:
    """Mean distance-weighted shortage over similar historical half-hours.

    Each additional bike needed costs 1 point if unavailable nearby, or d/radius
    for the closest remaining alternative. A neighboring bike is only used once
    per scenario. This is a ranking index, not a count of lost rentals.
    """
    if stock < 0 or radius <= 0:
        raise ValueError('Остаток не может быть отрицательным, радиус должен быть положительным.')
    if not slot or slot[0] < MIN_WINDOWS:
        return None
    n, _, _, histogram = slot
    if sum(histogram) != n or any(v < 0 for v in histogram):
        raise ValueError('Частоты не соответствуют числу наблюдений.')
    # Cost for a shortage of k bikes is the sum of the k cheapest alternatives.
    costs = [0]
    max_missing = len(histogram) - 1 - stock
    for distance, bikes in sorted(neighbors):
        if distance >= radius or len(costs) > max_missing:
            break
        for _ in range(min(bikes, max_missing + 1 - len(costs))):
            costs.append(costs[-1] + distance)
    while len(costs) <= max_missing:
        costs.append(costs[-1] + radius)
    total = sum(count * costs[max(0, peak - stock)] for peak, count in enumerate(histogram))
    return round(total / (n * radius), 8)
