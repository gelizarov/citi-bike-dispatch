'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {current, change, group} = require('../dashboard/dispatch-shift.js');
const {districtQueue} = require('../dashboard/dispatch-feed.js');
const {orderEmpty} = require('../dashboard/dispatch-distance.js');
const history = require('../dashboard/history-risk.js');

const now = 1796827207, zone = 'queens';
const model = {stations: {one: {name: 'Station A'}}};
const row = {id: 'one', name: 'Station A', now: 0};
const blank = {empty: [], low: [], normal: []};
const queue = {...blank, empty: [row]};
const take = change([], zone, 'one', 'take', now);

test('A station stays assigned for eight hours, never twice, and is isolated by district', () => {
  assert.deepEqual(change(take, zone, 'one', 'take', now + 10), take);
  assert.equal(group(queue, take, zone, model, now).empty.length, 0);
  assert.equal(group(queue, take, 'manhattan', model, now).empty.length, 1);
  assert.equal(current(take, now + 28799).length, 1);
  assert.deepEqual(current(take, now + 28800), []);
  assert.deepEqual(current([null, {}, ...take], now - 1), []);
});

test('Do not silently lose a task on missing data, increased stock or a new candidate group', () => {
  const see = q => group(q, take, zone, model, now + 10);
  assert.equal(see(blank).active[0].now, null);
  assert.equal(see({...blank, normal: [{...row, now: 3}]}).active[0].now, 3);
  const low = see({...blank, low: [{...row, now: 1, score: 0.1}]});
  assert.equal(low.low.length, 0);
  assert.equal(low.active[0].score, 0.1);
});

test('Completing a check pauses the station for 30 minutes. Releasing it restores it immediately', () => {
  const finished = change(take, zone, 'one', 'finish', now + 5);
  assert.equal(current(take, now)[0].done, undefined);
  const result = group(queue, finished, zone, model, now + 1804);
  assert.deepEqual([result.active.length, result.empty.length, result.finished.length], [0, 0, 1]);
  assert.deepEqual(group(queue, finished, zone, model, now + 1805).empty, [row]);
  assert.deepEqual(change(finished, zone, 'one', 'release', now + 7), []);
  assert.deepEqual(change(take, zone, 'one', 'release', now + 7), []);
});

test('Bundled exercise includes both queues, with geographic order independent of the model score', () => {
  const read = name => JSON.parse(require('node:fs').readFileSync(
    require('node:path').join(__dirname, '../dashboard', name + '.js'), 'utf8').split(' = ', 2)[1].trim().slice(0, -1));
  const data = read('dispatch-sample'), {models} = read('history-data');
  const locations = Object.fromEntries(Object.entries(data.stations).map(([id, s]) => [id, s.slice(2)]));
  const q = districtQueue(data, models.queens, history);
  const first = orderEmpty(q.empty, data, locations)[0];
  assert.deepEqual([first.name, first.distance, first.score], ['99 St & 35 Ave', 339, null]);
  assert.equal(q.low[0].name, '34 Ave & 83 St');
  assert.equal((q.low[0].score * 100).toFixed(2), '16.90');
});

test('Standby counts available stock only and never offers a station that is already assigned', () => {
  const normal = [{id:'a', now:8}, {...row, now:6}, {id:'b', now:2}];
  const result = group({...blank, normal}, take, zone, model, now);
  assert.deepEqual(result.normal.map(r => r.now), [2, 8]);
  assert.equal(result.active[0].now, 6);
  assert.deepEqual(normal.map(r => r.now), [8, 6, 2]);
});
