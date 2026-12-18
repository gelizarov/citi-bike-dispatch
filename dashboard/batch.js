'use strict';

(() => {
  const maxStations = 5000;
  const headerHint = 'В первой строке нужны три столбца «Станция;Было;Сейчас» или «station,before,now». Сохраните CSV в UTF-8.';

  function* records(text, separator) {
    let fields = [], value = '', quoted = false, closed = false;
    let line = 1, start = 1;
    for (let i = 0; i <= text.length; i++) {
      const ch = text[i] ?? '\n';
      if (quoted) {
        if (ch !== '"') {
          value += ch;
          if (ch === '\n') line++;
        } else if (text[i + 1] === '"') {
          value += '"';
          i++;
        } else {
          quoted = false;
          closed = true;
        }
      } else if (ch === separator || ch === '\n') {
        fields.push(value.trim());
        value = '';
        closed = false;
        if (ch === '\n') {
          if (fields.length > 1 || fields[0]) yield {line: start, fields};
          fields = [];
          start = ++line;
        }
      } else if (ch === '"' && !closed && !value.trim()) {
        quoted = true;
      } else if (ch === '"' || (closed && ch.trim())) {
        throw new Error(`Строка ${line}. Проверьте кавычки вокруг значения.`);
      } else {
        value += ch;
      }
    }
    if (quoted) throw new Error(`Строка ${start}. Закройте кавычки в конце значения.`);
  }

  function count(value, label, line) {
    const n = Number(value);
    if (!/^\d+$/.test(value) || !Number.isSafeInteger(n)) {
      throw new Error(`Строка ${line}. В столбце «${label}» укажите целое число велосипедов от нуля.`);
    }
    return n;
  }

  function read(text, snapshot) {
    const hint = snapshot ? 'Нужны столбцы «Станция;Сейчас» или «station,now» в UTF-8.' : headerHint;
    const separator = text.trimStart().match(/[,;\t]/)?.[0];
    if (!separator) throw new Error(hint);
    const rows = records(text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n'), separator);
    const header = rows.next().value?.fields;
    const labels = snapshot ? ['станция;сейчас', 'station;now'] : ['станция;было;сейчас', 'station;before;now'];
    if (header?.length !== (snapshot ? 2 : 3) || !labels.includes(header.join(';').toLowerCase())) {
      throw new Error(hint);
    }

    const names = new Map(), stations = [];
    for (const {line, fields} of rows) {
      if (stations.length >= maxStations) throw new Error(`Разделите файл на части по ${maxStations} станций или меньше.`);
      if (fields.length !== header.length) {
        throw new Error(snapshot ? `Строка ${line}. Нужны станция и текущий остаток.`
          : `Строка ${line}. Нужны название станции и два количества велосипедов.`);
      }
      const [name, before, now] = fields;
      if (!name) throw new Error(`Строка ${line}. Введите название станции.`);
      const key = name.normalize().toLowerCase();
      if (names.has(key)) throw new Error(`Строка ${line}. Эта станция уже есть в строке ${names.get(key)}.`);
      names.set(key, line);
      if (snapshot) stations.push({name, now: count(fields[1], header[1], line)});
      else stations.push({name, before: count(before, header[1], line), now: count(now, header[2], line)});
    }
    if (!stations.length) throw new Error('Под заголовком добавьте хотя бы одну станцию.');
    return stations;
  }

  function escapeCell(cell) {
    let value = String(cell ?? '');
    // Keep imported names from being interpreted as formulas by spreadsheet apps.
    if (typeof cell === 'string' && /^\s*[=+@\-＝＋＠－\t\r\n]/u.test(value)) value = "'" + value;
    return /[;,\t"\r\n]/.test(value) ? '"' + value.replaceAll('"', '""') + '"' : value;
  }

  function stringify(rows) {
    return '\uFEFF' + rows.map(row => row.map(escapeCell).join(';')).join('\r\n') + '\r\n';
  }

  const csv = {parse: text => read(text, false), parseSnapshot: text => read(text, true), stringify};
  if (typeof window !== 'undefined') window.CitiBikeCSV = csv;
  if (typeof module !== 'undefined' && module.exports) module.exports = csv;
})();
