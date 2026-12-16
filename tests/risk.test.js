'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {assess, eligibleShifts, prioritize} = require('../dashboard/risk.js');
const {parse, stringify} = require('../dashboard/batch.js');

const dashboard = file => fs.readFileSync(path.join(__dirname, '../dashboard', file), 'utf8');
const {areas} = JSON.parse(dashboard('november.js').split(' = ')[1].trim().slice(0, -1));
const [manhattan, queens] = areas;
const active = area => area.scenarios.find(s => s.rule === 'bucket');

test('Archived station pair uses the fitted groups and includes the exact cutoff', () => {
  const policy = active(manhattan);
  const fall = assess(manhattan, policy, 8, 2, 1);
  assert.equal(fall.state, 'wait');
  assert.equal(fall.n, 1116);
  assert.equal(fall.k, 104);
  assert.equal((100 * fall.probability).toFixed(2), '8.48');
  const steady = assess(manhattan, policy, 8, 1, 1);
  assert.equal(steady.state, 'queue');
  assert.equal((100 * steady.probability).toFixed(2), '11.69');
  assert.equal(assess(queens, active(queens), 8, 1, 1).state, 'queue');
});

test('All 48 groups use the area prior and each scenario applies its own rule', () => {
  for (const area of areas) {
    const {groups, weight, prior} = area.risk;
    assert.equal(groups.length, 24);
    const sum = field => groups.reduce((s, row) => s + row[field], 0);
    assert.equal(prior, sum('k') / sum('n'));
    for (const {bikes, hour, falling, n, k} of groups) {
      const current = bikes === 4 ? 15 : bikes;
      const historical = current + Number(falling);
      for (const policy of area.scenarios) {
        const result = assess(area, policy, hour, historical, current);
        const expected = (k + weight * prior) / (n + weight);
        assert.equal(result.probability, expected);
        const passes = expected + Number.EPSILON >= policy.cutoff;
        const canQueue = groups.some(g => g.hour === hour &&
          (g.k + weight * prior) / (g.n + weight) + Number.EPSILON >= policy.cutoff);
        const state = policy.rule === 'none' ? 'off' : passes ? 'queue' : canQueue ? 'wait' : 'inactive';
        assert.equal(result.state, state);
      }
    }
  }
});

test('A shift below the cutoff is distinct from waiting for a station and disabling all calls', () => {
  for (const area of areas) {
    const policy = active(area);
    assert.deepEqual(eligibleShifts(area, policy), [8]);
    assert.equal(assess(area, policy, 8, 2, 1).state, 'wait');
    assert.equal(assess(area, policy, 16, 1, 1).state, 'inactive');
    assert.equal(assess(area, area.scenarios[0], 16, 1, 1).state, 'off');
    const rows = [...parse(dashboard('example.csv')), {name: 'Empty', before: 1, now: 0}];
    assert.deepEqual(prioritize(rows, area, policy, 0).map(r => r.state), ['empty', 'inactive', 'inactive']);
  }
  assert.deepEqual(eligibleShifts(manhattan, manhattan.scenarios[2]), [8, 16]);
});

test('Unknown combinations can still reach a cutoff equal to the prior', () => {
  const risk = {groups: [], prior: 0.1, weight: 120};
  const policy = {rule: 'bucket', cutoff: risk.prior};
  assert.deepEqual(eligibleShifts({risk}, policy), [0, 8, 16]);
  assert.equal(assess({risk}, policy, 16, 4, 3).state, 'queue');
});

test('The workload target affects the decision, not the forecast', () => {
  const [off, tight, relaxed] = manhattan.scenarios.map(s => assess(manhattan, s, 8, 3, 2));
  assert.equal(off.state, 'off');
  assert.equal(tight.state, 'wait');
  assert.equal(relaxed.state, 'queue');
  assert.equal(tight.probability, relaxed.probability);
});

test('Empty, invalid and unseen inputs do not create spurious predictions', () => {
  const policy = active(manhattan);
  assert.deepEqual(assess(manhattan, policy, 8, 3, 0), {state: 'empty', probability: null});
  for (const input of [-1, 1.2, NaN, Infinity, null]) {
    assert.throws(() => assess(manhattan, policy, 8, input, 1), RangeError);
    assert.throws(() => assess(manhattan, policy, 8, 1, input), RangeError);
  }
  const unseen = {risk: {...manhattan.risk, groups: []}};
  assert.equal(assess(unseen, policy, 8, 2, 1).probability, manhattan.risk.prior);
});

test('Example CSV produces the expected priority list and exports a spreadsheet', () => {
  const rows = [...parse(dashboard('example.csv')), {name: 'Empty', before: 1, now: 0}];
  const result = prioritize(rows, manhattan, active(manhattan), 8);
  assert.deepEqual(result.map(r => [r.name, r.state]), [
    ['Clinton St & Grand St', 'queue'], ['Empty', 'empty'], ['Ave D & E 10 St', 'wait'],
  ]);
  assert.match(stringify(result.map(r => [r.name, r.state])), /Clinton St & Grand St;queue/);
});

const {measurements, newYorkTime} = require('../dashboard/risk.js');

test('Labels and forecast use the last measurement, not the beginning of a shift', () => {
  assert.deepEqual(measurements('13:15', 5), {
    previous: '13:10', latest: '13:15', end: '13:45', shift: 8, previousDay: false, nextDay: false,
  });
  assert.equal(measurements('08:00', 25).previous, '07:35');
  assert.equal(measurements('08:00', 25).shift, 8);
  assert.equal(measurements('07:59', 1).shift, 0);
  assert.equal(measurements('15:59', 5).shift, 8);
  assert.equal(measurements('16:00', 5).shift, 16);
});

test('Measurements wrap at midnight and require a gap from 1 to 25 minutes', () => {
  assert.deepEqual(measurements('00:02', 5), {
    previous: '23:57', latest: '00:02', end: '00:32', shift: 0, previousDay: true, nextDay: false,
  });
  assert.equal(measurements('23:30', 5).nextDay, true);
  assert.equal(measurements('23:30', 5).end, '00:00');
  for (const gap of [0, -1, 26, 2.5, NaN]) assert.equal(measurements('11:59', gap), null);
  for (const time of ['', '24:00', '00:60', '9:40']) assert.equal(measurements(time, 5), null);
});

test('Current time follows New York summer and winter offsets', () => {
  assert.equal(newYorkTime(new Date('2026-07-12T17:15:00Z')), '13:15');
  assert.equal(newYorkTime(new Date('2026-11-10T18:15:13Z')), '13:15');
  assert.equal(newYorkTime(new Date('2026-11-10T05:02:52Z')), '00:02');
});
