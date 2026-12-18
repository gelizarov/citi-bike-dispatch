'use strict';

(() => {
  // Broader than either study area so a rider can use a station across its boundary.
  const inNetwork = (lat, lon) => Number.isFinite(lat) && Number.isFinite(lon) &&
    lat >= 40.4 && lat <= 41 && lon >= -74.3 && lon <= -73.65;

  function parseLocations(payload) {
    const rows = payload?.data?.stations;
    if (!Array.isArray(rows)) throw new Error('В ответе Citi Bike нет справочника станций.');
    const locations = new Map(), seen = new Set();
    for (const row of rows) {
      if (typeof row?.station_id !== 'string') continue;
      const id = row.station_id.trim();
      if (!id) continue;
      if (seen.has(id)) {
        locations.delete(id);
        continue;
      }
      seen.add(id);
      if (inNetwork(row.lat, row.lon)) locations.set(id, [row.lat, row.lon]);
    }
    if (!locations.size) throw new Error('Не удалось получить координаты станций.');
    return Object.fromEntries(locations);
  }

  function metres([lat, lon], [otherLat, otherLon]) {
    const rad = Math.PI / 180;
    const a = Math.sin((otherLat - lat) * rad / 2) ** 2 +
      Math.cos(lat * rad) * Math.cos(otherLat * rad) * Math.sin((otherLon - lon) * rad / 2) ** 2;
    return 2 * 6_371_000 * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  function orderEmpty(empty, snapshot, locations) {
    const known = id => Array.isArray(locations?.[id]) && inNetwork(...locations[id]);
    const available = Object.keys(snapshot.stations).filter(id => {
      const bikes = snapshot.stations[id]?.[0];
      return Number.isSafeInteger(bikes) && bikes > 0 && known(id);
    });
    return empty.map(row => {
      let nearestId = null, best = Infinity;
      if (known(row.id)) {
        for (const id of available) {
          if (id === row.id) continue;
          const d = metres(locations[row.id], locations[id]);
          if (d < best || (d === best && id < nearestId)) {
            nearestId = id;
            best = d;
          }
        }
      }
      return {...row, nearestId, distance: nearestId === null ? null : Math.round(best)};
    }).sort((a, b) => (b.distance ?? -1) - (a.distance ?? -1) || a.name.localeCompare(b.name, 'en'));
  }

  const api = {parseLocations, orderEmpty, metres};
  if (typeof window !== 'undefined') window.CitiBikeDistance = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
