'use strict';

(() => {
  const radius = 300;
  const minWindows = 5;

  // Same index as citibike.demand.score. Count each available neighboring bike
  // at most once in a historical scenario, starting with the nearest station.
  function estimate(stock, slot, neighbors) {
    if (!slot || slot[0] < minWindows) return null;
    const [windows, starts, ends, histogram] = slot;
    const costs = [0];
    const maxMissing = histogram.length - 1 - stock;
    for (const {metres, bikes} of neighbors) {
      if (metres >= radius || costs.length > maxMissing) break;
      for (let i = 0; i < bikes && costs.length <= maxMissing; i++) {
        costs.push(costs.at(-1) + metres);
      }
    }
    while (costs.length <= maxMissing) costs.push(costs.at(-1) + radius);
    let misses = 0, missing = 0, weighted = 0;
    for (let i = stock + 1; i < histogram.length; i++) {
      misses += histogram[i];
      missing += histogram[i] * (i - stock);
      weighted += histogram[i] * costs[i - stock];
    }
    return {windows, starts, ends, misses, raw: missing / windows,
      score: Number((weighted / (windows * radius)).toFixed(8))};
  }

  function prioritize(queue, profiles, stocks, locations, minute, geo) {
    const rows = [...queue.empty, ...queue.low, ...queue.normal];
    const period = queue.hour * 2 + (minute >= 30 ? 1 : 0);
    const slot = period + (queue.weekday >= 5 ? 48 : 0);
    const options = Object.entries(stocks).filter(([id, bikes]) => bikes > 0 && locations[id]);
    const ranked = rows.map(row => {
      const here = locations[row.id];
      const neighbors = [];
      if (here) {
        for (const [id, bikes] of options) {
          if (id === row.id || Math.abs(here[0] - locations[id][0]) > 0.003) continue;
          const metres = Math.round(geo.metres(here, locations[id]));
          if (metres < radius) neighbors.push({id, bikes, metres});
        }
      }
      neighbors.sort((a, b) => a.metres - b.metres || a.id.localeCompare(b.id));
      const demand = estimate(row.now, profiles[row.id]?.slots[slot], neighbors);
      return {...row, demand, mapped: !!here, nearestId: neighbors[0]?.id ?? null,
        distance: neighbors[0]?.metres ?? null, nearestStock: neighbors[0]?.bikes ?? null,
        localStock: neighbors.reduce((sum, item) => sum + item.bikes, 0)};
    });
    ranked.sort((a, b) => (b.demand?.score ?? -1) - (a.demand?.score ?? -1) ||
      a.now - b.now || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    // Keep the board's three colors. These cutoffs are display choices only.
    const empty = [], low = [], normal = [];
    for (const row of ranked) {
      if (!row.demand) low.push(row);
      else if (row.demand.score >= 0.5) empty.push(row);
      else if (row.demand.score >= 0.1) low.push(row);
      else normal.push(row);
    }
    return {...queue, empty, low, normal, period, pilot: true};
  }

  const api = {prioritize, estimate, radius};
  if (typeof window !== 'undefined') window.CitiBikeDemand = api;
  if (typeof module !== 'undefined') module.exports = api;
})();
