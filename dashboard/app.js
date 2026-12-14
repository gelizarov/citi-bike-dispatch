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
    stock: {
      title: 'Остаток',
      label: 'Где меньше велосипедов',
      reason: 'Это правило ставит в очередь станции с самым малым запасом.',
    },
    trend: {
      title: 'Остаток и динамика',
      label: 'Где запас быстро падает',
      reason: 'Это правило учитывает, сколько велосипедов осталось и как быстро их становится меньше.',
    },
    neighbors: {
      title: 'Остаток, динамика и соседи',
      label: 'С учётом соседних станций',
      reason: 'Это правило также учитывает, можно ли взять велосипед поблизости.',
    },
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
  const plural = new Intl.PluralRules('ru-RU');
  const bikesLabel = bikes => `${bikes} ${{one: 'велосипед', few: 'велосипеда', many: 'велосипедов'}[plural.select(bikes)]}`;
  const areaLabel = item => item.id === 'queens' ? `Куинс · ${item.name}` : item.name;

  const areaSelect = element('area');
  const budgetSelect = element('budget');
  const daySelect = element('day');
  const ruleSelect = element('rule');
  const timeRange = element('time-range');
  const stationSelect = element('station-select');
  const map = element('map');
  const markers = element('markers');
  const mapOverview = element('map-overview');
  const mapTarget = element('map-target');
  const geography = window.CITI_BIKE_GEOGRAPHY || [];
  const prevPick = element('prev-pick');
  const nextPick = element('next-pick');

  let area = areasWithFrames[0];
  let byDay = new Map();
  let stations = new Map();
  let markerById = new Map();
  let selected = null;
  let destination = null;
  let showArea = false;

  for (const item of areasWithFrames) areaSelect.append(new Option(areaLabel(item), item.id));
  for (const budget of meta.budgets) budgetSelect.append(new Option(`${budget} · ${meta.shift_hours} ч`, String(budget)));
  for (const name of rules) ruleSelect.append(new Option(settings[name].label, name));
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
    showArea = false;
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

  const latitudeMeter = 111195;
  const longitudeMeter = latitude => latitudeMeter * Math.cos(latitude * Math.PI / 180);
  const withinRadius = (station, center) => Math.hypot(
    (station.lon - center.lon) * longitudeMeter(center.lat),
    (station.lat - center.lat) * latitudeMeter,
  ) <= meta.radius_m;

  function drawGeography(ctx, project) {
    ctx.fillStyle = '#eff2e7';
    ctx.strokeStyle = '#c1d0c4';
    ctx.lineWidth = 1;
    for (const polygon of geography) {
      ctx.beginPath();
      for (const [first, ...rest] of polygon) {
        ctx.moveTo(...project(...first));
        for (const point of rest) ctx.lineTo(...project(...point));
        ctx.closePath();
      }
      ctx.fill('evenodd');
      ctx.stroke();
    }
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
    const focus = destination || stations.get(selected);
    const overview = showArea || !focus;
    const center = overview ? {lat: (south + north) / 2, lon: (west + east) / 2} : focus;
    const metersPerLongitude = longitudeMeter(center.lat);
    const scale = overview
      ? Math.min((width - 48) / ((east - west) * metersPerLongitude), (height - 112) / ((north - south) * latitudeMeter))
      : Math.min(width - 48, height - 108) / (meta.radius_m * 2);
    const project = (lon, lat) => [
      width / 2 + (lon - center.lon) * metersPerLongitude * scale,
      height / 2 + 8 - (lat - center.lat) * latitudeMeter * scale,
    ];
    drawGeography(ctx, project);
    if (!overview) {
      const [x, y] = project(focus.lon, focus.lat);
      ctx.beginPath();
      ctx.arc(x, y, meta.radius_m * scale, 0, Math.PI * 2);
      ctx.fillStyle = '#65946c12';
      ctx.fill();
      ctx.strokeStyle = '#597b647a';
      ctx.setLineDash([3, 5]);
      ctx.stroke();
      ctx.setLineDash([]);
    }
    const scaleMeters = overview ? 500 : 100;
    const scaleWidth = scaleMeters * scale;
    ctx.strokeStyle = '#496456';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(18, height - 32);
    ctx.lineTo(18, height - 36);
    ctx.lineTo(18 + scaleWidth, height - 36);
    ctx.lineTo(18 + scaleWidth, height - 32);
    ctx.stroke();
    ctx.font = '12px system-ui';
    ctx.fillStyle = '#405b4d';
    ctx.fillText(`${scaleMeters} м`, 18, height - 17);
    const activeId = selected || destination?.id;
    for (const station of stations.values()) {
      const marker = markerById.get(station.id);
      marker.hidden = !overview && !withinRadius(station, focus);
      if (marker.hidden) continue;
      const [x, y] = project(station.lon, station.lat);
      marker.style.left = `${x}px`;
      marker.style.top = `${y}px`;
      marker.tabIndex = !overview || station.id === activeId || marker.classList.contains('recommended') ? 0 : -1;
    }
    map.dataset.overview = String(overview);
    mapOverview.hidden = !focus;
    mapOverview.setAttribute('aria-pressed', String(showArea));
    element('map-scope').textContent = overview ? 'Станции района' : `Радиус ${meta.radius_m} м`;
    mapTarget.hidden = overview || !destination;
    if (!mapTarget.hidden) {
      const [x, y] = project(destination.lon, destination.lat);
      mapTarget.style.left = `${x}px`;
      mapTarget.style.top = `${y}px`;
      mapTarget.textContent = 'Привезти велосипеды';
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
    const activeId = selected || destination?.id;
    for (const [id, marker] of markerById) {
      const station = stations.get(id);
      const bikes = availability.get(id);
      const status = bikes === 0 ? 'empty' : bikes == null ? 'unknown' : bikes < 4 ? 'low' : 'normal';
      const recommendation = issued.has(id) ? ' recommended' : cooling.has(id) ? ' cooling' : '';
      marker.className = `marker ${status}${recommendation}${id === activeId ? ' selected' : ''}${id === destination?.id ? ' destination' : ''}`;
      const label = `${station.name} · ${bikes == null ? 'статус недоступен' : `${bikes} вел.`}${issued.has(id) ? ' · заявка на выезд' : cooling.has(id) ? ' · пауза после заявки' : ''}`;
      marker.setAttribute('aria-label', label);
      marker.title = label;
    }
  }

  function renderDetail(availability, pick, cooling) {
    const detail = element('station-detail');
    const station = stations.get(selected);
    detail.hidden = !station || selected === pick?.id;
    if (detail.hidden) return;
    const bikes = availability.get(selected);
    const status = bikes == null ? 'Остаток на эту минуту неизвестен.' : `В наличии ${bikesLabel(bikes)}.`;
    const rows = [make('strong', station.name), make('p', status)];
    if (cooling.has(selected)) {
      rows.push(make('p', `Сюда уже рекомендовали выезд в ${timeLabel(cooling.get(selected))}. Следующая заявка возможна через ${meta.cooldown_min} минут после предыдущей.`));
    }
    detail.replaceChildren(...rows);
  }

  function archiveOutcome(pick) {
    if (pick.event_ts) {
      return `В ${timeLabel(pick.event_ts)} станцию впервые увидели пустой. После рекомендации прошло около ${Math.round(pick.lead_min)} мин.`;
    }
    if (pick.result === 'none') {
      return `За ${meta.horizon_min} минут станцию пустой не видели.`;
    }
    return `В архиве мало снимков, чтобы узнать, опустела ли станция за следующие ${meta.horizon_min} минут.`;
  }

  function renderReadings(frame, stationId) {
    const list = element('case-readings');
    const horizon = Date.parse(frame.ts) + meta.horizon_min * 60000;
    const readings = [];
    for (let index = area.frames.indexOf(frame); index < area.frames.length; index += 1) {
      const reading = area.frames[index];
      if (Date.parse(reading.ts) > horizon) break;
      const station = reading.availability.find(([id]) => id === stationId);
      if (!station) continue;

      const item = make('li');
      const time = make('time', timeLabel(reading.ts));
      time.dateTime = reading.ts;
      item.append(time, make('strong', bikesLabel(station[1])));
      readings.push(item);
    }
    list.replaceChildren(...readings);
    list.hidden = readings.length < 2;
  }

  function renderCase(frame, pick, used) {
    const when = `${dateLabel(frame.day)} ${frame.day.slice(0, 4)} · ${timeLabel(frame.ts)} · ${areaLabel(area)}`;
    element('case-when').textContent = when;
    element('case-title').textContent = pick ? stations.get(pick.id).name : 'На это время выезда нет';
    element('case-follow-up').hidden = !pick;
    const inputs = element('decision-inputs');
    inputs.hidden = !pick;
    const decision = element('case-decision');
    const stock = element('case-stock');
    stock.hidden = !pick;
    element('case-rule').textContent = settings[ruleSelect.value].reason;
    if (pick) {
      decision.textContent = 'Привезти велосипеды';
      stock.textContent = `На станции — ${bikesLabel(pick.bikes)}.`;
      element('case-outcome').textContent = archiveOutcome(pick);
      renderReadings(frame, pick.id);
      const nearby = `Соседних станций с велосипедами в радиусе ${meta.radius_m} м — ${pick.alternatives}.`;
      const drop = `Расчётное падение остатка за 15 минут — ${plain(pick.drop)}.`;
      const unknown = pick.unknown_neighbors ? ` Не удалось проверить соседних станций — ${pick.unknown_neighbors}.` : '';
      inputs.textContent = `${nearby} ${drop}${unknown}`;
    } else {
      decision.textContent = used >= Number(budgetSelect.value)
        ? 'Выезды на эту смену закончились. Симулятор пропустил этот момент.'
        : 'Симулятор пропустил этот момент при выбранном правиле и лимите.';
    }
    element('case-comparison').replaceChildren(...rules.map(rule => {
      const row = make('div');
      const [choice] = frame.picks[budgetSelect.value][rule];
      const destination = choice ? stations.get(choice.id).name : 'Выезда нет';
      row.append(make('dt', settings[rule].label), make('dd', destination));
      return row;
    }));
  }

  function neighboringPick(step) {
    const index = area.frames.indexOf(currentFrame());
    for (let i = index + step; i >= 0 && i < area.frames.length; i += step) {
      const frame = area.frames[i];
      if (picksAt(frame).length) return frame;
    }
  }

  function renderReplay() {
    const frame = currentFrame();
    const picks = picksAt(frame);
    const [pick] = picks;
    const availability = new Map(frame.availability);
    const {used, cooling} = priorDecisions(frame);
    destination = pick ? stations.get(pick.id) : null;
    const currentTime = timeLabel(frame.ts);
    element('time').value = currentTime;
    timeRange.setAttribute('aria-valuetext', `${currentTime} по Нью-Йорку`);
    const from = String(frame.shift).padStart(2, '0');
    const to = String((frame.shift + meta.shift_hours) % 24).padStart(2, '0');
    element('shift-status').textContent = `Смена ${from}:00–${to}:00. Рекомендаций на выезд к этому времени — ${used + picks.length} из ${budgetSelect.value}.`;
    stationSelect.value = selected || destination?.id || '';
    renderCase(frame, pick, used);
    renderMap(availability, picks, cooling);
    drawMap();
    renderDetail(availability, pick, cooling);
    prevPick.disabled = !neighboringPick(-1);
    nextPick.disabled = !neighboringPick(1);
  }

  function jumpToPick(step) {
    const frame = neighboringPick(step);
    if (!frame) return;
    daySelect.value = frame.day;
    const frames = currentFrames();
    timeRange.max = String(frames.length - 1);
    timeRange.value = String(frames.indexOf(frame));
    selected = null;
    renderReplay();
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
  }

  element('dev-window').textContent = dateWindow(meta.development_days);
  element('test-window').textContent = dateWindow(meta.holdout_days);
  element('horizon').textContent = `${meta.min_lead_min}–${meta.horizon_min} минут`;
  element('study').hidden = false;
  element('content').hidden = false;
  element('map-source').hidden = !geography.length;
  areaSelect.addEventListener('change', updateArea);
  function updateScenario() {
    selected = null;
    renderReplay();
    updateResults();
  }

  budgetSelect.addEventListener('change', updateScenario);
  ruleSelect.addEventListener('change', updateScenario);
  daySelect.addEventListener('change', () => chooseFirstPick());
  timeRange.addEventListener('input', () => { selected = null; renderReplay(); });
  stationSelect.addEventListener('change', () => {
    selected = stationSelect.value || null;
    if (selected && destination && !withinRadius(stations.get(selected), destination)) showArea = true;
    renderReplay();
  });
  mapOverview.addEventListener('click', () => {
    showArea = !showArea;
    if (!showArea && selected && destination && !withinRadius(stations.get(selected), destination)) selected = null;
    renderReplay();
  });
  prevPick.addEventListener('click', () => jumpToPick(-1));
  nextPick.addEventListener('click', () => jumpToPick(1));
  markers.addEventListener('click', pickStation);
  new ResizeObserver(drawMap).observe(map);
  updateArea();
}
