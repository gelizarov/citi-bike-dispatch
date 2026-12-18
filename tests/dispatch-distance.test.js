'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {parseLocations, orderEmpty} = require('../dashboard/dispatch-distance.js');

const info = (...stations) => ({data: {stations}});
const point = (station_id, lat = 40.75, lon = -73.9) => ({station_id, lat, lon});

test('Locations require a unique ID and valid numeric coordinates in the NYC region', () => {
  const locations = parseLocations(info(
    point(' good '), point('A'), point(' A ', 40.8), point('A'), point('B'), point('B', null),
    point(' '), point(12), null, point('C', 0, 0), point('D', 40.8, Infinity),
    point('E', '40.7'), point('F', NaN), point('G', -73.8, 40.7),
  ));
  assert.deepEqual(locations, {good: [40.75, -73.9]});
  for (const bad of [null, {}, info(), info(point('A', null)), info(point('A'), point('A'))]) {
    assert.throws(() => parseLocations(bad));
  }
});

test('Longest distance comes first, including alternatives outside the selected district', () => {
  const empty = [{id: 'missing', name: 'A'}, {id: 'west', name: 'B'}, {id: 'north', name: 'C'}];
  const original = structuredClone(empty);
  const snapshot = {stations: {west: [0], north: [0], near: [0], otherDistrict: [1], farther: [7]}};
  const locations = {west: [40.75, -73.901], north: [40.752, -73.9], near: [40.7521, -73.9],
    otherDistrict: [40.75, -73.9], farther: [40.76, -73.91]};
  const ranked = orderEmpty(empty, snapshot, locations);
  assert.deepEqual(ranked, [
    {...empty[2], nearestId: 'otherDistrict', distance: 222},
    {...empty[1], nearestId: 'otherDistrict', distance: 84},
    {...empty[0], nearestId: null, distance: null},
  ]);
  assert.deepEqual(empty, original);
});

test('Zero metres is a real distance, ties use names, and a station cannot be its own alternative', () => {
  const rows = [{id: 'b', name: 'Beta'}, {id: 'a', name: 'Alpha'}, {id: 'c', name: 'Absent'}];
  const snapshot = {stations: {b: [1], a: [0], c: [2]}};
  const here = [40.74, -74];
  const locations = {a: here, b: here};
  assert.deepEqual(orderEmpty([rows[0]], snapshot, locations)[0], {...rows[0], nearestId: null, distance: null});
  snapshot.stations.d = [1];
  locations.d = here;
  assert.deepEqual(orderEmpty(rows, snapshot, locations).map(r => [r.id, r.distance]),
    [['a', 0], ['b', 0], ['c', null]]);
  assert.deepEqual(orderEmpty(rows, snapshot, null).map(r => r.distance), [null, null, null]);
});
