'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const {parse, stringify} = require('../dashboard/batch.js');

const header = 'Станция;Было;Сейчас';

test('Russian header, BOM, blank lines, Excel quoting and zero stock', () => {
  const csv = '\uFEFF\r\n' + header + '\r\n"Парк; ""Мир"""; 2;0\r\n   \r\n Мост ;0; 1';
  assert.deepEqual(parse(csv), [
    {name: 'Парк; "Мир"', before: 2, now: 0},
    {name: 'Мост', before: 0, now: 1},
  ]);
});

test('English headers and station names containing separators and line breaks', () => {
  for (const sep of [',', ';', '\t']) {
    const csv = ['"Station"', 'Before', 'Now'].join(sep) + '\n' + ['"First, Ave\nA;B"', 9, 3].join(sep);
    assert.deepEqual(parse(csv), [{name: 'First, Ave\nA;B', before: 9, now: 3}]);
  }
});

test('invalid headers, missing station names, repeated names and malformed records', () => {
  for (const csv of ['', 'station,now,before\nA,2,1', 'A,2,1']) assert.throws(() => parse(csv), /столбца/);
  assert.throws(() => parse(header + '\n\n'), /хотя бы одну/);
  assert.throws(() => parse(header + '\n ;1;2'), /название/);
  assert.throws(() => parse(header + '\n Мост ;3;2\n\nмост;2;1'), /Строка 4.+строке 2/);
  for (const row of ['A;1', 'A;1;2;3', 'A";1;2', '"A"b;1;2', '"A;1;2']) {
    assert.throws(() => parse(header + '\n' + row), /Строка 2/);
  }
});

test('counts require non-empty non-negative safe integers', () => {
  for (const value of ['', '  ', 'NaN', '1e2', '1.2', '-1', '+2', '0x10', '9007199254740992']) {
    assert.throws(() => parse(header + '\nA;' + value + ';0'), /Было/);
    assert.throws(() => parse(header + '\nA;0;' + value), /Сейчас/);
  }
  assert.equal(parse(header + '\nA;0;9007199254740991')[0].now, Number.MAX_SAFE_INTEGER);
});

test('row limit counts data, excluding the header and blank lines', () => {
  const csv = header + '\n\n' + Array.from({length: 5000}, (_, i) => `A${i};1;2`).join('\n');
  assert.equal(parse(csv).length, 5000);
  assert.throws(() => parse(csv + '\nB;1;2'), /5000/);
});

test('Excel export preserves special characters and neutralizes formulas', () => {
  const name = 'Main "A", West; St';
  const csv = stringify([header.split(';'), [name, 3, 0]]);
  assert.ok(csv.startsWith('\uFEFF' + header + '\r\n'));
  assert.deepEqual(parse(csv), [{name, before: 3, now: 0}]);
  for (const unsafe of ['=1+2', '-2', ' +1', '@A', '\tx', '\r1', '\n1', '＝1', '=SUM(1;2)']) {
    const result = parse(stringify([header.split(';'), [unsafe, 1, 0]]))[0];
    assert.equal(result.name, "'" + unsafe.replace('\r', '\n'));
  }
});

test('one snapshot parses independently from the legacy two-reading CSV', () => {
  const {parseSnapshot} = require('../dashboard/batch.js');
  const actual = [{name: '34 Ave & 83 St', now: 1}, {name: '2009671276352543716', now: 0}];
  for (const heading of ['Станция;Сейчас', 'station,now', 'station\tnow']) {
    const sep = heading.match(/[,;\t]/)[0];
    const single = [heading, ...actual.map(r => [r.name, r.now].join(sep))].join('\r\n');
    assert.deepEqual(parseSnapshot(single), actual);
    assert.throws(() => parse(single));
  }
  assert.throws(() => parseSnapshot('Станция;Сейчас\nа;1\nА;2'), /Строка 3/);
  assert.throws(() => parseSnapshot('station,now\nx,-1'));
  assert.throws(() => parseSnapshot('station,now\nx,1,1'));
  assert.throws(() => parseSnapshot(header + '\nA;1;2'));
});
