'use strict';

(() => {
  const lags = [5, 15, 30, 60];
  const variants = ['station', 'calendar', 'full', 'no_station'];
  const missing = {score: null, byStation: null, byClock: null, local: null, trend: null};
  const normal = text => String(text ?? '').trim().normalize().toLowerCase();

  // IDs take precedence over names. A shared station name is not a unique identifier.
  function resolver(model) {
    const ids = new Map(), names = new Map();
    function add(index, value, id) {
      const key = normal(value);
      if (key) index.set(key, index.has(key) ? null : id);
    }
    for (const [id, station] of Object.entries(model.stations)) {
      add(ids, id, id);
      add(names, station.name, id);
    }
    return (value, idOnly = false) => {
      const text = String(value ?? '').trim();
      const key = normal(text);
      const id = Object.hasOwn(model.stations, text) ? text : (idOnly || ids.has(key) ? ids : names).get(key);
      if (id === undefined) return {id: null, status: 'unknown'};
      return {id, status: id === null ? 'ambiguous' : 'known'};
    };
  }

  function resolve(model, nameOrId) {
    return resolver(model)(nameOrId);
  }

  function smooth(counts, prior, weight) {
    const [n, early] = counts ?? [0, 0];
    return (early + weight * prior) / (n + weight);
  }

  // Match Python's compensated sum for floating-point terms (Python 3.12+).
  function mean(values) {
    let sum = 0, correction = 0;
    for (const value of values) {
      const next = sum + value;
      correction += sum >= value ? (sum - next) + value : (value - next) + sum;
      sum = next;
    }
    return values.length ? (sum + correction) / values.length : null;
  }

  // Same one-bike ranking index as citibike.station_history.estimate.
  // The past array contains stocks, not differences. Zero is a valid observation.
  function estimate(model, id, weekday, hour, past = [], variant = 'full') {
    if (!Number.isInteger(weekday) || weekday < 0 || weekday > 6 ||
        !Number.isInteger(hour) || hour < 0 || hour > 23 || !variants.includes(variant)) {
      throw new RangeError('Проверьте день недели, час и режим расчёта.');
    }
    if (!Array.isArray(past) || past.length > lags.length ||
        past.some(n => n != null && (!Number.isSafeInteger(n) || n < 0))) {
      throw new RangeError('Остатки за 5, 15, 30 и 60 минут должны быть целыми числами от нуля или пропусками.');
    }
    const [n, early] = model.totals;
    if (!n) throw new RangeError('Нет проверяемых наблюдений по району.');
    const {weights} = model;
    const station = Object.hasOwn(model.stations, id) ? model.stations[id] : null;
    const prior = early / n;
    const clock = weekday * 24 + hour;
    const period = (weekday >= 5 ? 6 : 0) + Math.floor(hour / 4);
    const byStation = smooth(station?.totals, prior, weights.station);
    const byClock = smooth(model.clock[clock], prior, weights.clock);
    const local = station?.totals[0] && variant !== 'no_station'
      ? smooth(station.local[period], (byStation + byClock) / 2, weights.local)
      : byClock;
    const terms = [];
    past.forEach((previous, i) => {
      if (previous == null) return;
      const key = [period, lags[i], Math.min(previous - 1, 3)].join(':');
      terms.push(smooth(model.trend[key], byClock, weights.trend));
    });
    const trend = mean(terms);
    let score = local;
    if (variant === 'station') score = byStation;
    else if (variant !== 'calendar' && trend !== null) score = (2 * local + trend) / 3;
    return {score, byStation, byClock, local, trend};
  }

  function rank(model, rows, weekday, hour, variant = 'full') {
    const lookup = resolver(model);
    return rows.map(row => {
      const match = row.id == null ? lookup(row.name) : lookup(row.id, true);
      const values = row.now === 1 && match.status === 'known'
        ? estimate(model, match.id, weekday, hour, row.past ?? [row.before], variant)
        : missing;
      return {...row, ...match, ...values};
    }).sort((a, b) => {
      if (a.score === null || b.score === null) return Number(a.score === null) - Number(b.score === null);
      return b.score - a.score || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
    });
  }

  const api = {estimate, resolve, rank};
  if (typeof window !== 'undefined') window.CitiBikeHistory = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
