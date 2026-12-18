'use strict';

(() => {
  const days = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье'];
  const defaults = {
    queens: {time: '09:40', ids: ['0de1f95f-8b1b-4e5e-9eff-73c63265b0ab', '2009671276352543716']},
    manhattan: {time: '10:25', ids: ['66db6aae-0aca-11e7-82f6-3863bb44ef7c', '66dc8f1f-0aca-11e7-82f6-3863bb44ef7c']},
  };

  // Hypothetical stock levels at actual neighboring stations, not live readings.
  const pairs = {
    queens: {time: '18:30', ids: ['cd5e7c3e-c618-416a-ae99-b509bd56e1b2', 'c56739c2-b310-4d73-ab0e-b6036abd9561']},
    manhattan: {time: '08:00', ids: ['66db75cc-0aca-11e7-82f6-3863bb44ef7c', 'ff2869f0-4381-4cf3-863e-a0d776ec53b4']},
  };

  function formQueue(model, history, rows, weekday, time) {
    if (!days[weekday] || !Number.isInteger(weekday) || !/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) {
      throw new Error('Укажите день недели и время в Нью-Йорке.');
    }
    if (!rows.length) throw new Error('Откройте CSV или выберите пример.');
    if (rows.some(row => !Number.isSafeInteger(row.now) || row.now < 0)) {
      throw new Error('Укажите целое число велосипедов от нуля для каждой станции.');
    }
    const hour = Number(time.slice(0, 2));
    const empty = [], low = [], normal = [], seen = new Set();
    for (const {id, name, now, score, status} of history.rank(model, rows, weekday, hour, 'calendar')) {
      if (status === 'ambiguous') throw new Error('Несколько станций «' + name + '». Укажите ID из справочника.');
      if (status !== 'known') throw new Error('В этом районе не найдена станция «' + (name || id) + '». Проверьте название или ID.');
      const station = model.stations[id].name;
      if (seen.has(id)) throw new Error('Станция «' + station + '» указана дважды. Оставьте её один раз.');
      seen.add(id);
      const group = now === 0 ? empty : now === 1 ? low : normal;
      group.push({id, name: station, now, reported: null, score});
    }
    const byName = (a, b) => a.name.localeCompare(b.name, 'en');
    return {empty: empty.sort(byName), low, normal: normal.sort(byName), weekday, hour,
      stamp: days[weekday] + ', ' + time};
  }

  function create(models, history, csv, onChange) {
    const get = id => document.getElementById(id);
    const day = get('history-day'), time = get('history-hour');
    const pair = ['a', 'b'].map(key => ({station: get('station-' + key), bikes: get('bikes-' + key)}));
    const input = get('queue-input'), filename = get('queue-filename'), error = get('queue-error');
    let model, sample, rows = [], pending = 0, fileError = '';
    day.replaceChildren(...days.map((name, i) => new Option(name, String(i))));

    function download(link, text) {
      if (link.href.startsWith('blob:')) URL.revokeObjectURL(link.href);
      link.href = URL.createObjectURL(new Blob([text], {type: 'text/csv;charset=utf-8'}));
    }

    function setZone(zone) {
      model = models[zone];
      const example = defaults[zone];
      day.value = '2';
      time.value = example.time;
      const stations = Object.entries(model.stations).sort((a, b) => a[1].name.localeCompare(b[1].name, 'en'));
      const counts = new Map();
      for (const [, s] of stations) counts.set(s.name, (counts.get(s.name) || 0) + 1);
      const label = (name, id) => counts.get(name) === 1 ? name : name + ' · ' + id.slice(-8);
      pair.forEach(({station, bikes}, i) => {
        station.replaceChildren(...stations.map(([id, s]) => new Option(label(s.name, id), id)));
        station.value = example.ids[i];
        bikes.value = '1';
      });
      const other = stations.filter(([id, s]) => !example.ids.includes(id) && counts.get(s.name) === 1);
      sample = csv.stringify([['Станция', 'Сейчас'], ...example.ids.map(id => [model.stations[id].name, 1]),
        [other[0][1].name, 0], [other[1][1].name, 4]]);
      download(get('queue-template'), sample);
      download(get('queue-catalog'), csv.stringify([['Название', 'ID'], ...stations.map(([id, s]) => [s.name, id])]));
      // A late File.arrayBuffer() must never fill a different district's queue.
      pending++;
      rows = [];
      fileError = filename.textContent = error.textContent = '';
      error.hidden = true;
    }

    function queue(mode) {
      error.hidden = true;
      error.textContent = '';
      try {
        if (mode === 'csv' && fileError) throw new Error(fileError);
        const records = mode === 'manual'
          ? pair.map(({station, bikes}) => ({id: station.value, now: bikes.valueAsNumber}))
          : rows;
        return formQueue(model, history, records, day.selectedIndex, time.value);
      } catch (e) {
        error.textContent = e.message;
        error.hidden = false;
        return null;
      }
    }

    async function importCSV() {
      const file = input.files[0];
      if (!file) return;
      const token = ++pending;
      input.value = '';
      rows = [];
      filename.textContent = file.name;
      fileError = 'Читаем файл…';
      onChange();
      try {
        if (file.size > 2 * 1024 * 1024) throw new Error('Выберите файл не больше 2 МБ.');
        const bytes = await file.arrayBuffer();
        if (token !== pending) return;
        rows = csv.parseSnapshot(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
        fileError = '';
      } catch (e) {
        if (token !== pending) return;
        fileError = e instanceof TypeError ? 'Сохраните CSV в кодировке UTF-8.' : e.message;
      }
      onChange();
    }

    day.addEventListener('change', () => onChange());
    time.addEventListener('input', () => onChange());
    for (const {station, bikes} of pair) {
      station.addEventListener('change', () => onChange());
      bikes.addEventListener('input', () => onChange());
    }
    get('history-now').addEventListener('click', () => {
      const parts = new Intl.DateTimeFormat('en-GB', {
        timeZone: 'America/New_York', weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
      }).formatToParts(new Date());
      const part = key => parts.find(p => p.type === key).value;
      day.value = String(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].indexOf(part('weekday')));
      time.value = part('hour') + ':' + part('minute');
      onChange();
    });
    get('queue-choose').addEventListener('click', () => input.click());
    input.addEventListener('change', importCSV);
    get('queue-sample').addEventListener('click', () => {
      pending++;
      rows = csv.parseSnapshot(sample);
      fileError = '';
      filename.textContent = 'Пример';
      onChange();
    });
    function showPair(zone) {
      const example = pairs[zone];
      day.value = '2';
      time.value = example.time;
      pair.forEach(({station, bikes}, i) => {
        station.value = example.ids[i];
        bikes.value = i === 0 ? '2' : '0';
      });
    }
    return {setZone, queue, showPair};
  }

  const api = {create, formQueue, pairs};
  if (typeof window !== 'undefined') window.CitiBikeInput = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
