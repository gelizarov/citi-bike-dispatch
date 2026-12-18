'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const history = require('../dashboard/history-risk.js');
const csv = require('../dashboard/batch.js');
const {formQueue} = require('../dashboard/dispatch-input.js');

const read = file => fs.readFileSync(path.join(__dirname, '../dashboard', file), 'utf8');
const {queens, manhattan} = JSON.parse(read('history-data.js').split(' = ', 2)[1].trim().slice(0, -1)).models;
const pair = csv.parseSnapshot(read('priority-example.csv'));

test('Manual IDs and CSV names yield the same ranked queue with no invented timestamps', () => {
  const csvQueue = formQueue(queens, history, pair, 2, '09:40');
  const manual = pair.map(row => ({id: history.resolve(queens, row.name).id, now: 1}));
  assert.deepEqual(formQueue(queens, history, manual, 2, '09:40'), csvQueue);
  assert.equal(csvQueue.stamp, 'Среда, 09:40');
  assert.deepEqual(csvQueue.low.map(r => [r.name, (r.score * 100).toFixed(2), r.reported]),
    [['34 Ave & 83 St', '16.90', null], ['35 St & 30 Ave', '12.43', null]]);
});

test('Only the one-bike group is scored; empty and other stations keep their actual count', () => {
  const rows = csv.parseSnapshot('station,now\n35 St & 30 Ave,0\n34 Ave & 83 St,1\n28 Ave & 44 St,4');
  const result = formQueue(queens, history, rows, 6, '00:01');
  assert.equal(result.stamp, 'Воскресенье, 00:01');
  assert.deepEqual([result.weekday, result.hour], [6, 0]);
  assert.deepEqual([result.empty, result.low, result.normal].map(group => group.map(r => r.now)), [[0], [1], [4]]);
  assert.equal(result.empty[0].score, null);
  assert.equal(result.normal[0].score, null);
  assert.equal(result.low[0].score, history.estimate(queens, result.low[0].id, 6, 0, [], 'calendar').score);
});

test('Unknown, ambiguous and duplicate stations are never silently dropped or matched', () => {
  const queue = rows => formQueue(manhattan, history, rows, 2, '10:25');
  assert.throws(() => queue(pair), /не найдена/);
  assert.throws(() => queue([{name: 'Clinton St & Grand St', now: 0}]), /Укажите ID/);
  const a = {name: 'E 2 St & Ave B', now: 1};
  const b = {name: history.resolve(manhattan, a.name).id, now: 5};
  assert.throws(() => queue([a, b]), /дважды/);
});

test('Missing or invalid inputs cannot be treated as an empty station or midnight', () => {
  const queue = (records, weekday = 0, time = '10:25') => formQueue(queens, history, records, weekday, time);
  assert.throws(() => queue([]), /CSV/);
  for (const now of [-1, NaN, 1.5, null, '', Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => queue([{...pair[0], now}]), /целое число/);
  }
  for (const [weekday, time] of [[-1, '12:00'], [7, '00:00'], [0, '24:00'], [3, '12:60'], [0, '']]) {
    assert.throws(() => queue(pair, weekday, time), /день недели/);
  }
});
