'use strict';

const element = id => document.getElementById(id);
const make = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};

const data = window.CITI_BIKE_DISPATCH;
if (data?.areas?.some(area => area.frames.length)) setup(data);
else element('load-error').hidden = false;

function setup({meta, areas, external_validation: externalValidation}) {
  const areasWithFrames = areas.filter(area => area.frames.length);
  const settings = {
    stock: {title: 'Остаток', reason: 'Приоритет у работающих станций с малым остатком.'},
    trend: {title: 'Остаток и динамика', reason: 'Недавнее падение остатка помогает раньше заметить дефицит.'},
    neighbors: {title: 'Остаток, динамика и соседи', reason: 'Динамика остатков учитывается вместе с доступностью соседних станций.'},
  };
  const results = {
    timely: {text: 'Сигнал вовремя', className: 'timely'},
    late: {text: 'Сигнал поздно', className: 'late'},
    none: {text: 'Дефицит не наблюдался', className: 'false'},
    unknown: {text: 'Исход неизвестен', className: 'unknown-result'},
  };
  const rules = Object.keys(settings);
  const percent = new Intl.NumberFormat('ru-RU', {style: 'percent', maximumFractionDigits: 1});
  const number = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 1});
  const dateFormat = new Intl.DateTimeFormat('ru-RU', {timeZone: 'UTC', day: 'numeric', month: 'long'});
  const clock = new Intl.DateTimeFormat('ru-RU', {timeZone: meta.timezone, hour: '2-digit', minute: '2-digit'});
  const dateLabel = value => dateFormat.format(new Date(`${value}T12:00:00Z`));
  const timeLabel = value => clock.format(new Date(value));
  const plain = value => value == null ? '—' : number.format(value);
  const ratio = value => value == null ? '—' : percent.format(value);

  const areaSelect = element('area');
  const budgetSelect = element('budget');
  const daySelect = element('day');
  const ruleSelect = element('rule');
  const timeRange = element('time-range');
  const stationSelect = element('station-select');
  const map = element('map');
  const markers = element('markers');
  const pickList = element('pick-list');
  const prevPick = element('prev-pick');
  const nextPick = element('next-pick');

  let area = areasWithFrames[0];
  let byDay = new Map();
  let stations = new Map();
  let markerById = new Map();
  let selected = null;

  for (const item of areasWithFrames) areaSelect.append(new Option(item.name, item.id));
  for (const budget of meta.budgets) budgetSelect.append(new Option(`${budget} · ${meta.shift_hours} ч`, String(budget)));
  for (const name of rules) ruleSelect.append(new Option(settings[name].title, name));
  budgetSelect.value = String(meta.default_budget);

  function dateWindow(days) {
    if (!days.length) return '—';
    if (days.length === 1) return `${dateLabel(days[0])} ${days[0].slice(0, 4)}`;
    return `${dateLabel(days[0])} — ${dateLabel(days.at(-1))} ${days.at(-1).slice(0, 4)} · ${days.length} дн.`;
  }

  const currentFrames = () => byDay.get(daySelect.value);
  const currentFrame = () => currentFrames()[Number(timeRange.value)];
  const picksAt = frame => frame.picks[budgetSelect.value][ruleSelect.value];

  function updateArea() {
    area = areasWithFrames.find(item => item.id === areaSelect.value) || areasWithFrames[0];
    const previousDay = daySelect.value;
    byDay = new Map();
    stations = new Map(area.stations.map(station => [station.id, station]));
    for (const frame of area.frames) {
      if (!byDay.has(frame.day)) byDay.set(frame.day, []);
      byDay.get(frame.day).push(frame);
    }
    daySelect.replaceChildren(...[...byDay.keys()].map(date => new Option(dateLabel(date), date)));
    if (byDay.has(previousDay)) daySelect.value = previousDay;
    const sorted = [...stations.values()].sort((a, b) => a.name.localeCompare(b.name));
    stationSelect.replaceChildren(new Option('Выбрать станцию', ''), ...sorted.map(item => new Option(item.name, item.id)));
    markerById = new Map();
    markers.replaceChildren(...[...stations.values()].map(station => {
      const marker = make('button', undefined, 'marker');
      marker.type = 'button';
      marker.dataset.station = station.id;
      marker.tabIndex = -1;
      markerById.set(station.id, marker);
      return marker;
    }));
    chooseFirstPick(true);
    updateResults();
  }

  function chooseFirstPick(changeDay = false) {
    const previousIndex = Number(timeRange.value);
    if (changeDay) {
      const inCurrentDay = currentFrames().some(frame => picksAt(frame).length);
      if (!inCurrentDay) {
        const firstActiveDay = [...byDay.values()].find(frames => frames.some(frame => picksAt(frame).length));
        if (firstActiveDay) daySelect.value = firstActiveDay[0].day;
      }
    }
    const frames = currentFrames();
    timeRange.max = String(frames.length - 1);
    const firstPick = frames.findIndex(frame => picksAt(frame).length);
    timeRange.value = String(firstPick < 0 ? Math.min(previousIndex, frames.length - 1) : firstPick);
    selected = null;
    renderReplay();
  }

  function drawMap() {
    const canvas = map.querySelector('canvas');
    const {width, height} = map.getBoundingClientRect();
    if (!width || !height) return;
    const device = window.devicePixelRatio || 1;
    canvas.width = width * device;
    canvas.height = height * device;
    const ctx = canvas.getContext('2d');
    ctx.scale(device, device);
    const [south, west, north, east] = area.bbox;
    const latitude = (south + north) / 2;
    const longitude = (west + east) / 2;
    const latitudeMeter = 111195;
    const longitudeMeter = latitudeMeter * Math.cos(latitude * Math.PI / 180);
    const scale = Math.min((width - 48) / ((east - west) * longitudeMeter), (height - 82) / ((north - south) * latitudeMeter));
    const project = (lon, lat) => [width / 2 + (lon - longitude) * longitudeMeter * scale, height / 2 - (lat - latitude) * latitudeMeter * scale];
    const [left, top] = project(west, north);
    const [right, bottom] = project(east, south);
    const step = 500 * scale;
    ctx.fillStyle = '#e6f0e2';
    ctx.fillRect(left, top, right - left, bottom - top);
    ctx.strokeStyle = '#c9dcc9';
    ctx.beginPath();
    for (let x = left + step; x < right; x += step) {
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
    }
    for (let y = top + step; y < bottom; y += step) {
      ctx.moveTo(left, y);
      ctx.lineTo(right, y);
    }
    ctx.stroke();
    ctx.strokeStyle = '#93ae95';
    ctx.strokeRect(left, top, right - left, bottom - top);
    ctx.strokeStyle = '#426256';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(16, height - 33);
    ctx.lineTo(16 + step, height - 33);
    ctx.stroke();
    ctx.font = '12px system-ui';
    ctx.fillStyle = '#426256';
    ctx.fillText('500 м', 16, height - 17);
    for (const station of stations.values()) {
      const marker = markerById.get(station.id);
      const [x, y] = project(station.lon, station.lat);
      marker.style.left = `${x}px`;
      marker.style.top = `${y}px`;
    }
  }

  function priorDecisions(frame) {
    let used = 0;
    const cooling = new Map();
    const timestamp = Date.parse(frame.ts);
    const cutoff = timestamp - meta.cooldown_min * 60000;
    const earlierDays = [...byDay.values()].filter(frames => frames.at(-1).ts < frame.ts);
    const lastEarlier = earlierDays.at(-1)?.filter(item => Date.parse(item.ts) > cutoff) || [];
    for (const item of [...lastEarlier, ...currentFrames()]) {
      if (item.ts >= frame.ts) break;
      const issued = picksAt(item);
      if (item.day === frame.day && item.shift === frame.shift) used += issued.length;
      if (Date.parse(item.ts) > cutoff) {
        for (const pick of issued) cooling.set(pick.id, item.ts);
      }
    }
    return {used, cooling};
  }

  function renderMap(availability, picks, cooling) {
    const issued = new Set(picks.map(item => item.id));
    for (const [id, marker] of markerById) {
      const station = stations.get(id);
      const bikes = availability.get(id);
      const status = bikes === 0 ? 'empty' : bikes == null ? 'unknown' : bikes < 4 ? 'low' : 'normal';
      const recommendation = issued.has(id) ? ' recommended' : cooling.has(id) ? ' cooling' : '';
      marker.className = `marker ${status}${recommendation}${id === selected ? ' selected' : ''}`;
      marker.textContent = issued.has(id) ? '↗' : '';
      marker.tabIndex = issued.has(id) || id === selected ? 0 : -1;
      const label = `${station.name} · ${bikes == null ? 'статус недоступен' : `${bikes} вел.`}${issued.has(id) ? ' · заявка на выезд' : cooling.has(id) ? ' · пауза после заявки' : ''}`;
      marker.setAttribute('aria-label', label);
      marker.title = label;
    }
  }

  function renderDetail(availability, picks, cooling) {
    const detail = element('station-detail');
    const station = stations.get(selected);
    if (!station) {
      detail.replaceChildren(make('p', 'Выберите станцию на схеме или в списке.'));
      return;
    }
    const bikes = availability.get(selected);
    const decision = picks.find(pick => pick.id === selected);
    const rows = [make('strong', station.name), make('p', bikes == null ? 'Статус недоступен' : `Доступно велосипедов: ${bikes}`)];
    if (decision) {
      rows.push(make('p', `Доступных соседей в радиусе ${meta.radius_m} м: ${decision.alternatives}`), make('p', `Оценка падения остатка за 15 мин: ${plain(decision.drop)}`));
      if (decision.unknown_neighbors) rows.push(make('p', `Соседей с неопределённым статусом: ${decision.unknown_neighbors}`));
      if (decision.event_ts) rows.push(make('p', `До первого наблюдаемого нуля: ${plain(decision.lead_min)} мин`));
    } else if (cooling.has(selected)) {
      rows.push(make('p', `Предыдущая заявка в ${timeLabel(cooling.get(selected))}. Станция в паузе на ${meta.cooldown_min} мин.`, 'muted'));
    }
    detail.replaceChildren(...rows);
  }

  function renderReplay() {
    const frames = currentFrames();
    const frame = currentFrame();
    const picks = picksAt(frame);
    const availability = new Map(frame.availability);
    const {used, cooling} = priorDecisions(frame);
    if (selected == null && picks.length) selected = picks[0].id;
    element('time').value = timeLabel(frame.ts);
    timeRange.setAttribute('aria-valuetext', timeLabel(frame.ts));
    element('rule-summary').textContent = settings[ruleSelect.value].reason;
    const shift = element('shift-status');
    const from = String(frame.shift).padStart(2, '0');
    const to = String((frame.shift + meta.shift_hours) % 24).padStart(2, '0');
    shift.hidden = false;
    shift.textContent = `Смена ${from}:00–${to}:00 · ${used + picks.length} / ${budgetSelect.value} заявок`;
    const waiting = element('waiting');
    waiting.hidden = Boolean(picks.length);
    waiting.textContent = used >= Number(budgetSelect.value) ? 'Лимит этой смены исчерпан.' : 'На этом срезе заявок нет.';
    pickList.replaceChildren(...picks.map(pick => {
      const item = make('li');
      const button = make('button', undefined, 'pick');
      button.type = 'button';
      button.dataset.station = pick.id;
      button.setAttribute('aria-current', String(pick.id === selected));
      const details = make('span');
      const outcome = results[pick.result] || results.unknown;
      details.append(make('strong', stations.get(pick.id).name), make('small', `${pick.bikes} вел. · ${pick.alternatives} доступных соседей`));
      button.append(make('span', '↗', 'rank'), details, make('span', outcome.text, `outcome ${outcome.className}`));
      item.append(button);
      return item;
    }));
    stationSelect.value = selected || '';
    renderMap(availability, picks, cooling);
    renderDetail(availability, picks, cooling);
    const framePosition = Number(timeRange.value);
    prevPick.disabled = !frames.slice(0, framePosition).some(item => picksAt(item).length);
    nextPick.disabled = !frames.slice(framePosition + 1).some(item => picksAt(item).length);
  }

  function jumpToPick(step) {
    const frames = currentFrames();
    for (let i = Number(timeRange.value) + step; i >= 0 && i < frames.length; i += step) {
      if (picksAt(frames[i]).length) {
        timeRange.value = String(i);
        selected = null;
        renderReplay();
        return;
      }
    }
  }

  function metricLine(list, label, value) {
    const row = make('div');
    row.append(make('dt', label), make('dd', value));
    list.append(row);
  }

  function renderExternalValidation(budget) {
    const section = element('external-validation');
    const validationAreas = externalValidation?.areas?.filter(item => rules.some(key => item.metrics?.[budget]?.[key])) || [];
    if (!validationAreas.length || !externalValidation?.meta?.holdout_days?.length) {
      section.hidden = true;
      return;
    }
    const {meta: validationMeta} = externalValidation;
    const lead = validationMeta.min_lead_min;
    const dates = dateWindow(validationMeta.holdout_days);
    element('external-context').textContent = `${dates} · лимит ${budget} за ${validationMeta.shift_hours}-часовую смену`;
    element('external-results').replaceChildren(...validationAreas.map(item => {
      const areaCard = make('article', undefined, 'external-area');
      const title = make('h3', item.name);
      title.id = `external-area-${item.id}`;
      areaCard.setAttribute('aria-labelledby', title.id);
      const metrics = item.metrics[budget];
      const availableRules = rules.filter(key => metrics[key]);
      const all = metrics[availableRules[0]];
      const context = make('p', `${all.episodes_total} эпизодов в оценке · ${all.shifts} смен`, 'muted');
      const headings = make('tr');
      for (const label of ['Правило', `Запас ≥${lead} мин`, 'Заявки без дефицита']) {
        const cell = make('th', label);
        cell.scope = 'col';
        headings.append(cell);
      }
      const head = make('thead');
      head.append(headings);
      const body = make('tbody');
      for (const key of availableRules) {
        const row = make('tr');
        const metric = metrics[key];
        const name = make('th', settings[key].title);
        name.scope = 'row';
        const confirmed = metric.episodes_total ? `${metric.confirmed_caught} из ${metric.episodes_total}` : '—';
        row.append(name, make('td', confirmed), make('td', plain(metric.false)));
        body.append(row);
      }
      const table = make('table', undefined, 'external-table');
      table.setAttribute('aria-labelledby', title.id);
      table.append(head, body);
      areaCard.append(title, context, table);
      return areaCard;
    }));
    const fitDays = validationMeta.calibration_development_days || [];
    const fitNote = fitDays.length ? `Пороги выбора зафиксированы на исходной выборке (${dateWindow(fitDays)}).` : 'Применены заранее настроенные пороги выбора.';
    element('external-note').textContent = `${fitNote} Запас ${lead} мин подтверждён только для эпизодов, когда через это время после рекомендации на станции ещё наблюдались велосипеды.`;
    section.hidden = false;
  }

  function updateResults() {
    const budget = budgetSelect.value;
    const all = area.metrics[budget];
    const ranked = [...rules].sort((a, b) => all[b].timely_caught - all[a].timely_caught || all[a].false - all[b].false);
    const [leading] = ranked;
    const first = all[leading];
    const leaders = ranked.filter(key => all[key].timely_caught === first.timely_caught);
    const selectedResult = all[ruleSelect.value];
    let statement = 'На этом лимите правила охватили одинаковое число эпизодов.';
    if (leaders.length === 1) {
      statement = `Больше всего эпизодов нашло правило «${settings[leading].title}» — ${first.timely_caught} из ${first.episodes_total}. Заявок без дефицита за смену — ${plain(first.false_per_shift)}.`;
    } else if (leaders.length < rules.length) {
      statement = `Два правила разделили первое место по охвату — по ${first.timely_caught} из ${first.episodes_total} эпизодов.`;
      if (first.false < all[leaders[1]].false) statement += ` Меньше заявок без дефицита у правила «${settings[leading].title}».`;
    }
    if (!first.episodes_total) statement = 'Для этого района нет эпизодов с проверяемым окном предупреждения.';
    element('scenario-summary').textContent = statement;
    element('result-context').textContent = `${area.name} · ${area.stations.length} станций · ${selectedResult.shifts} смен · ${selectedResult.episodes_total} эпизодов в оценке · ${selectedResult.isolated_total} без доступных соседей`;
    element('metrics').replaceChildren(...rules.map(key => {
      const row = all[key];
      const card = make('article', undefined, 'metric');
      if (key === ruleSelect.value) card.dataset.selected = 'true';
      const list = make('dl', undefined, 'metric-details');
      metricLine(list, 'Заявки на выезд', plain(row.issued));
      metricLine(list, 'Заявок без дефицита за смену', plain(row.false_per_shift));
      metricLine(list, 'Сигналы вовремя среди проверенных', ratio(row.precision));
      metricLine(list, 'Медиана предупреждения', row.median_lead_min == null ? '—' : `${plain(row.median_lead_min)} мин`);
      if (row.confirmed_caught != null) metricLine(list, `Подтверждённый запас от ${meta.min_lead_min} мин`, `${row.confirmed_caught} эп.`);
      if (row.unknown) metricLine(list, 'Неизвестный исход', plain(row.unknown));
      card.append(make('h3', settings[key].title), make('strong', ratio(row.recall), 'metric-value'), make('p', `${row.timely_caught} из ${row.episodes_total} эпизодов вовремя`, 'metric-caption'), list);
      return card;
    }));
    const caption = make('caption', 'Эпизоды, о которых правило предупредило вовремя');
    const header = make('tr');
    for (const label of ['Выездов за смену', ...rules.map(key => settings[key].title)]) {
      const cell = make('th', label);
      cell.scope = 'col';
      header.append(cell);
    }
    const head = make('thead');
    head.append(header);
    const body = make('tbody');
    for (const cap of meta.budgets) {
      const row = make('tr');
      if (String(cap) === budget) row.dataset.selected = 'true';
      const heading = make('th', String(cap));
      heading.scope = 'row';
      row.append(heading);
      for (const key of rules) {
        const entry = area.metrics[cap][key];
        row.append(make('td', entry.episodes_total ? `${entry.timely_caught} из ${entry.episodes_total} · ${ratio(entry.recall)}` : '—'));
      }
      body.append(row);
    }
    const table = make('table');
    table.append(caption, head, body);
    element('capacity-table').replaceChildren(table);
    element('capacity').hidden = false;
    renderExternalValidation(budget);
    element('result-note').textContent = `Своевременный сигнал пришёл за ${meta.min_lead_min}–${meta.horizon_min} минут до первого наблюдаемого нуля. Заявка без дефицита означает, что в следующие ${meta.horizon_min} минут пустой станции в данных не наблюдалось. Запас времени подтверждён, если хотя бы через ${meta.min_lead_min} минут после сигнала на станции ещё наблюдались велосипеды.`;
  }

  function pickStation(event) {
    const button = event.target.closest('button[data-station]');
    if (!button) return;
    selected = button.dataset.station;
    renderReplay();
    if (event.currentTarget === pickList) pickList.querySelector('[aria-current=true]')?.focus({preventScroll: true});
  }

  element('dev-window').textContent = dateWindow(meta.development_days);
  element('test-window').textContent = dateWindow(meta.holdout_days);
  element('horizon').textContent = `${meta.min_lead_min}–${meta.horizon_min} минут`;
  element('study').hidden = false;
  element('content').hidden = false;
  areaSelect.addEventListener('change', updateArea);
  function updateScenario() {
    renderReplay();
    updateResults();
  }

  budgetSelect.addEventListener('change', updateScenario);
  ruleSelect.addEventListener('change', updateScenario);
  daySelect.addEventListener('change', () => chooseFirstPick());
  timeRange.addEventListener('input', () => { selected = null; renderReplay(); });
  stationSelect.addEventListener('change', () => { selected = stationSelect.value; renderReplay(); });
  prevPick.addEventListener('click', () => jumpToPick(-1));
  nextPick.addEventListener('click', () => jumpToPick(1));
  markers.addEventListener('click', pickStation);
  pickList.addEventListener('click', pickStation);
  new ResizeObserver(drawMap).observe(map);
  updateArea();
  drawMap();
  areaSelect.addEventListener('change', drawMap);
}
