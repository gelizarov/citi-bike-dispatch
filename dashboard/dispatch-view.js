'use strict';

(() => {
  const get = id => document.getElementById(id);
  const feed = window.CitiBikeDispatch, distance = window.CitiBikeDistance, shift = window.CitiBikeShift;
  const models = window.CITI_STATIONS?.models, sample = window.CITI_DISPATCH_SAMPLE;
  if (!feed || !distance || !shift || !models || !sample || !window.CitiBikeInput) {
    get('shift-feed').textContent = 'Не удалось открыть список. Обновите страницу или скачайте полную версию проекта.';
    return;
  }
  const endpoint = 'https://gbfs.lyft.com/gbfs/1.1/bkn/en/station_';
  const clock = new Intl.DateTimeFormat('ru-RU', {
    timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  const now = () => Math.floor(Date.now() / 1000);
  const time = stamp => clock.format(stamp * 1000);
  const visible = () => !get('dispatch').hidden && !document.hidden;
  const zoneNames = {queens: 'Куинс', manhattan: 'Нижний Манхэттен'};
  const useDemand = get('use-demand');
  const pilot = window.CitiBikeDemand, profiles = window.CITI_DEMAND?.stations;
  if (!profiles || !pilot) {
    useDemand.checked = false;
    useDemand.disabled = true;
    useDemand.nextElementSibling.textContent = 'Нет истории поездок';
  }
  const categories = {
    empty: ['Срочно', 'Нет велосипедов'],
    low: ['Проверить', 'Остался один'],
    normal: ['Подождёт', '2 и больше'],
    active: ['В работе', ''],
    finished: ['Завершено', 'Пауза 30 минут'],
  };
  const demandCategories = {
    ...categories, empty: ['Сначала', 'Высокий приоритет'], low: ['Проверить', ''], normal: ['Подождёт', ''],
  };
  const bands = () => useDemand.checked ? demandCategories : categories;
  const labels = {live: 'Citi Bike', practice: 'Учебный пример', manual: 'Ручной ввод', csv: 'CSV'};
  const practiceReadings = {...sample.nearby, ...sample.stations};
  const oldLocations = Object.fromEntries(Object.entries(practiceReadings).map(([id, s]) => [id, s.slice(2)]));
  const catalog = Object.fromEntries(Object.entries(profiles || {}).map(([id, p]) => [id, p.location]));
  const openGroups = new Set();
  let zone = get('shift-zone').value, mode = get('shift-mode').value;
  let working = false, expanded = null;
  let live = null, locations = {}, infoAt = 0, pending = false, problem = '', next = 0;
  let groups, queue, shownAt = 0, noticeTimer;
  const stateKey = () => 'citi.dispatch.v1.' + mode;
  const entered = () => mode === 'manual' || mode === 'csv';
  const snapshot = () => mode === 'practice' ? sample :
    mode === 'live' && feed.isFresh(live?.timestamp, now()) ? live : null;
  const coords = () => mode === 'practice' ? oldLocations : mode === 'live' ? locations : catalog;
  const inputs = window.CitiBikeInput.create(models, window.CitiBikeHistory, window.CitiBikeCSV, () => {
    if (entered()) reset();
  });
  inputs.setZone(zone);

  const memory = {};
  let memoryOnly = false;
  function warnStorage() {
    memoryOnly = true;
    get('storage-warning').hidden = false;
  }

  function tasks() {
    const key = stateKey();
    if (!memoryOnly && !entered()) {
      try {
        memory[key] = JSON.parse(localStorage.getItem(key) || '[]');
      } catch {
        warnStorage();
      }
    }
    return shift.current(memory[key], now());
  }

  function save(list) {
    const key = stateKey();
    memory[key] = list;
    if (memoryOnly || entered()) return;
    try {
      localStorage.setItem(key, JSON.stringify(list));
    } catch {
      warnStorage();
    }
  }

  function node(tag, label, cls) {
    const el = document.createElement(tag);
    if (label != null) el.textContent = label;
    if (cls) el.className = cls;
    return el;
  }

  function button(label, fn, cls = 'link') {
    const control = node('button', label, cls);
    control.type = 'button';
    control.addEventListener('click', fn);
    return control;
  }

  // Age is measured from the provider's timestamps, never from the user's last click.
  function updateAges() {
    const stamp = now();
    for (const el of get('dispatch').querySelectorAll('[data-observed]')) {
      const age = feed.ageText(Number(el.dataset.observed), stamp);
      if (el.textContent !== age) el.textContent = age;
    }
  }

  function age(stamp) {
    const item = node('span', feed.ageText(stamp, now()));
    item.dataset.observed = stamp;
    item.setAttribute('aria-live', 'off');
    return item;
  }

  function status() {
    const current = snapshot(), online = mode === 'live';
    const label = get('shift-feed'), when = get('shift-when');
    label.dataset.state = !online ? 'demo' : current && !problem ? 'fresh' : 'waiting';
    when.hidden = entered() || (online && !current);
    when.textContent = when.hidden ? '' : online ? feed.clockPair(current.timestamp)
      : 'Откройте станцию и проверьте, что было через 20 минут.';
    if (entered()) label.textContent = queue ? labels[mode] + ' · ' + queue.stamp + ' в Нью-Йорке' : '';
    else if (!online) label.textContent = 'Архив · 9 декабря 2026, ' + time(sample.timestamp) + ' в Нью-Йорке';
    else if (current) label.replaceChildren('Сводка Citi Bike · ', age(current.timestamp));
    else label.textContent = pending ? 'Получаем данные Citi Bike…' : 'Нет свежих данных Citi Bike';
    get('shift-refresh').hidden = !online;
    get('shift-refresh').disabled = pending;
    get('shift-refresh').textContent = pending ? 'Обновляем…' : 'Обновить';
    const warning = get('shift-problem');
    warning.hidden = !online || (!problem && !(live && !current));
    if (!warning.hidden) {
      warning.textContent = (problem || 'Последние данные устарели.') + (current
        ? ' Пока видна предыдущая сводка.' : ' Повторим запрос через минуту. Для работы без сети выберите «Учебный пример».');
    }
  }

  function message(text, undo) {
    const box = get('shift-message');
    clearTimeout(noticeTimer);
    box.hidden = !text;
    box.replaceChildren(text);
    if (undo) box.append(button('Отменить', undo));
    if (text) noticeTimer = setTimeout(() => { box.hidden = true; }, 6500);
  }

  function updateTask(row, action) {
    if (action === 'take' && !(entered() ? queue : snapshot())) {
      render();
      return;
    }
    const before = tasks();
    const stamp = now();
    const updated = shift.change(before, zone, row.id, action, stamp);
    save(updated);
    if (expanded === row.id) expanded = null;
    render();
    const feedback = action === 'take' ? 'в работе' : action === 'finish' ? 'проверка завершена' : 'отметка снята';
    message(row.name + ' — ' + feedback + '.', () => {
      const match = task => task.zone === zone && task.id === row.id;
      const previous = before.filter(match);
      const current = tasks();
      if (JSON.stringify(current.filter(match)) === JSON.stringify(updated.filter(match))) {
        save([...current.filter(t => !match(t)), ...previous]);
      }
      message('');
      render();
    });
  }

  const decimal = value => value.toLocaleString('ru-RU', {maximumFractionDigits: 2});
  const displayScore = score => {
    const rounded = Math.round(score * 100) / 100;
    if (score > 0 && rounded === 0) return '< 0,01';
    if (score < 0.1 && rounded === 0.1) return '< 0,1';
    if (score < 0.5 && rounded === 0.5) return '< 0,5';
    return decimal(score);
  };
  const stockLine = row => row.now === 0 ? 'Пусто' : 'В наличии ' + row.now;

  function reason(row) {
    if (row.done) return 'Проверено · пауза до ' + feed.clockPair(row.done + 1800);
    if (row.start) return row.now == null ? 'Нет свежего замера' : 'Велосипедов — ' + row.now;
    if (queue?.pilot) {
      if (!row.demand) return stockLine(row) + ' · мало истории';
      const nearby = !row.mapped ? ' · без координат' : row.nearestId
        ? ' · ещё ' + row.nearestStock + ' в ' + row.distance + ' м' : ' · нет замены до 300 м';
      return stockLine(row) + nearby + ' · балл ' + displayScore(row.demand.score);
    }
    if (row.now === 0) return row.distance == null ? 'Велосипедов нет' :
      'До ближайшего велосипеда — ' + row.distance.toLocaleString('ru-RU') + ' м';
    if (row.now > 1) return 'Велосипедов — ' + row.now;
    return 'Приоритет ' + (row.score * 100).toFixed(2).replace('.', ',') + ' из 100';
  }

  function taskText(row, url) {
    const reading = entered() ? queue?.stamp : row.reported && snapshot() && time(row.reported);
    return [
      mode === 'practice' ? 'Учебный пример. Без выезда.' : labels[mode] + '. Проверьте станцию перед пополнением.',
      row.name + ' · ' + zoneNames[zone],
      reading && row.now != null ? 'Замер по Нью-Йорку — ' + reading + '. Велосипедов — ' + row.now + '.'
        : 'Свежих данных нет. Уточните остаток.',
      url,
    ].join('\n');
  }

  function explainScore(row, detail) {
    const model = models[zone];
    const {hour, weekday} = queue;
    const windowId = Math.floor(hour / 4) + (weekday >= 5 ? 6 : 0);
    const station = model.stations[row.id];
    const [n, k] = station.local[windowId] || [0, 0];
    const sentence = n
      ? 'В ' + k + ' из ' + n + ' похожих замеров станция опустела за полчаса, а на реакцию оставалось хотя бы 10 минут.'
      : 'Похожих замеров для этого времени нет. Оценка опирается на более общие данные.';
    detail.append(node('p', sentence));
    const math = node('details');
    math.append(node('summary', 'Как получился балл'));
    const estimate = window.CitiBikeHistory.estimate(model, row.id, weekday, hour, [], 'calendar');
    const prior = (estimate.byStation + estimate.byClock) / 2;
    const weight = model.weights.local;
    math.append(node('p', station.totals[0]
      ? 'Добавляем к истории в этот период среднюю частоту по станции и району с весом ' + weight + '.'
      : 'Нет наблюдений с одним велосипедом. Используем частоту по району в этот день недели и час.'));
    const calculation = station.totals[0]
      ? '100 × (' + k + ' + ' + weight + ' × ' + prior.toFixed(5) + ') / (' + n + ' + ' + weight + ')'
      : '100 × ' + estimate.byClock.toFixed(5);
    math.append(node('p', (calculation + ' ≈ ' + (row.score * 100).toFixed(2)).replaceAll('.', ',')));
    math.append(node('p', 'Балл задаёт порядок в списке. Точность как вероятности в процентах не проверяли.'));
    detail.append(math);
  }

  function explainDemand(row, detail) {
    const d = row.demand;
    if (!d) {
      detail.append(node('p', 'Меньше пяти похожих получасов. Оцените станцию вручную.'));
      return;
    }
    const label = i => String(Math.floor(i / 2) % 24).padStart(2, '0') + (i % 2 ? ':30' : ':00');
    const kind = queue.weekday < 5 ? 'будням' : 'выходным';
    detail.append(node('p', 'При таком запасе велосипедов не хватило бы в ' + d.misses +
      ' из ' + d.windows + ' похожих получасов. В ноябре по ' + kind + ' с ' + label(queue.period) +
      ' до ' + label(queue.period + 1) + ' в среднем брали ' + decimal(d.starts / d.windows) +
      ', возвращали ' + decimal(d.ends / d.windows) + '.'));
    detail.append(node('p', !row.mapped ? 'Координат нет. Соседи не учтены.'
      : row.localStock ? 'В радиусе 300 м доступно ещё ' + row.localStock + '. Ближайшая замена в ' +
        row.distance + ' м по прямой, там доступно ' + row.nearestStock + '.'
      : 'По доступным данным в радиусе 300 м замены нет.'));
    if (entered()) detail.append(node('p', 'Из соседей видны только станции, которые вы указали.'));
    const math = node('details');
    math.append(node('summary', 'Как получился балл'));
    math.append(node('p', 'Для каждого получаса повторяем выдачи и возвраты по порядку. Считаем, сколько велосипедов надо было бы добавить в начале, чтобы хватило на все выдачи.'));
    math.append(node('p', 'Средняя нехватка — ' + decimal(d.raw) + '. За каждый недостающий велосипед считаем один балл. Если его можно взять рядом, вместо единицы берём расстояние в метрах, делённое на 300. Каждую замену используем один раз за получас.'));
    math.append(node('p', 'Средний балл с учётом доступных замен — ' + displayScore(d.score) +
      '. Поездки показывают фактические выдачи. Сколько людей ушло без велосипеда, неизвестно.'));
    detail.append(math);
  }

  function extra(row) {
    const detail = node('div', null, 'station-extra');
    if (mode === 'live' && row.reported) {
      const line = node('p', 'Замер станции · ');
      line.append(age(row.reported), ' · ' + feed.clockPair(row.reported));
      detail.append(line);
    }
    if (row.now == null) detail.append(node('p', 'Свежего замера этой станции нет. Уточните остаток перед выездом.'));
    else if (queue?.pilot) explainDemand(row, detail);
    else if (!row.now) detail.append(node('p', 'Здесь уже нельзя взять велосипед. Проверьте возможность пополнения.'));
    else if (row.now === 1) explainScore(row, detail);
    else detail.append(node('p', 'Пока велосипеды есть. Проверьте запас при следующем обновлении.'));
    if (mode === 'practice' && Object.hasOwn(sample.after, row.id)) {
      const outcome = node('details', null, 'practice-outcome');
      outcome.append(node('summary', 'Что произошло через 20 минут?'));
      outcome.append(node('p', 'Велосипедов в ' + time(sample.timestamp) + ' — ' + row.now +
        ', в ' + time(sample.afterTimestamp) + ' — ' + sample.after[row.id] + '. Это фактические остатки из архива.'));
      detail.append(outcome);
    }
    if (row.nearestId) {
      const other = models[zone].stations[row.nearestId]?.name;
      if (other) detail.append(node('p', 'Ближайшая альтернатива — ' + other + '.'));
    }
    const location = coords()[row.id];
    const query = location ? location.join(',') : row.name + ', New York, NY';
    const link = node('a', 'Открыть на карте ↗');
    link.href = 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(query);
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    detail.append(link);
    if (row.start && !row.done) {
      const copy = button('Скопировать задание', async () => {
        const text = taskText(row, link.href);
        try {
          await navigator.clipboard.writeText(text);
          copy.textContent = 'Скопировано';
        } catch {
          const field = detail.querySelector('textarea') || node('textarea');
          field.setAttribute('aria-label', 'Задание для копирования');
          field.readOnly = true;
          field.rows = 5;
          field.value = text;
          detail.append(field);
          field.select();
        }
      });
      detail.append(copy, button('Вернуть в очередь', () => updateTask(row, 'release')));
    }
    return detail;
  }

  function station(row, index) {
    const item = node('li', null, 'shift-row');
    const control = button('', () => {
      expanded = expanded === row.id ? null : row.id;
      drawRows();
    }, 'station-button');
    control.id = 'show-' + row.id;
    control.setAttribute('aria-expanded', String(expanded === row.id));
    control.append(node('b', row.name), node('span', reason(row)));
    item.append(node('span', index + 1, 'shift-order'), control);
    if (row.start || row.now < 2 || queue?.pilot) {
      const action = row.done ? 'release' : row.start ? 'finish' : 'take';
      const label = {take: 'В работу', finish: 'Завершить', release: 'Вернуть'}[action];
      const act = button(label, () => updateTask(row, action), 'task-button');
      act.setAttribute('aria-label', label + ' · ' + row.name);
      item.append(act);
    } else item.classList.add('standby');
    if (expanded === row.id) item.append(extra(row));
    return item;
  }

  const keys = () => working ? ['active', 'finished'] : ['empty', 'low', 'normal'];

  function drawRows() {
    const focused = document.activeElement?.id;
    const content = get('shift-groups');
    content.replaceChildren();
    for (const key of keys()) {
      const rows = groups[key];
      if (!rows.length && (working || entered())) continue;
      const [title, description] = bands()[key];
      const block = node('section', null, 'band ' + key);
      const head = node('div', null, 'band-heading');
      const heading = node('h2', title);
      heading.append(node('span', String(rows.length)));
      head.append(heading);
      if (description) head.append(node('span', description, 'band-label'));
      const preview = working || mode === 'manual' ? rows.length : key === 'normal' ? 0 : 2;
      if (rows.length > preview) {
        const open = openGroups.has(key);
        const more = button(open ? 'Свернуть' : 'Все ' + rows.length, () => {
          if (open) openGroups.delete(key);
          else openGroups.add(key);
          drawRows();
        });
        more.id = 'more-' + key;
        more.setAttribute('aria-label', more.textContent + ' · ' + title);
        more.setAttribute('aria-expanded', String(open));
        head.append(more);
      }
      block.append(head);
      const list = node('ol');
      list.append(...rows.slice(0, openGroups.has(key) ? rows.length : preview).map(station));
      block.append(list);
      content.append(block);
    }
    if (focused && /^(show|more)-/.test(focused)) get(focused)?.focus({preventScroll: true});
  }

  function render() {
    const data = snapshot();
    const model = models[zone];
    queue = entered() ? inputs.queue(mode) : data ? feed.districtQueue(data, model, window.CitiBikeHistory) : null;
    status();
    shownAt = data?.timestamp || 0;
    get('base-help').hidden = useDemand.checked;
    get('demand-help').hidden = !useDemand.checked;
    if (queue && useDemand.checked) {
      const readings = mode === 'practice' ? practiceReadings : data?.stations;
      const stocks = readings
        ? Object.fromEntries(Object.entries(readings).map(([id, s]) => [id, s[0]]))
        : Object.fromEntries([...queue.empty, ...queue.low, ...queue.normal].map(row => [row.id, row.now]));
      const minute = Number((data ? time(data.timestamp) : queue.stamp).slice(-2));
      queue = pilot.prioritize(queue, profiles, stocks, coords(), minute, distance);
    } else if (data) queue.empty = distance.orderEmpty(queue.empty, data, coords());
    const note = get('pilot-note');
    note.textContent = '';
    if (queue?.pilot && entered()) note.textContent = 'Для поиска замены учитываются только введённые станции.';
    if (queue?.pilot && mode === 'live' && !Object.keys(locations).length) {
      note.textContent = 'Нет координат. Пока считаем только по истории поездок, без поправки на соседей.';
    }
    note.hidden = !note.textContent;
    const total = queue ? queue.empty.length + queue.low.length + queue.normal.length : 0;
    const rows = queue || {empty: [], low: [], normal: []};
    groups = shift.group(rows, tasks(), zone, model, now());
    get('shift-title').textContent = working ? 'Задачи в работе' : 'Пополнение станций';
    const toggle = get('active-switch');
    toggle.textContent = working ? 'К очереди' : 'В работе · ' + groups.active.length;
    toggle.setAttribute('aria-pressed', String(working));
    const available = keys().some(key => groups[key].length);
    get('shift-export').hidden = !available;
    get('shift-groups').hidden = !available;
    const none = get('shift-none');
    none.hidden = !!available;
    if (!available) {
      if (working) none.textContent = 'Задач пока нет. В очереди нажмите «В работу» у выбранной станции.';
      else if (total) none.textContent = 'Все станции уже в работе или недавно проверены.';
      else if (entered()) none.textContent = 'После ввода данных здесь появится очередь.';
      else if (!data) none.textContent = pending ? 'Загружаем остатки по станциям…' : 'Для проверки без сети выберите «Учебный пример».';
      else none.textContent = 'Нет свежих замеров по этому району.';
    }
    drawRows();
    get('shift-coverage').textContent = zoneNames[zone] + '. ' + (entered()
      ? 'Берём только станции из введённого списка. Время задаётся по Нью-Йорку.'
      : mode === 'practice' ? 'Расстояния рассчитаны по доступным станциям архива.'
        : 'Проверяем данные раз в минуту. Пропускаем замеры станций старше 10 минут на момент публикации и весь ответ старше 5 минут.');
    const coverage = total ? 'Станций в расчёте — ' + total + '. ' : '';
    const source = get('shift-source');
    if (entered()) source.textContent = coverage + 'Задачи для своих данных действуют только на этой странице.';
    else if (mode === 'practice') source.textContent = coverage + 'Учебные отметки хранятся отдельно.';
    else {
      const link = node('a', 'Данные Citi Bike ↗');
      link.href = endpoint + 'status.json';
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      source.replaceChildren(coverage, link, ' · Обновляем раз в минуту.');
      if (!queue?.pilot && zone === 'manhattan' && queue?.low.length) source.append(' В Нижнем Манхэттене преимущество модели пока не подтверждено.');
    }
  }

  async function load(kind) {
    const res = await fetch(endpoint + kind + '.json', {
      signal: AbortSignal.timeout(25000), cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer',
    });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return res.json();
  }

  async function refresh() {
    if (mode !== 'live' || pending || !visible()) return;
    const started = now();
    pending = true;
    status();
    if (now() - infoAt > 3600) {
      infoAt = now();
      load('information').then(payload => {
        locations = distance.parseLocations(payload);
        if (mode === 'live' && live) render();
      }).catch(() => { infoAt = 0; locations = {}; if (mode === 'live') render(); });
    }
    try {
      const payload = await load('status');
      const fresh = feed.parseStatus(payload, now());
      if (live && fresh.timestamp < live.timestamp) throw new Error('Citi Bike вернул более старый замер.');
      live = fresh;
      problem = '';
    } catch (error) {
      problem = /^(Данные Citi Bike|Время Citi Bike|Нет свежих данных|Citi Bike вернул)/.test(error.message)
        ? error.message : 'Не удалось обновить остатки Citi Bike.';
    } finally {
      next = started + 60;
      pending = false;
      if (mode === 'live') render();
    }
  }

  function reset() {
    working = false;
    expanded = null;
    openGroups.clear();
    message('');
    get('own-data').hidden = !entered();
    get('pair-fields').hidden = mode !== 'manual';
    get('pair-demo').hidden = mode !== 'manual' || useDemand.disabled;
    get('queue-fields').hidden = mode !== 'csv';
    resume();
  }

  function download() {
    if (mode === 'live' && !snapshot() && shownAt) render();
    const data = snapshot();
    const rows = keys().flatMap(k => groups[k].map(row => [labels[mode], zoneNames[zone],
      bands()[k][0], row.name, row.id, row.now, row.reported ? new Date(row.reported * 1000).toISOString() : '',
      queue?.stamp || '', row.distance, queue?.pilot || row.score == null ? '' : (100 * row.score).toFixed(2).replace('.', ','),
      useDemand.checked ? 'Спрос и соседи' : 'Остаток', row.demand?.windows, row.demand?.misses,
      row.localStock, row.demand ? row.demand.score.toFixed(5).replace('.', ',') : '',
      row.start ? new Date(row.start * 1000).toISOString() : '']));
    if (!rows.length) return;
    const body = window.CitiBikeCSV.stringify([
      ['Источник', 'Район', 'Очередь', 'Станция', 'ID', 'Велосипеды', 'Время замера UTC', 'Введено по Нью-Йорку',
        'Ближайшая замена, м', 'Балл при одном велосипеде', 'Правило', 'Похожих получасов',
        'Случаев нехватки', 'Велосипедов рядом до 300 м', 'Балл с учётом соседей', 'В работе с UTC'], ...rows,
    ]);
    const link = node('a');
    link.href = URL.createObjectURL(new Blob([body], {type: 'text/csv;charset=utf-8'}));
    link.download = mode + '-' + zone + '-' + (working ? 'tasks' : 'stations') + '-' + (data?.timestamp || now()) + '.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  }

  get('pair-demo').addEventListener('click', () => {
    inputs.showPair(zone);
    useDemand.checked = true;
    reset();
  });
  useDemand.addEventListener('change', () => {
    expanded = null;
    openGroups.clear();
    render();
  });
  get('shift-zone').addEventListener('change', e => {
    zone = e.target.value;
    inputs.setZone(zone);
    reset();
  });
  get('shift-mode').addEventListener('change', e => {
    mode = e.target.value;
    reset();
  });
  get('active-switch').addEventListener('click', () => {
    working = !working;
    expanded = null;
    message('');
    render();
  });
  get('shift-refresh').addEventListener('click', refresh);
  get('shift-export').addEventListener('click', download);
  window.addEventListener('storage', e => { if (e.key === stateKey()) render(); });

  function resume() {
    if (!visible()) return;
    if (mode === 'live' && now() >= next) refresh();
    render();
  }
  document.addEventListener('citibike-page', resume);
  document.addEventListener('visibilitychange', resume);
  window.addEventListener('online', resume);
  setInterval(() => {
    if (!visible()) return;
    if (mode === 'live' && now() >= next) refresh();
    const elapsed = groups && (groups.finished.some(t => now() - t.done >= 1800) ||
      groups.active.some(t => now() - t.start >= 28800));
    if ((shownAt && !snapshot()) || elapsed) render();
    else if (mode === 'live') updateAges();
  }, 3000);
  reset();
})();
