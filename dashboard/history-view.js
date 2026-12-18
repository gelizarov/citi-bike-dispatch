'use strict';

(() => {
  const get = id => document.getElementById(id);
  const dataset = window.CITI_STATIONS;
  const history = window.CitiBikeHistory;
  const csv = window.CitiBikeCSV;
  if (!dataset || !history || !csv?.parseSnapshot || dataset.summary.selected !== 'calendar') {
    get('nav-priority').hidden = true;
    return;
  }
  const {models, summary} = dataset;
  const area = get('history-area'), day = get('history-day'), time = get('history-hour');
  const first = get('station-a'), second = get('station-b');
  const days = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье'];
  const model = () => models[area.value];
  const hour = () => Number(time.value.slice(0, 2));
  const period = () => (Number(day.value) >= 5 ? 6 : 0) + Math.floor(hour() / 4);
  const number = (n, digits = 2) => n.toFixed(digits).replace('.', ',');
  const points = score => number(100 * score);
  const pad = n => String(n).padStart(2, '0');
  const examples = {
    queens: {
      district: 'Куинс', date: '9 декабря',
      cases: [
        {time: '09:40', ids: ['0de1f95f-8b1b-4e5e-9eff-73c63265b0ab', '2009671276352543716'],
          outcome: 'К 10:00 на 34 Ave & 83 St закончились велосипеды. На 35 St & 30 Ave в это время их было два.'},
        {time: '12:00', ids: ['00284700-9d22-42ce-8485-113fed9879c1', '41495491-5d89-4e14-aab9-c3db04aad399'],
          outcome: 'В 12:25 опустела 28 Ave & 44 St. На выбранной моделью 43 St & Skillman Ave оставались два велосипеда.'},
      ],
    },
    manhattan: {
      district: 'Нижний Манхэттен', date: '16 декабря',
      cases: [
        {time: '10:25', ids: ['66db6aae-0aca-11e7-82f6-3863bb44ef7c', '66dc8f1f-0aca-11e7-82f6-3863bb44ef7c'],
          outcome: 'В 10:45 на 1 Ave & E 18 St не осталось велосипедов. На E 2 St & Ave B их было два.'},
        {time: '12:00', ids: ['2263851393248119436', '66dbecd0-0aca-11e7-82f6-3863bb44ef7c'],
          outcome: 'В 12:20 опустела 6 Ave & W 9 St. На выбранной моделью E 9 St & Ave C оставался один велосипед.'},
      ],
    },
  };
  const archive = () => examples[area.value];
  let activeCase = 0;
  let batch = false, records = [], queue = [], limit = 20, filename = '', loadId = 0;
  let usingSample = false;
  let labels, sample;

  function element(tag, text) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    return node;
  }

  function showPage() {
    const id = location.hash.slice(1);
    if (id === 'content' && get('nav-overview').hasAttribute('aria-current')) return;
    const legacy = !!id && get('overview').contains(get(id));
    get('overview').hidden = !legacy;
    get('priority').hidden = legacy;
    for (const [link, active] of [['nav-priority', !legacy], ['nav-overview', legacy]]) {
      if (active) get(link).setAttribute('aria-current', 'page');
      else get(link).removeAttribute('aria-current');
    }
    if (id && get(id)) get(id).scrollIntoView();
  }

  function download(link, body) {
    if (link.href.startsWith('blob:')) URL.revokeObjectURL(link.href);
    link.href = URL.createObjectURL(new Blob([body], {type: 'text/csv;charset=utf-8'}));
  }

  function selectArea() {
    if (batch) activeCase = null;
    const example = archive().cases[activeCase ?? 0];
    if (activeCase !== null) time.value = example.time;
    const {ids} = example;
    const stations = Object.entries(model().stations).sort((a, b) => a[1].name.localeCompare(b[1].name, 'en'));
    const counts = new Map();
    for (const [, s] of stations) counts.set(s.name, (counts.get(s.name) || 0) + 1);
    labels = new Map(stations.map(([id, s]) => [id, counts.get(s.name) > 1 ? s.name + ' · ' + id.slice(-8) : s.name]));
    for (const select of [first, second]) {
      select.replaceChildren(...Array.from(labels, ([id, name]) => new Option(name, id)));
    }
    first.value = ids[0];
    second.value = ids[1];
    const other = stations.filter(([id, s]) => !ids.includes(id) && counts.get(s.name) === 1).slice(0, 2);
    sample = csv.stringify([['Станция', 'Сейчас'], ...ids.map(id => [labels.get(id), 1]),
      [other[0][1].name, 0], [other[1][1].name, 4]]);
    download(get('queue-template'), sample);
    download(get('queue-catalog'), csv.stringify([['Название', 'ID'], ...stations.map(([id, s]) => [s.name, id])]));
    get('queue-error').hidden = true;
    if (usingSample) records = csv.parseSnapshot(sample);
    review();
    refresh();
  }

  function useCase(index) {
    activeCase = index;
    const example = archive().cases[index];
    day.value = '2';
    time.value = example.time;
    [first.value, second.value] = example.ids;
    setMode(false);
    get('priority').scrollIntoView();
  }

  function editSelection() {
    activeCase = null;
    refresh();
  }

  function setMode(useBatch) {
    batch = useBatch;
    get('pair-fields').hidden = batch;
    get('queue-fields').hidden = !batch;
    get('pair-mode').setAttribute('aria-pressed', String(!batch));
    get('queue-mode').setAttribute('aria-pressed', String(batch));
    refresh();
  }

  function stationLine(row) {
    const station = model().stations[row.id];
    const [n, k, zero] = station.local[period()] || [0, 0, 0];
    const wrap = element('div'), head = element('div');
    wrap.className = 'station-line';
    const value = element('strong', points(row.score));
    value.append(element('small', ' / 100'));
    head.append(element('b', labels.get(row.id)), value);
    wrap.append(head);
    if (!station.totals[0]) {
      wrap.append(element('p', 'Нет замеров с одним велосипедом. Балл взят по району.'));
    } else if (!n) {
      wrap.append(element('p', 'В это время замеров нет. Учтены другие часы станции и данные района.'));
    } else {
      wrap.append(element('p', 'Станция опустела за полчаса в ' + zero + ' из ' + n +
        ' наблюдений. Времени на реакцию хватало в ' + k + ' из ' + n + '.'));
      if (n < model().weights.local) wrap.append(element('small', 'Мало наблюдений. На балл сильнее влияют другие часы и район.'));
    }
    get('priority-pair').append(wrap);
    const calc = element('p');
    calc.append(element('b', labels.get(row.id)), element('br'));
    const prior = (row.byStation + row.byClock) / 2;
    const [measured, loss] = station.loss15;
    if (!station.totals[0]) {
      calc.append('Среднее по району в этот день и час после сглаживания даёт ' + points(row.byClock) + ' балла.');
    } else {
      calc.append('P = (' + number(row.byStation, 5) + ' + ' + number(row.byClock, 5) + ') / 2 ≈ ' +
        number(prior, 5), element('br'), '100 × (' + k + ' + 24 × ' + number(prior, 5) +
        ') / (' + n + ' + 24) ≈ ' + points(row.score));
      if (measured) calc.append(element('br'), 'За 15 минут до замера с одним велосипедом запас сокращался в среднем на ' +
        number(loss / measured) + ' велосипеда. Рост считали нулевым снижением. В балл эта величина не входит.');
    }
    get('priority-calcs').append(calc);
  }

  function status(row) {
    if (row.now === 0) return 'Уже пусто';
    if (row.now > 1) return 'Больше одного';
    if (row.status === 'ambiguous') return 'Нужен ID';
    if (row.status === 'unknown') return 'Нет в районе';
    return model().stations[row.id].totals[0] ? 'По истории' : 'Только район';
  }

  function table() {
    const body = get('queue-body');
    body.replaceChildren();
    for (const row of queue.slice(0, limit)) {
      const tr = element('tr');
      if (row.now === 0) tr.dataset.state = 'empty';
      for (const item of [labels.get(row.id) || row.name, row.now, row.score == null ? '—' : points(row.score), status(row)]) {
        tr.append(element('td', item));
      }
      body.append(tr);
    }
    get('queue-more').hidden = limit >= queue.length;
  }

  function renderList() {
    const stamp = days[day.value] + ', ' + time.value;
    get('queue-source').textContent = filename + ' · ' + model().name + ' · ' + stamp +
      '. Сортировка только для станций с одним велосипедом. Пустые проверьте отдельно.';
    get('priority-list').hidden = get('queue-link').hidden = false;
    table();
    download(get('queue-export'), csv.stringify([
      ['Ввод', 'Станция', 'ID', 'Район', 'День недели', 'Время Нью-Йорка', 'Сейчас', 'Балл из 100', 'Статус'],
      ...queue.map(r => [r.name, labels.get(r.id), r.id, model().name, days[day.value], time.value,
        r.now, r.score == null ? '' : points(r.score), status(r)]),
    ]));
  }

  function refresh() {
    const caption = get('priority-caption'), name = get('priority-name'), why = get('priority-why');
    caption.textContent = batch ? 'Оценка списка' : 'Сравнение';
    get('priority-list').hidden = get('queue-link').hidden = get('priority-math').hidden = true;
    get('priority-pair').replaceChildren();
    get('priority-calcs').replaceChildren();
    why.textContent = get('priority-note').textContent = '';
    get('actual-outcome').hidden = true;
    get('actual-outcome').open = false;
    if (!time.value) {
      name.textContent = 'Укажите время замера';
      return;
    }
    if (!batch && first.value === second.value) {
      name.textContent = 'Выберите две разные станции';
      return;
    }
    if (batch && !records.length) {
      name.textContent = 'Загрузите список станций';
      why.textContent = 'Покажем, кого проверить первым. Попробовать без файла можно на примере.';
      return;
    }
    const rows = batch ? records : [first, second].map(select => ({id: select.value, now: 1}));
    queue = history.rank(model(), rows, Number(day.value), hour(), summary.selected);
    const eligible = queue.filter(r => r.score != null);
    if (batch) {
      const seen = new Set();
      for (const row of queue) {
        if (row.id && seen.has(row.id)) {
          name.textContent = 'Станция указана дважды';
          why.textContent = labels.get(row.id) + ' встречается и по имени, и по ID. Оставьте одну строку.';
          return;
        }
        seen.add(row.id);
      }
      renderList();
      why.textContent = 'В очереди ' + eligible.length + ' из ' + rows.length + '. Уже пустых станций — ' +
        queue.filter(r => r.now === 0).length + '. Не удалось сопоставить при остатке 1 — ' +
        queue.filter(r => r.now === 1 && !r.id).length + '.';
    }
    if (!eligible.length) {
      name.textContent = 'Нет станций для сравнения';
      return;
    }
    const tie = eligible.length > 1 && eligible[0].score === eligible[1].score;
    caption.textContent = tie ? 'Одинаковый балл' : 'Первая по баллу';
    name.textContent = tie ? 'У лидеров равный приоритет' : labels.get(eligible[0].id);
    const example = !batch && day.value === '2' && archive().cases.find(c =>
      c.time === time.value && c.ids.includes(first.value) && c.ids.includes(second.value));
    if (!batch) {
      if (example) {
        why.textContent = 'Замер ' + archive().date + ' 2026 года в ' + time.value + '. ' + archive().district + ', Нью-Йорк.';
        get('actual-text').textContent = example.outcome;
        get('actual-outcome').hidden = false;
      } else if (tie) why.textContent = 'По истории нельзя выделить одну станцию. Уточните обстановку на месте.';
      else why.textContent = 'В похожих условиях здесь чаще удавалось заметить нехватку велосипедов заранее.';
    }
    for (const row of eligible.slice(0, 2)) stationLine(row);
    const start = Math.floor(hour() / 4) * 4;
    get('priority-note').textContent = 'В расчёте 42 дня с октября по 6 декабря. Выбраны ' +
      (Number(day.value) >= 5 ? 'выходные' : 'будни') + ', ' + pad(start) + ':00–' + pad(start + 4) +
      ':00. На реакцию нужно хотя бы 10 минут.';
    get('priority-math').hidden = false;
  }

  async function importFile() {
    const input = get('queue-input');
    const file = input.files[0];
    if (!file) return;
    const token = ++loadId;
    input.value = '';
    get('queue-error').hidden = true;
    records = [];
    filename = '';
    usingSample = false;
    refresh();
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error('Выберите файл не больше 2 МБ.');
      const text = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
      if (token !== loadId) return;
      records = csv.parseSnapshot(text);
      filename = file.name;
      limit = 20;
    } catch (error) {
      if (token !== loadId) return;
      get('queue-error').textContent = error instanceof TypeError ? 'Сохраните файл в кодировке UTF-8.' : error.message;
      get('queue-error').hidden = false;
    }
    refresh();
  }

  function review() {
    const {district, date, cases} = archive();
    const {results, comparison, reverse, testStations, choices} = summary.areas[area.value];
    const {stock: base, calendar: chosen} = results;
    const signed = n => n > 0 ? '+' + n : String(n).replace('-', '−');
    const interval = comparison.interval_early.map(signed);
    const period = district + ' · 7–16 декабря 2026 года';
    get('history-period').textContent = period + ' · ' + testStations + ' станций · ' + comparison.total_shifts + ' смен';
    get('history-table-title').textContent = period;
    const result = element('strong', 'Ранних предупреждений — ' + chosen.early + ' вместо ' + base.early + '. ');
    const reversed = reverse.results;
    const conclusion = area.value === 'queens'
      ? 'Если начинать с большего ID, результат — ' + reversed.calendar.early + ' против ' + reversed.stock.early +
        '. Стоит проверить правило в пилоте с диспетчерами.'
      : 'Если начинать с большего ID, обе очереди дают по ' + reversed.stock.early +
        ' предупреждений. Оснований менять очередь пока нет.';
    get('history-readout').replaceChildren(result, 'В каждой очереди по ' + base.issued + ' заявок. ' + conclusion);
    const table = get('history-comparison');
    table.replaceChildren();
    for (const [key, name] of [['early', 'Было время на реакцию'], ['short_or_uncertain', 'Ноль был, запас времени не подтверждён'],
      ['no_zero', 'Не видели нуля'], ['unknown', 'Недостаточно данных'], ['issued', 'Всего заявок']]) {
      const row = element('tr'), title = element('th', name);
      title.scope = 'row';
      row.append(title, element('td', base[key]), element('td', chosen[key]));
      table.append(row);
    }
    get('history-robustness').textContent = 'Разница в числе ранних предупреждений за 10 дней составила ' +
      signed(chosen.early - base.early) + '. При повторной выборке дней получили 95%-й интервал от ' +
      interval[0] + ' до ' + interval[1] + '. Совпадений в выборе станции — ' +
      choices.sameStationAtSameTime + ' из ' + base.issued + '. Только модель предупредила о ' + choices.earlyRankedOnly +
      ' случаях дефицита, только простое правило — о ' + choices.earlyBaselineOnly + '.';
    const content = get('case-content');
    content.replaceChildren(element('p', district + ', среда ' + date +
      '. В обоих примерах у каждой станции был один велосипед. Нажмите на время, чтобы проверить расчёт.'));
    const pair = element('div');
    pair.className = 'example-pair';
    cases.forEach((example, i) => {
      const box = element('div');
      const action = element('button', 'Показать замер в ' + example.time);
      action.type = 'button';
      action.className = 'link';
      action.addEventListener('click', () => useCase(i));
      box.append(element('h3', i ? 'Модель ошиблась' : 'Модель предупредила вовремя'), element('p', example.outcome), action);
      pair.append(box);
    });
    content.append(pair);
  }

  area.replaceChildren(...['queens', 'manhattan'].map(id =>
    new Option(id === 'queens' ? 'Куинс · ' + models[id].name : models[id].name, id)));
  day.replaceChildren(...days.map((name, i) => new Option(name, String(i))));
  day.value = '2';
  area.addEventListener('change', selectArea);
  for (const input of [day, first, second]) input.addEventListener('change', editSelection);
  time.addEventListener('input', editSelection);
  get('history-now').addEventListener('click', () => {
    const date = new Intl.DateTimeFormat('en-GB', {
      weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'America/New_York',
    }).formatToParts(new Date());
    const part = key => date.find(p => p.type === key).value;
    day.value = String(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].indexOf(part('weekday')));
    time.value = part('hour') + ':' + part('minute');
    editSelection();
  });
  get('restore-pair').addEventListener('click', () => useCase(0));
  get('pair-mode').addEventListener('click', () => setMode(false));
  get('queue-mode').addEventListener('click', () => setMode(true));
  get('queue-choose').addEventListener('click', () => get('queue-input').click());
  get('queue-input').addEventListener('change', importFile);
  get('queue-sample').addEventListener('click', () => {
    ++loadId;
    filename = 'Пример';
    usingSample = true;
    records = csv.parseSnapshot(sample);
    limit = 20;
    get('queue-error').hidden = true;
    refresh();
  });
  get('queue-more').addEventListener('click', () => { limit += 20; table(); });
  selectArea();
  window.addEventListener('hashchange', showPage);
  showPage();
})();
