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

  const shifts = [0, 8, 16];
  const estimate = ({prior, weight}, {k, n}) => n ? (k + weight * prior) / (n + weight) : prior;
  // Compare complements to preserve exact ties with rank_policy in tune_dispatch.py.
  const passes = (probability, cutoff) => 1 - probability <= 1 - cutoff;

  function eligibleShifts({risk}, scenario) {
    if (scenario.rule === 'none') return [];
    if (scenario.rule !== 'bucket' || !Number.isFinite(scenario.cutoff)) {
      throw new Error('Для этого сценария нет порога риска.');
    }
    return shifts.filter(hour => {
      const groups = risk.groups.filter(group => group.hour === hour);
      // Unseen combinations of four stock levels and two trends use the area prior.
      return groups.some(group => passes(estimate(risk, group), scenario.cutoff)) ||
        (groups.length < 8 && passes(risk.prior, scenario.cutoff));
    });
  }

  function assess(area, scenario, hour, before, now, hours = eligibleShifts(area, scenario)) {
    if (![before, now].every(x => Number.isSafeInteger(x) && x >= 0) || !shifts.includes(hour)) {
      throw new RangeError('Укажите два целых числа от нуля и время замера.');
    }
    if (!now) return {state: 'empty', probability: null};
    const group = area.risk.groups.find(g => g.bikes === Math.min(now, 4) &&
      g.falling === (before > now) && g.hour === hour);
    const {k = 0, n = 0} = group || {};
    const probability = estimate(area.risk, {k, n});
    let state = 'off';
    if (scenario.rule === 'bucket') {
      state = hours.includes(hour) ? (passes(probability, scenario.cutoff) ? 'queue' : 'wait') : 'inactive';
    }
    return {k, n, probability, state};
  }

  function prioritize(rows, area, scenario, hour) {
    const order = {queue: 0, empty: 1, wait: 2, off: 2, inactive: 2};
    const hours = eligibleShifts(area, scenario);
    return rows.map(row => ({...row, ...assess(area, scenario, hour, row.before, row.now, hours)}))
      .sort((a, b) => order[a.state] - order[b.state] || b.probability - a.probability ||
        a.now - b.now || Math.max(0, b.before - b.now) - Math.max(0, a.before - a.now) ||
        a.name.localeCompare(b.name, 'ru'));
  }

  const api = {assess, prioritize, measurements, newYorkTime, eligibleShifts};
  if (typeof window !== 'undefined') window.CitiBikeRisk = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
