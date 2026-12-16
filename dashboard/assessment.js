'use strict';

(() => {
  const areas = window.CITI_BIKE_NOVEMBER?.areas;
  if (!areas?.every(a => a.risk?.groups.length) || !window.CitiBikeRisk || !window.CitiBikeCSV) return;
  const byId = id => document.getElementById(id);
  const formatters = new Map();
  const number = (value, digits = 0) => {
    if (!formatters.has(digits)) formatters.set(digits, new Intl.NumberFormat('ru-RU', {
      minimumFractionDigits: digits, maximumFractionDigits: digits,
    }));
    return formatters.get(digits).format(value);
  };
  const percent = value => value == null ? '—' : number(value * 100, 2) + '%';
  const node = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (className) item.className = className;
    return item;
  };
  const labels = {empty: 'Уже пусто', queue: 'В очередь', wait: 'Подождать',
    inactive: 'Смена без заявок', off: 'Заявки отключены'};
  const areaSelect = byId('scenario-area');
  const goal = byId('scenario-goal');
  const clock = byId('observed-at');
  const gap = byId('gap');
  const exampleTime = '13:15';
  const exampleGap = '5';
  const before = byId('before');
  const now = byId('now');
  const area = () => areas.find(item => item.id === areaSelect.value);
  const scenario = () => area().scenarios.find(item => item.goal === Number(goal.value));
  const example = [
    {name: 'Ave D & E 10 St', before: 2, now: 1},
    {name: 'Clinton St & Grand St', before: 1, now: 1},
  ];
  let batch = false;
  let records = [];
  let ranked = [];
  let limit = 20;
  let filename = '';
  let loadId = 0;

  function setArea() {
    byId('area-note').hidden = area().id !== 'queens';
    const choices = area().scenarios;
    goal.replaceChildren(...choices.map(item =>
      new Option('До ' + item.goal + ' в среднем за смену', String(item.goal))));
    goal.value = String((choices.find(c => c.rule === 'bucket') || choices[0]).goal);
    refresh();
  }

  function showDecision(title, reason) {
    byId('decision').textContent = title;
    byId('reason').textContent = reason;
  }

  function schedule(hours) {
    if (!hours.length) return 'Ни в одной смене станции не достигают порога.';
    if (hours.length === 3) return 'Заявки возможны в любую смену.';
    // One or two eight-hour shifts form a single interval, possibly across midnight.
    const start = hours.find(hour => !hours.includes((hour + 16) % 24));
    const end = (start + hours.length * 8) % 24;
    const time = hour => String(hour).padStart(2, '0') + ':00';
    return 'Заявки возможны только с ' + time(start) + ' до ' + time(end) + '.';
  }

  function updateTime() {
    const times = window.CitiBikeRisk.measurements(clock.value, Number(gap.value));
    if (!times) {
      byId('before-label').textContent = 'Было';
      byId('now-label').textContent = 'Стало';
      byId('answer-label').textContent = 'Время замера';
      byId('csv-timing').textContent = '';
      byId('list').hidden = byId('batch-summary').hidden = byId('math').hidden = true;
      showDecision('Укажите время', 'Нужны часы и минуты последнего замера по Нью-Йорку.');
      return;
    }
    const {previous, latest, end, previousDay, nextDay} = times;
    const first = previousDay ? previous + ' накануне' : previous;
    byId('before-label').textContent = previousDay ? 'Накануне в ' + previous : 'Было в ' + previous;
    byId('now-label').textContent = 'Стало в ' + latest;
    byId('list-time').textContent = first + ' → ' + latest;
    byId('csv-timing').textContent = '«Было» — ' + first + ', «Сейчас» — ' + latest + '.';
    byId('answer-label').textContent = 'Прогноз с ' + latest + ' до ' + end + (nextDay ? ' следующего дня' : '');
    if (batch) displayBatch(times);
    else displaySingle(times);
  }

  function displaySingle(times) {
    byId('math').hidden = true;
    const past = before.valueAsNumber;
    const current = now.valueAsNumber;
    const valid = [before, now].every(field => {
      const value = field.valueAsNumber;
      return Number.isSafeInteger(value) && value >= 0;
    });
    byId('contrast').textContent = past === 1 && current === 1 ? 'Сравнить с 2 → 1' : 'Сравнить с 1 → 1';
    if (!valid) {
      showDecision('Проверьте замеры', 'В каждом поле укажите целое число велосипедов от нуля.');
      return;
    }
    const policy = scenario();
    const {prior, weight} = area().risk;
    const {state, probability, k, n} = window.CitiBikeRisk.assess(area(), policy, times.shift, past, current);
    if (state === 'empty') {
      showDecision('Станция уже пуста', 'Проверьте возможность пополнения сейчас. Прогноз рассчитывается, пока на станции есть хотя бы один велосипед.');
      return;
    }
    const threshold = percent(policy.cutoff);
    const risk = percent(probability);
    const same = 1 - probability === 1 - policy.cutoff;
    if (state === 'queue') {
      showDecision('Включить в очередь', 'Риск ' + risk + (same ? ' достиг порога.' : ' выше порога ' + threshold + '.') +
        ' Проверьте, остались ли выезды и прошло ли 30 минут с прошлой заявки.');
    } else if (state === 'wait') {
      showDecision('Пока подождать', 'Риск ' + risk + ' ниже порога ' + threshold + '. Проверьте остаток при следующем замере.');
    } else if (state === 'inactive') {
      showDecision('В эту смену заявок нет', 'Ни одна станция не проходит порог ' + threshold + '. ' +
        schedule(window.CitiBikeRisk.eligibleShifts(area(), policy)) + ' Проверьте станцию вручную.');
    } else {
      showDecision('Заявки отключены', 'При выбранной цели правило пропускает все станции. Измените цель в разделе проверки модели.');
    }

    byId('math').hidden = false;
    const shifts = {0: '00:00–08:00', 8: '08:00–16:00', 16: '16:00–00:00'};
    byId('time-note').textContent = 'По последнему замеру в ' + times.latest + ' выбрана смена ' +
      shifts[times.shift] + '. Первый замер нужен, чтобы определить, снизился ли запас. Скорость снижения в формулу не входит.' +
      (Number(gap.value) === 5 ? '' : ' Модель проверяли на замерах примерно через пять минут.');
    const mean = number(prior, 6);
    byId('numerator').textContent = number(k) + ' + ' + weight + ' × ' + mean;
    byId('denominator').textContent = number(n) + ' + ' + weight;
    byId('probability').textContent = risk;
    byId('calculation').setAttribute('aria-label', 'Риск равен сумме ' + k + ' и произведения ' + weight +
      ' на ' + mean + ', делённой на сумму ' + n + ' и ' + weight + '. Результат ' + risk);
    byId('evidence').textContent = n ?
      'В ' + number(k) + ' из ' + number(n) + ' похожих случаев станция пустела за полчаса, а на реакцию оставалось хотя бы 10 минут.' :
      'В архиве нет такой комбинации. Используем среднее по району.';
    byId('cutoff-note').textContent = policy.rule === 'none'
      ? 'При этой цели в октябре выбрали режим без заявок. Порог для него не применяется.'
      : 'Порог ' + threshold + ' подобрали на данных 19–25 октября. Он дал максимум ранних предупреждений при цели до ' +
        policy.goal + ' заявок без дефицита в среднем за смену. При равенстве риска и порога станция попадает в очередь.';
    byId('symbols').textContent = 'N — похожие наблюдения за 12–18 октября (' + number(n) +
      '), K — случаи с запасом времени (' + number(k) + '), p₀ — доля таких случаев по району (' +
      number(100 * prior, 4) + '%). Для сравнения с порогом берём значения без округления.';
  }

  function renderComparison() {
    const a = area();
    const policy = scenario();
    const {metrics, rule, cutoff} = policy;
    const hours = window.CitiBikeRisk.eligibleShifts(a, policy);
    const baseline = a.baseline;
    byId('period').textContent = a.name + ' · 9–22 ноября 2026 · ' + a.shifts + ' смены';
    const activeMean = metrics.activeShifts > 0
      ? ' В сменах с заявками (' + metrics.activeShifts + ' из ' + a.shifts + ') — ' +
        number(metrics.false / metrics.activeShifts, 2) + '.'
      : '';
    byId('goal-description').textContent = rule === 'none'
      ? 'При такой цели в октябре выбрали режим без заявок. В ноябре он не дал ни одного раннего предупреждения.'
      : 'Порог ' + percent(cutoff) + '. В среднем за все ' + a.shifts + ' смены — ' +
        number(metrics.false / a.shifts, 2) + ' заявки без дефицита.' + activeMean;
    const cards = [
      ['Все заявки', 'issued', 'До 10 за восьмичасовую смену'],
      ['Заявки без дефицита', 'false', 'За 30 минут станцию не видели пустой'],
      ['Ранние предупреждения', 'confirmed', 'С запасом от 10 минут, из ' + number(a.opportunities) + ' возможных'],
    ];
    byId('scenario-comparison').replaceChildren(...cards.map(([name, key, hint]) => {
      const block = node('div');
      block.append(node('h3', name), node('p', hint, 'hint'));
      const max = Math.max(1, baseline[key], metrics[key]);
      for (const [label, value] of [['По остатку', baseline[key]], [rule === 'none' ? 'Без заявок' : 'По риску', metrics[key]]]) {
        const bar = node('div', null, 'bar');
        const fill = node('i');
        fill.style.width = (100 * value / max) + '%';
        fill.setAttribute('aria-hidden', 'true');
        bar.append(node('span', label), fill, node('strong', number(value)));
        block.append(bar);
      }
      return block;
    }));
    const saved = baseline.issued - metrics.issued;
    const lost = baseline.confirmed - metrics.confirmed;
    const ending = new Intl.PluralRules('ru-RU');
    const requests = {one: 'заявку', few: 'заявки', many: 'заявок'};
    const alerts = {one: 'раннее предупреждение', few: 'ранних предупреждения', many: 'ранних предупреждений'};
    const outcome = (count, noun) => 'на ' + number(Math.abs(count)) + ' ' + noun + (count > 0 ? ' меньше' : ' больше');
    byId('verdict').textContent = rule === 'none'
      ? 'Для работающей очереди выберите более мягкую цель.'
      : 'За все ' + a.shifts + ' смены правило по риску дало ' + outcome(saved, requests[ending.select(saved)]) +
        ' и ' + outcome(lost, alerts[ending.select(lost)]) + ', чем правило по остатку.' +
        (hours.length < 3 ? ' ' + schedule(hours) : '');
  }

  function displayTable() {
    byId('list-rows').replaceChildren(...ranked.slice(0, limit).map(row => {
      const tr = node('tr');
      const name = node('button', row.name, 'link');
      name.type = 'button';
      name.addEventListener('click', () => inspect(row));
      const first = node('th');
      first.scope = 'row';
      first.append(name);
      tr.append(first, node('td', row.before + ' → ' + row.now), node('td', percent(row.probability)), node('td', labels[row.state]));
      tr.dataset.state = row.state;
      return tr;
    }));
    byId('show-more').hidden = ranked.length <= limit;
  }

  function displayBatch(times) {
    byId('math').hidden = true;
    byId('list').hidden = byId('batch-summary').hidden = !records.length;
    if (!records.length) {
      showDecision('Выберите файл', 'Список будет отсортирован по приоритету. Вы увидите решение по каждой станции и сможете скачать результат.');
      return;
    }
    const policy = scenario();
    ranked = window.CitiBikeRisk.prioritize(records, area(), policy, times.shift);
    const selected = ranked.filter(r => r.state === 'queue').length;
    const empty = ranked.filter(r => r.state === 'empty').length;
    const hours = window.CitiBikeRisk.eligibleShifts(area(), policy);
    const rule = policy.rule === 'none' ? 'Заявки отключены для этой цели.' : 'Порог ' + percent(policy.cutoff) + '.';
    if (policy.rule === 'bucket' && !hours.includes(times.shift)) {
      showDecision('В эту смену заявок нет', rule + ' ' + schedule(hours) +
        ' Проверьте станции вручную. Уже пустых — ' + empty + '.');
    } else {
      showDecision('В очередь — ' + selected + ' из ' + ranked.length,
        rule + ' Уже пустых станций — ' + empty + '. Оценка не учитывает свободные выезды и предыдущие заявки.');
    }
    const original = records !== example || (areaSelect.value === 'manhattan' && clock.value === exampleTime && gap.value === exampleGap);
    byId('batch-file').textContent = original ? filename : 'Пример с изменёнными параметрами';
    prepareExport(policy, times, hours);
    limit = 20;
    displayTable();
  }

  function refresh() {
    renderComparison();
    updateTime();
  }

  function mode(list) {
    batch = list;
    byId('interval').textContent = batch ? 'Укажите время последнего замера по Нью-Йорку и загрузите остатки станций.' :
      'Укажите число доступных велосипедов при двух последних замерах по времени Нью-Йорка.';
    byId('single-mode').setAttribute('aria-pressed', String(!batch));
    byId('batch-mode').setAttribute('aria-pressed', String(batch));
    byId('single-inputs').hidden = batch;
    byId('batch-inputs').hidden = !batch;
    byId('list').hidden = byId('batch-summary').hidden = !batch;
    byId('contrast').hidden = batch;
    refresh();
  }

  function inspect({before: previous, now: current}) {
    before.value = previous;
    now.value = current;
    mode(false);
    byId('single-mode').focus({preventScroll: true});
    byId('overview').scrollIntoView();
  }

  function prepareExport(policy, times, hours) {
    const link = byId('csv-download');
    if (link.href) URL.revokeObjectURL(link.href);
    const inactive = labels.inactive + '. ' + schedule(hours) + ' Проверьте станцию вручную.';
    const csv = window.CitiBikeCSV.stringify([
      ['Станция', 'Было', 'Сейчас', 'Район', 'Первый замер (Нью-Йорк)', 'Последний замер (Нью-Йорк)', 'Интервал, мин', 'Цель за смену', 'Порог', 'Риск', 'Решение'],
      ...ranked.map(r => [r.name, r.before, r.now, area().name, times.previous, times.latest, gap.value, goal.value,
        percent(policy.cutoff), percent(r.probability), r.state === 'inactive' ? inactive : labels[r.state]]),
    ]);
    link.href = URL.createObjectURL(new Blob([csv], {type: 'text/csv;charset=utf-8'}));
    byId('csv-preview').value = csv.slice(1); // The BOM is only needed in the downloaded file.
  }

  async function importCSV() {
    const file = byId('csv-input').files[0];
    if (!file) return;
    const id = ++loadId;
    byId('csv-input').value = '';
    byId('csv-error').hidden = true;
    records = [];
    ranked = [];
    if (batch) updateTime();
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error('Файл больше 2 МБ. Разделите его на части.');
      const text = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
      if (id !== loadId) return;
      records = window.CitiBikeCSV.parse(text);
      filename = file.name;
    } catch (error) {
      if (id !== loadId) return;
      byId('csv-error').textContent = error instanceof TypeError ? 'Сохраните файл в кодировке UTF-8.' : error.message;
      byId('csv-error').hidden = false;
    }
    if (batch) updateTime();
  }

  for (const button of document.querySelectorAll('[data-change]')) {
    button.addEventListener('click', () => {
      const input = button.parentElement.querySelector('input');
      input.value = Math.max(0, (input.valueAsNumber || 0) + Number(button.dataset.change));
      updateTime();
    });
  }
  function useExample() {
    areaSelect.value = 'manhattan';
    clock.value = exampleTime;
    gap.value = exampleGap;
    setArea();
  }

  for (const button of document.querySelectorAll('[data-example]')) {
    button.addEventListener('click', () => {
      useExample();
      inspect({before: Number(button.dataset.example), now: 1});
    });
  }
  byId('contrast').addEventListener('click', () => {
    before.value = before.valueAsNumber === 1 && now.valueAsNumber === 1 ? 2 : 1;
    now.value = 1;
    updateTime();
  });
  byId('single-mode').addEventListener('click', () => mode(false));
  byId('batch-mode').addEventListener('click', () => mode(true));
  byId('csv-choose').addEventListener('click', () => byId('csv-input').click());
  byId('csv-input').addEventListener('change', importCSV);
  byId('csv-sample').addEventListener('click', () => {
    ++loadId;
    records = example;
    filename = 'Пример из архива · 10 ноября 2026 года, 13:15';
    byId('csv-error').hidden = true;
    useExample();
  });
  byId('csv-select').addEventListener('click', () => {
    byId('csv-preview').focus();
    byId('csv-preview').select();
  });
  byId('show-more').addEventListener('click', () => { limit += 20; displayTable(); });
  for (const input of [before, now, clock]) input.addEventListener('input', updateTime);
  gap.replaceChildren(...Array.from({length: 25}, (_, index) => new Option((index + 1) + ' мин', String(index + 1))));
  gap.value = exampleGap;
  gap.addEventListener('change', updateTime);
  byId('use-now').addEventListener('click', () => {
    clock.value = window.CitiBikeRisk.newYorkTime();
    updateTime();
  });
  areaSelect.replaceChildren(...areas.map(item => new Option(item.id === 'queens' ? 'Куинс' : item.name, item.id)));
  areaSelect.addEventListener('change', setArea);
  goal.addEventListener('change', refresh);
  setArea();
  byId('unavailable').hidden = true;
  byId('tool').hidden = false;
})();
