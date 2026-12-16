'use strict';

(() => {
  // All times are local to the service area. The later observation selects the shift.
  function measurements(clock, gap) {
    if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(clock) || !Number.isInteger(gap) || gap < 1 || gap > 25) {
      return null;
    }
    const [hour, minute] = clock.split(':').map(Number);
    const latest = hour * 60 + minute;
    function format(minutes) {
      const wrapped = (minutes + 1440) % 1440;
      return String(Math.floor(wrapped / 60)).padStart(2, '0') + ':' + String(wrapped % 60).padStart(2, '0');
    }
    return {
      previous: format(latest - gap), latest: clock, end: format(latest + 30),
      previousDay: latest < gap, nextDay: latest + 30 >= 1440, shift: Math.floor(hour / 8) * 8,
    };
  }

  function newYorkTime(date = new Date()) {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).format(date);
  }

  // Same groups and comparison as model_from_risk and rank_policy in tune_dispatch.py.
  function assess(area, scenario, hour, before, now) {
    if (![before, now].every(x => Number.isSafeInteger(x) && x >= 0) || ![0, 8, 16].includes(hour)) {
      throw new RangeError('Укажите два целых числа от нуля и время замера.');
    }
    if (!now) return {state: 'empty', probability: null};
    const {prior, groups, weight} = area.risk;
    const group = groups.find(g => g.bikes === Math.min(now, 4) &&
      g.falling === (before > now) && g.hour === hour);
    const {k = 0, n = 0} = group || {};
    const probability = n ? (k + weight * prior) / (n + weight) : prior;
    let state = 'off';
    if (scenario.rule === 'bucket' && Number.isFinite(scenario.cutoff)) {
      // Comparing the complements preserves exact ties at the Python cutoff.
      state = 1 - probability <= 1 - scenario.cutoff ? 'queue' : 'wait';
    } else if (scenario.rule !== 'none') {
      throw new Error('Для этого сценария нет порога риска.');
    }
    return {k, n, probability, state};
  }

  function prioritize(rows, area, scenario, hour) {
    const order = {queue: 0, empty: 1, wait: 2, off: 2};
    return rows.map(row => ({...row, ...assess(area, scenario, hour, row.before, row.now)}))
      .sort((a, b) => order[a.state] - order[b.state] || b.probability - a.probability ||
        a.now - b.now || Math.max(0, b.before - b.now) - Math.max(0, a.before - a.now) ||
        a.name.localeCompare(b.name, 'ru'));
  }

  if (typeof window !== 'undefined') window.CitiBikeRisk = {assess, prioritize, measurements, newYorkTime};
  if (typeof module !== 'undefined' && module.exports) module.exports = {assess, prioritize, measurements, newYorkTime};
})();
