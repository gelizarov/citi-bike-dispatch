'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {estimate, prioritize} = require('../dashboard/demand.js');
const geo = require('../dashboard/dispatch-distance.js');
const shift = require('../dashboard/dispatch-shift.js');

const busy = [10, 60, 10, [0, 0, 0, 0, 0, 10]];
const quiet = [10, 1, 0, [9, 1]];
const profile = (index, slot) => ({slots: {[index]: slot}});
const profiles = {a: profile(19, busy), b: profile(19, quiet)};
const positions = {a: [40.72, -74], b: [40.73, -74], outside: [40.7309, -74]};
const queue = {
  weekday: 1, hour: 9, empty: [{id:'b', now:0}], low: [], normal: [{id:'a', now:2}],
};
const rank = (q = queue, mapping = positions, minute = 40) =>
  prioritize(q, profiles, {a:2, b:0, closed:0, outside:8}, mapping, minute, geo);

test('Two remaining at a busy station outrank an empty station with a nearby alternative', () => {
  const result = rank();
  assert.equal(result.empty[0].id, 'a');
  assert.equal(result.empty[0].nearestId, null);
  assert.equal(result.empty[0].demand.score, 3);
  assert.deepEqual(result.normal.map(row => [row.id, row.distance, row.nearestStock]), [['b',100,8]]);
  assert.equal(result.normal[0].demand.score, 0.03333333);
  assert.equal(queue.normal[0].id, 'a');
  assert.equal(queue.empty[0].id, 'b');
  assert.equal(rank(queue, {}).low[0].demand.score, 0.1);
  assert.equal(rank(queue, {}).low[0].mapped, false);
});

test('Do not use the same neighbor bike twice or give credit for a distant bike', () => {
  const slot = [10, 30, 0, [0, 0, 0, 10]];
  const options = [{metres:100,bikes:1}, {metres:200,bikes:1}, {metres:500,bikes:10}];
  const result = estimate(0, slot, options);
  assert.deepEqual([result.score, result.raw, result.misses], [2,3,10]);
  assert.equal(estimate(2,slot,options).score, 0.33333333);
  assert.equal(estimate(3,slot,options).score, 0);
  assert.equal(estimate(0,slot,[{metres:0,bikes:1},{metres:300,bikes:8}]).score, 2);
});

test('Time of day, weekends and missing samples stay separate from a genuine zero', () => {
  assert.equal(estimate(2,null,[]), null);
  assert.equal(estimate(2,[4,0,0,[4]],[]), null);
  assert.equal(estimate(2,[10,0,0,[10]],[]).score, 0);
  assert.equal(rank(queue,positions,29).low[0].demand, null);
  assert.equal(rank(queue,positions,30).empty[0].id, 'a');
  assert.equal(rank({...queue, weekday:5}).low[0].demand, null);
  const weekend = prioritize({...queue,weekday:6,hour:23}, {a:profile(95,busy)}, {}, {}, 59, geo);
  assert.equal(weekend.empty[0].id, 'a');
});

test('Taking a busy station out of the pilot queue keeps it assigned in the original rule', () => {
  const ts = 1796827207, zone = 'queens';
  const tasks = shift.change([], zone, 'a', 'take', ts);
  const model = {stations: {a:{name:'A'}, b:{name:'B'}}};
  assert.equal(shift.group(rank(), tasks, zone, model, ts).empty.length, 0);
  assert.equal(shift.group(queue, tasks, zone, model, ts).active[0].now, 2);
  const sorted = {...queue, pilot:true, normal:[{id:'a', now:3}, {id:'c', now:0}]};
  assert.deepEqual(shift.group(sorted, [], zone, model, ts).normal.map(r=>r.id), ['a','c']);
});

test('Manual example uses actual November profiles, switches priority and preserves the entered stocks', () => {
  const {pairs, formQueue} = require('../dashboard/dispatch-input.js');
  const read = name => JSON.parse(require('node:fs').readFileSync(
    require('node:path').join(__dirname, '../dashboard', name + '.js'), 'utf8').split(' = ', 2)[1].trim().slice(0, -1));
  const models = read('history-data').models, stats = read('demand-data').stations;
  for (const [zone, {ids, time}] of Object.entries(pairs)) {
    const [a,b] = ids;
    const source = formQueue(models[zone], require('../dashboard/history-risk.js'),
      [{id:a,now:2}, {id:b,now:0}], 2, time);
    const ranked = prioritize(source, stats, {[a]:2, [b]:0},
      {[a]:stats[a].location,[b]:stats[b].location}, Number(time.slice(-2)), geo);
    assert.deepEqual([source.empty[0].id, source.normal[0].id], [b,a]);
    assert.deepEqual([ranked.empty[0].id, ranked.normal[0].id], [a,b]);
    assert.equal(ranked.normal[0].distance, zone === 'manhattan' ? 100 : 109);
    if (zone === 'manhattan') {
      assert.equal(ranked.empty[0].demand.score, 1.33333333);
      assert.equal(ranked.normal[0].demand.score, 0.06349206);
    }
  }
});
