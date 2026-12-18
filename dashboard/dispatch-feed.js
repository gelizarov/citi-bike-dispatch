'use strict';

(() => {
  const maxFeedAge = 5 * 60, maxStationAge = 10 * 60, clockSkew = 120;
  const newYork = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'America/New_York', weekday: 'short', hour: '2-digit', hourCycle: 'h23',
  });
  const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const enabled = value => value === true || value === 1;
  const validStamp = stamp => Number.isSafeInteger(stamp) && stamp > 0;

  function isFresh(timestamp, nowSec) {
    return validStamp(timestamp) && Number.isFinite(nowSec) && nowSec > 0 &&
      timestamp >= nowSec - maxFeedAge && timestamp <= nowSec + clockSkew;
  }

  function ageText(stamp, nowSec) {
    if (!validStamp(stamp) || !Number.isFinite(nowSec) || nowSec <= 0) return 'время неизвестно';
    const age = Math.floor(nowSec - stamp);
    if (age < -clockSkew) return 'проверьте время';
    if (age < 10) return 'только что';
    return age < 60 ? age + ' с назад' : Math.floor(age / 60) + ' мин назад';
  }

  const clocks = new Map();
  function clockParts(stamp, timeZone) {
    if (!clocks.has(timeZone)) {
      clocks.set(timeZone, new Intl.DateTimeFormat('ru-RU', {
        timeZone, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
      }));
    }
    const parts = clocks.get(timeZone).formatToParts(stamp * 1000);
    const {day, month, hour, minute} = Object.fromEntries(parts.map(p => [p.type, p.value]));
    return {date: day + '.' + month, time: hour + ':' + minute};
  }

  function clockPair(stamp, zone = Intl.DateTimeFormat().resolvedOptions().timeZone) {
    if (!validStamp(stamp)) return 'время неизвестно';
    const ny = clockParts(stamp, 'America/New_York');
    if (zone === 'America/New_York') return ny.time + ' в Нью-Йорке';
    const local = clockParts(stamp, zone);
    const show = value => (local.date === ny.date ? '' : value.date + ' ') + value.time;
    const where = zone === 'Europe/Moscow' ? ' в Москве' : ' у вас';
    return show(local) + where + ' · ' + show(ny) + ' в Нью-Йорке';
  }

  // GBFS 1/2 uses Unix seconds. GBFS 3 includes a time zone in each timestamp.
  function epoch(value) {
    if (Number.isSafeInteger(value) && value > 0) return value;
    if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return NaN;
    return Math.floor(Date.parse(value) / 1000);
  }

  function parseStatus(payload, nowSec) {
    const timestamp = epoch(payload?.last_updated);
    const rows = payload?.data?.stations;
    if (!Array.isArray(rows) || !validStamp(timestamp) || !Number.isFinite(nowSec) || nowSec <= 0) {
      throw new Error('В ответе Citi Bike нет корректного времени или списка станций.');
    }
    if (!isFresh(timestamp, nowSec)) {
      throw new Error(timestamp < nowSec ? 'Данные Citi Bike старше пяти минут.' : 'Время Citi Bike опережает часы устройства.');
    }

    const stations = new Map(), seen = new Set();
    for (const row of rows) {
      if (typeof row?.station_id !== 'string') continue;
      const id = row.station_id.trim();
      if (!id) continue;
      // Conflicting records must not turn a closed station into a dispatch target.
      if (seen.has(id)) {
        stations.delete(id);
        continue;
      }
      seen.add(id);
      if (!enabled(row.is_installed) || !enabled(row.is_renting)) continue;
      const bikes = row.num_vehicles_available ?? row.num_bikes_available;
      const reported = epoch(row.last_reported);
      if (!Number.isSafeInteger(bikes) || bikes < 0 || !Number.isFinite(reported)) continue;
      if (reported < timestamp - maxStationAge || reported > timestamp + clockSkew) continue;
      stations.set(id, [bikes, reported]);
    }
    if (!stations.size) throw new Error('Нет свежих данных по работающим станциям.');
    return {timestamp, stations: Object.fromEntries(stations)};
  }

  function districtQueue(snapshot, model, history) {
    const parts = newYork.formatToParts(snapshot.timestamp * 1000);
    const weekday = weekdays.indexOf(parts.find(part => part.type === 'weekday').value);
    const hour = Number(parts.find(part => part.type === 'hour').value);
    const empty = [], candidates = [], normal = [];
    for (const [id, station] of Object.entries(model.stations)) {
      const reading = snapshot.stations[id];
      if (!Array.isArray(reading)) continue;
      const [now, reported] = reading;
      if (!Number.isSafeInteger(now) || now < 0 || !Number.isSafeInteger(reported) || reported <= 0) continue;
      if (now === 1) candidates.push({id, now, reported});
      else (now === 0 ? empty : normal).push({id, name: station.name, now, reported, score: null});
    }
    const low = history.rank(model, candidates, weekday, hour, 'calendar')
      .map(({id, now, reported, score}) => ({id, name: model.stations[id].name, now, reported, score}));
    const byName = (a, b) => a.name.localeCompare(b.name, 'en');
    return {empty: empty.sort(byName), low, normal: normal.sort(byName), weekday, hour};
  }

  const api = {parseStatus, districtQueue, isFresh, ageText, clockPair};
  if (typeof window !== 'undefined') window.CitiBikeDispatch = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
