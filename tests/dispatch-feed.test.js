'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {parseStatus, districtQueue, isFresh, ageText, clockPair} = require('../dashboard/dispatch-feed.js');
const history = require('../dashboard/history-risk.js');

const seconds = iso => Date.parse(iso) / 1000;
const ts = seconds('2026-12-09T14:40:00Z');
const row = (id, fields = {}) => ({
  station_id: id, is_installed: 1, is_renting: 1, num_bikes_available: 1, last_reported: ts, ...fields,
});
const feed = (...stations) => ({last_updated: ts, data: {stations}});

test('Freshness uses the source timestamp even after repeated downloads and tolerates small clock skew', () => {
  for (const [age, ok] of [[-121, false], [-120, true], [0, true], [300, true], [301, false]]) {
    assert.equal(isFresh(ts, ts + age), ok);
  }
  for (const invalid of [null, 0, '0', NaN, Infinity, undefined]) {
    assert.equal(isFresh(invalid, ts), false);
    assert.equal(isFresh(ts, invalid), false);
  }
  for (const [age, text] of [[-120, 'только что'], [9, 'только что'], [10, '10 с назад'],
    [45, '45 с назад'], [60, '1 мин назад'], [119, '1 мин назад'], [601, '10 мин назад']]) {
    assert.equal(ageText(ts, ts + age), text);
  }
});

test('The same instant is shown locally and in New York, including DST and midnight', () => {
  const winter = seconds('2026-12-18T09:11:05Z');
  assert.equal(clockPair(winter, 'Europe/Moscow'), '12:11 в Москве · 04:11 в Нью-Йорке');
  assert.equal(clockPair(winter, 'America/New_York'), '04:11 в Нью-Йорке');
  assert.equal(clockPair(winter, 'UTC'), '09:11 у вас · 04:11 в Нью-Йорке');
  assert.equal(clockPair(seconds('2026-07-18T09:11:05Z'), 'Europe/Moscow'), '12:11 в Москве · 05:11 в Нью-Йорке');
  assert.equal(clockPair(seconds('2026-12-31T21:05:00Z'), 'Europe/Moscow'),
    '01.01 00:05 в Москве · 31.12 16:05 в Нью-Йорке');
});

test('Rejects stale, future, malformed or unusable feeds and accepts exact freshness limits', () => {
  const valid = feed(row('A'));
  assert.equal(parseStatus(valid, ts + 300).timestamp, ts);
  assert.equal(parseStatus(valid, ts - 120).timestamp, ts);
  for (const now of [ts + 301, ts - 121, NaN, undefined]) assert.throws(() => parseStatus(valid, now));
  for (const bad of [null, {}, {last_updated: ts}, feed(), feed(row('A', {is_renting: 0})),
    {...valid, last_updated: '2026-12-09T14:40:00'}, {...valid, last_updated: null}]) {
    assert.throws(() => parseStatus(bad, ts));
  }
});

test('Both GBFS formats retain real zeroes and exclude invalid, closed, stale and duplicate stations', () => {
  const data = feed(
    row('zero', {num_bikes_available: 0, last_reported: ts - 600}),
    {station_id: 'v3', is_installed: true, is_renting: true, num_vehicles_available: 3,
      last_reported: '2026-12-09T09:42:00-05:00'},
    row('old', {last_reported: ts - 601}), row('future', {last_reported: ts + 121}),
    row('no-time', {last_reported: null}), row('closed', {is_renting: false}),
    row('off', {is_installed: 0}), row('bad-flag', {is_renting: '0'}),
    row('dup'), row('dup', {num_bikes_available: 0}), row('dup'), row(' '), null,
    ...[undefined, null, '', false, -1, 0.1, '0', NaN].map((n, i) => row(String(i), {num_bikes_available: n})),
  );
  data.last_updated = '2026-12-09T14:40:00Z';
  assert.deepEqual(parseStatus(data, ts), {timestamp: ts, stations: {zero: [0, ts - 600], v3: [3, ts + 120]}});
});

test('Only district stations with one bike get a calendar score, ordered by historical priority', () => {
  const station = (name, early = 0) => ({name, totals: [10, early, 9], local: {2: [10, early, 9]}});
  const model = {
    weights: {station: 40, clock: 100, local: 24}, totals: [60, 10, 54], clock: {},
    stations: {a: station('West'), b: station('East'), c: station('Bay', 1), d: station('Hill', 9),
      e: station('River'), f: station('Park'), absent: station('Missing')},
  };
  const snapshot = {timestamp: ts, stations: {
    a: [0, ts], b: [0, ts], c: [1, ts - 2], d: [1, ts, 40.7, -74], e: [5, ts], f: [3, ts], other: [1, ts],
  }};
  const {empty, low, normal, weekday, hour} = districtQueue(snapshot, model, history);
  assert.deepEqual([weekday, hour], [2, 9]);
  assert.deepEqual(empty.map(r => r.name), ['East', 'West']);
  assert.deepEqual(normal.map(r => r.name), ['Park', 'River']);
  assert.ok([...empty, ...normal].every(r => r.score === null));
  assert.deepEqual(low, ['d', 'c'].map(id => ({
    id, name: model.stations[id].name, now: 1, reported: snapshot.stations[id][1],
    score: history.estimate(model, id, 2, 9, [], 'calendar').score,
  })));
});

test('Queue uses New York business day and hour across midnight and both DST transitions', () => {
  for (const [iso, day, h] of [
    ['2026-03-08T06:59:00Z', 6, 1], ['2026-03-08T07:00:00Z', 6, 3],
    ['2026-11-01T05:30:00Z', 6, 1], ['2026-11-01T06:30:00Z', 6, 1],
    ['2026-12-07T04:59:00Z', 6, 23], ['2026-12-07T05:00:00Z', 0, 0],
  ]) {
    const snapshot = {timestamp: seconds(iso), stations: {outside: [1, ts]}};
    assert.deepEqual(districtQueue(snapshot, {stations: {}}, history),
      {empty: [], low: [], normal: [], weekday: day, hour: h});
  }
});
