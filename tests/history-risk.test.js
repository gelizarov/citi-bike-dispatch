'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const {estimate, resolve, rank} = require('../dashboard/history-risk.js');

const station = name => ({name, totals: [40, 12, 19], local: {2: [8, 3, 5], 11: [7, 0, 3]}});
const model = {
  weights: {station: 40, clock: 100, local: 24, trend: 60},
  totals: [1000, 100, 440],
  stations: {
    '10': station('Central'),
    '2': station('CENTRAL'),
    'ab-31': {name: 'River', totals: [10, 0, 5], local: {}},
    '44': {name: 'New', totals: [0, 0, 0], local: {}},
  },
  clock: {11: [50, 20, 32], 167: [20, 1, 7]},
  trend: {'2:5:-1': [20, 8, 12], '2:15:0': [16, 5, 9], '2:30:1': [5, 0, 1],
    '2:60:3': [30, 2, 9], '11:5:0': [36, 9, 20]},
};

test('All ranking variants agree with Python for weekdays, weekends and missing history', () => {
  const cases = [];
  for (const id of ['10', 'ab-31', '44', 'unseen']) {
    for (const [weekday, hour] of [[0, 11], [4, 12], [5, 0], [6, 23]]) {
      for (const past of [[0, 1, 2, 9], [1, null, null, 4], [null, null, null, null]]) {
        for (const variant of ['station', 'calendar', 'full', 'no_station']) {
          cases.push([id, weekday, hour, past, variant]);
        }
      }
    }
  }
  const reference = `
import json, sys
from datetime import datetime, timedelta
from citibike.station_history import estimate, WEIGHTS
model, cases = json.load(sys.stdin)
assert model["weights"] == WEIGHTS
scores = []
for sid, day, hour, past, variant in cases:
    when = datetime(2026, 10, 12, hour) + timedelta(days=day)
    changes = [n - 1 if n is not None else None for n in past]
    c = dict(id=sid, bikes=1, elapsed=300, delta=changes[0],
             drop15=changes[1], drop30=changes[2], drop60=changes[3])
    scores.append(estimate(model, c, when, variant))
print(json.dumps(scores))
`;
  const expected = JSON.parse(execFileSync(process.platform === 'win32' ? 'python' : 'python3',
    ['-B', '-c', reference], {cwd: path.join(__dirname, '..'), encoding: 'utf8', input: JSON.stringify([model, cases])}));
  cases.forEach((args, index) => {
    const {score} = estimate(model, ...args);
    assert.ok(Math.abs(score - expected[index]) < 1e-14, JSON.stringify(args));
  });
});

test('One-bike score distinguishes a previous zero, a missing reading and large drops', () => {
  const base = estimate(model, '10', 0, 11, [null, null, null, null]);
  assert.equal(base.byStation, 0.2);
  assert.equal(base.byClock, 0.2);
  assert.equal(base.local, (3 + 24 * 0.2) / 32);
  assert.equal(base.trend, null);
  assert.equal(base.score, base.local);
  assert.equal(estimate(model, '10', 0, 11, [0]).trend, (8 + 60 * 0.2) / 80);
  assert.equal(estimate(model, '10', 0, 11, [null, null, null, 99]).trend, (2 + 60 * 0.2) / 90);
});

test('Identification by exact ID or unique case-insensitive name never guesses duplicates', () => {
  assert.deepEqual(resolve(model, '  RIVER  '), {status: 'known', id: 'ab-31'});
  assert.deepEqual(resolve(model, 'AB-31'), {status: 'known', id: 'ab-31'});
  assert.deepEqual(resolve(model, 'central'), {status: 'ambiguous', id: null});
  for (const value of ['constructor', '__proto__', 'missing', null]) {
    assert.deepEqual(resolve(model, value), {status: 'unknown', id: null});
  }
});

test('Rank orders exact ties by string ID, keeps unmatched and out-of-scope rows unscored', () => {
  const rows = [
    {name: 'Central', now: 1, before: 2},
    {name: 'River', now: 1, before: 4, past: [0, 1, 2, 9]},
    {name: 'River', now: 0, before: 2},
    {name: 'River', now: 2, before: 3},
    {name: 'River', id: 'missing', now: 1, before: 2},
    {name: 'Central', id: '2', now: 1, before: 0},
    {name: 'Central', id: '10', now: 1, before: 0, label: 'extra'},
  ];
  const copy = structuredClone(rows);
  const ranked = rank(model, rows, 0, 11);
  assert.deepEqual(ranked.slice(0, 3).map(row => row.id), ['10', '2', 'ab-31']);
  assert.equal(ranked[0].label, 'extra');
  assert.equal(ranked[0].trend, estimate(model, '10', 0, 11, [0]).trend);
  assert.equal(ranked[2].score, estimate(model, 'ab-31', 0, 11, [0, 1, 2, 9]).score);
  assert.deepEqual(ranked.slice(3).map(row => row.status), ['ambiguous', 'known', 'known', 'unknown']);
  assert.ok(ranked.slice(3).every(row => row.score === null && row.trend === null));
  assert.deepEqual(rows, copy);
});

test('Rejects invalid clocks, modes, past observations and empty calibration sets', () => {
  for (const args of [[7, 12, []], [1, 24, []], [1.5, 12, []], [1, 6, [], 'invalid'], [1, 6, [-1]],
    [1, 6, [NaN]], [1, 6, [1.5]], [1, 6, [0, 1, 2, 3, 4]]]) {
    assert.throws(() => estimate(model, '2', ...args), RangeError);
  }
  assert.throws(() => estimate({...model, totals: [0, 0, 0]}, '2', 4, 11, []), RangeError);
});

test('all four archived examples use the frozen historical counts and the published scores', () => {
  const {readFileSync} = require('node:fs');
  const read = file => readFileSync(path.join(__dirname, '..', file), 'utf8');
  const data = JSON.parse(read('dashboard/history-data.js').split(' = ', 2)[1].trim().slice(0, -1));
  assert.deepEqual(data.summary, JSON.parse(read('reports/station_results.json')));
  const {parseSnapshot} = require('../dashboard/batch.js');
  const queens = data.models.queens;
  const variant = data.summary.selected;
  assert.equal(variant, 'calendar');
  const pair = parseSnapshot(read('dashboard/priority-example.csv'));
  const early = rank(queens, pair, 2, 9, variant);
  assert.deepEqual(early.map(r => [r.name, (100 * r.score).toFixed(2)]),
    [['34 Ave & 83 St', '16.90'], ['35 St & 30 Ave', '12.43']]);
  assert.deepEqual(queens.stations[early[0].id].local[2], [311, 54, 175]);
  const noon = rank(queens, ['28 Ave & 44 St', '43 St & Skillman Ave'].map(name => ({name, now: 1})), 2, 12, variant);
  assert.deepEqual(noon.map(r => [r.name, (100 * r.score).toFixed(2)]),
    [['43 St & Skillman Ave', '13.69'], ['28 Ave & 44 St', '12.88']]);
  const manhattan = data.models.manhattan;
  for (const [hour, ids, expected] of [
    [10, ['66db6aae-0aca-11e7-82f6-3863bb44ef7c', '66dc8f1f-0aca-11e7-82f6-3863bb44ef7c'],
      [['1 Ave & E 18 St', '19.21'], ['E 2 St & Ave B', '14.92']]],
    [12, ['2263851393248119436', '66dbecd0-0aca-11e7-82f6-3863bb44ef7c'],
      [['E 9 St & Ave C', '13.95'], ['6 Ave & W 9 St', '11.49']]],
  ]) {
    const ranked = rank(manhattan, ids.map(id => ({id, now: 1})), 2, hour, variant);
    assert.deepEqual(ranked.map(r => [manhattan.stations[r.id].name, (100 * r.score).toFixed(2)]), expected);
  }
  assert.equal(resolve(manhattan, 'Clinton St & Grand St').status, 'ambiguous');
});
