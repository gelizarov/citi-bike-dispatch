'use strict';

(() => {
  const get = id => document.getElementById(id);
  const dataset = window.CITI_STATIONS;
  const history = window.CitiBikeHistory;
  const csv = window.CitiBikeCSV;
  if (!dataset || !history || !csv?.parseSnapshot || dataset.summary.selected !== 'calendar') {
    document.querySelector('.top nav').hidden = true;
    return;
  }
  const {models, summary} = dataset;
  const period = (weekday, h) => (weekday >= 5 ? 6 : 0) + Math.floor(h / 4);
  const number = (n, digits = 2) => n.toFixed(digits).replace('.', ',');
  const points = score => number(100 * score);
  const pad = n => String(n).padStart(2, '0');
  // Observed counts stay separate from the input to the ranking function.
  const examples = {
    queens: {
      district: 'Куинс', date: '9 декабря',
      cases: [
        {time: '09:40', end: '10:00', after: {'0de1f95f-8b1b-4e5e-9eff-73c63265b0ab': 2, '2009671276352543716': 0}},
        {time: '12:00', end: '12:25', after: {'00284700-9d22-42ce-8485-113fed9879c1': 0, '41495491-5d89-4e14-aab9-c3db04aad399': 2}},
      ],
    },
    manhattan: {
      district: 'Нижний Манхэттен', date: '16 декабря',
      cases: [
        {time: '10:25', end: '10:45', after: {'66db6aae-0aca-11e7-82f6-3863bb44ef7c': 2, '66dc8f1f-0aca-11e7-82f6-3863bb44ef7c': 0}},
        {time: '12:00', end: '12:20', after: {'2263851393248119436': 0, '66dbecd0-0aca-11e7-82f6-3863bb44ef7c': 1}},
      ],
    },
  };
  let district = 'queens', activeCase = 0;
  function element(tag, text) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    return node;
  }

  const pages = {dispatch: 'nav-dispatch', priority: 'nav-priority', results: 'nav-results', overview: 'nav-overview'};

  function showPage() {
    const id = location.hash.slice(1);
    if (id === 'content' && Object.keys(pages).some(key => !get(key).hidden &&
      get(pages[key]).hasAttribute('aria-current'))) return;
    const target = get(id);
    const page = Object.keys(pages).find(key => get(key).contains(target)) || 'dispatch';
    for (const [key, link] of Object.entries(pages)) {
      get(key).hidden = page !== key;
      if (key === page) get(link).setAttribute('aria-current', 'page');
      else get(link).removeAttribute('aria-current');
    }
    document.dispatchEvent(new CustomEvent('citibike-page', {detail: page}));
    if (target && target !== get(page) && target.getClientRects().length) target.scrollIntoView();
    else window.scrollTo({top: 0, behavior: 'instant'});
  }

  function expandCase(open) {
    get('case-math').hidden = !open;
    get('explain-case').setAttribute('aria-expanded', String(open));
  }

  function story() {
    const data = models[district], info = examples[district];
    const {time: start, end, after} = info.cases[activeCase];
    const h = Number(start.slice(0, 2));
    const input = Object.keys(after).map(id => ({id, now: 1}));
    const rows = history.rank(data, input, 2, h, summary.selected);
    const [pick, other] = rows;
    const station = row => data.stations[row.id];
    const correct = after[pick.id] === 0;
    for (const button of document.querySelectorAll('[data-district]')) {
      button.setAttribute('aria-pressed', String(button.dataset.district === district));
    }
    get('story-date').textContent = 'Архив · ' + info.date + ' 2026';
    get('pick-label').textContent = 'В ' + start + ' модель выбрала';
    get('pick-name').textContent = station(pick).name;
    const windowId = period(2, h);
    const [m] = station(other).local[windowId];
    get('pick-why').textContent = m < data.weights.local
      ? 'По второй станции всего ' + m + ' похожих замеров. Поэтому при сравнении больше веса получили данные за другие часы.'
      : 'Здесь чаще удавалось предсказать нехватку велосипедов хотя бы за 10 минут.';
    const from = 4 * Math.floor(h / 4);
    get('story-method').textContent = 'Для среды в ' + start + ' берём будни с ' +
      pad(from) + ':00 до ' + pad(from + 4) + ':00. Сравниваем, как часто можно было предупредить о пустой станции хотя бы за 10 минут.';
    get('case-start').textContent = start;
    get('case-end').textContent = end;
    get('story-rows').replaceChildren();
    get('case-scores').replaceChildren();
    const calcs = get('case-formula').querySelector('.calcs');
    calcs.replaceChildren();
    for (const row of rows) {
      const title = element('th', station(row).name);
      title.scope = 'row';
      const tr = element('tr'), last = element('td');
      last.append(element('b', after[row.id]));
      if (after[row.id] === 0) last.className = 'depleted';
      tr.append(title, element('td', row.now), element('td', '→'), last);
      get('story-rows').append(tr);
      stationLine(row, data, windowId, station(row).name, get('case-scores'), calcs);
    }
    const verdict = get('story-verdict');
    verdict.classList.toggle('miss', !correct);
    verdict.replaceChildren(element('strong', correct ? 'Выбор верный. ' : 'Ошибка модели. '),
      correct ? 'К ' + end + ' на ней уже не было велосипедов.' : 'К ' + end + ' опустела другая станция — ' + station(other).name + '.');
    get('swap-case').textContent = correct ? 'Показать ошибку модели' : 'Показать удачный выбор';
    expandCase(false);
    get('review-area').value = district;
    review();
  }

  function stationLine(row, data, windowId, label, container, calcs) {
    const station = data.stations[row.id];
    const [n, k, zero] = station.local[windowId] || [0, 0, 0];
    const wrap = element('div'), head = element('div');
    wrap.className = 'station-line';
    const value = element('strong', points(row.score));
    value.append(element('small', ' / 100'));
    head.append(element('b', label), value);
    wrap.append(head);
    if (!station.totals[0]) {
      wrap.append(element('p', 'Нет замеров с одним велосипедом. Балл взят по району.'));
    } else if (!n) {
      wrap.append(element('p', 'В это время замеров нет. Учтены другие часы станции и данные района.'));
    } else {
      wrap.append(element('p', 'Станция опустела за полчаса в ' + zero + ' из ' + n +
        ' наблюдений. Времени на реакцию хватало в ' + k + ' из ' + n + '.'));
      if (n < data.weights.local) wrap.append(element('small', 'Мало наблюдений. На балл сильнее влияют другие часы и район.'));
    }
    container.append(wrap);
    const calc = element('p');
    calc.append(element('b', label), element('br'));
    const prior = (row.byStation + row.byClock) / 2;
    if (!station.totals[0]) {
      calc.append('Среднее по району в этот день и час после сглаживания даёт ' + points(row.byClock) + ' балла.');
    } else {
      calc.append('P = (' + number(row.byStation, 5) + ' + ' + number(row.byClock, 5) + ') / 2 ≈ ' +
        number(prior, 5), element('br'), '100 × (' + k + ' + 24 × ' + number(prior, 5) +
        ') / (' + n + ' + 24) ≈ ' + points(row.score));
    }
    calcs.append(calc);
  }

  function review() {
    const key = get('review-area').value;
    const {district} = examples[key];
    const {results, comparison, reverse, testStations, choices} = summary.areas[key];
    const {stock: base, calendar: chosen} = results;
    const signed = n => n > 0 ? '+' + n : String(n).replace('-', '−');
    const interval = comparison.interval_early.map(signed);
    const period = district + ' · 7–16 декабря 2026 года';
    get('history-period').textContent = period + ' · ' + testStations + ' станций · ' + comparison.total_shifts + ' смен';
    get('history-table-title').textContent = period;
    const result = element('strong', 'Ранних предупреждений — ' + chosen.early + ' вместо ' + base.early + '. ');
    const reversed = reverse.results;
    const conclusion = key === 'queens'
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
  }

  function buildResults() {
    const max = Math.max(...Object.values(summary.areas).map(r => Math.max(r.results.stock.early, r.results.calendar.early)));
    for (const [key, info] of Object.entries(examples)) {
      const {results, comparison, choices} = summary.areas[key];
      const box = element('div');
      box.append(element('h3', info.district), element('p', 'По ' + results.stock.issued + ' заявок у каждого способа'));
      for (const [rule, label] of [['stock', 'Без модели'], ['calendar', 'С моделью']]) {
        const value = results[rule].early;
        const line = element('div'), bar = element('i');
        line.className = 'bar ' + rule;
        bar.style.width = 100 * value / max + '%';
        line.append(element('span', label), bar, element('strong', value));
        box.append(line);
      }
      box.append(element('p', key === 'queens'
        ? 'С моделью получили на ' + comparison.delta_early + ' предупреждений больше. Здесь стоит проверить её на реальных сменах.'
        : 'Разница всего в ' + comparison.delta_early + ' предупреждения. В ' + choices.baseline.single + ' случаях без модели была доступна лишь одна станция. Менять правило пока рано.'));
      get('district-results').append(box);
      get('review-area').add(new Option(info.district, key));
    }
  }

  get('case-formula').append(get('formula').content.cloneNode(true));
  buildResults();
  get('review-area').addEventListener('change', review);
  for (const button of document.querySelectorAll('[data-district]')) {
    button.addEventListener('click', () => {
      if (district === button.dataset.district) return;
      district = button.dataset.district;
      activeCase = 0;
      story();
    });
  }
  get('swap-case').addEventListener('click', () => {
    activeCase = 1 - activeCase;
    story();
  });
  get('explain-case').addEventListener('click', () => expandCase(get('case-math').hidden));

  story();
  window.addEventListener('hashchange', showPage);
  showPage();
})();
