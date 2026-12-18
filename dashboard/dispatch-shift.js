'use strict';

(() => {
  const shift = 8 * 3600, pause = 30 * 60;

  function current(tasks, now) {
    if (!Array.isArray(tasks)) return [];
    return tasks.filter(task => task && typeof task.id === 'string' &&
      ['manhattan', 'queens'].includes(task.zone) &&
      Number.isSafeInteger(task.start) && task.start <= now &&
      (task.done == null ? now - task.start < shift :
        Number.isSafeInteger(task.done) && task.done >= task.start && task.done <= now && now - task.done < pause));
  }

  function change(tasks, zone, id, action, now) {
    const next = current(tasks, now);
    const matches = t => t.zone === zone && t.id === id;
    const task = next.find(matches);
    if (action === 'release') return next.filter(t => !matches(t));
    if (action === 'take' && !task) return [...next, {zone, id, start: now}];
    if (action === 'finish' && task && task.done == null) {
      return next.map(t => t === task ? {...t, done: now} : t);
    }
    return next;
  }

  // Never infer that a job was completed just because telemetry disappeared or the station filled up.
  function group(queue, tasks, zone, model, now) {
    const local = current(tasks, now).filter(t => t.zone === zone && Object.hasOwn(model.stations, t.id));
    const taken = new Set(local.map(t => t.id));
    const rows = new Map([...queue.empty, ...queue.low, ...queue.normal].map(row => [row.id, row]));
    const work = local.map(t => ({
      id: t.id, name: model.stations[t.id].name, now: null, reported: null, score: null,
      ...rows.get(t.id), ...t,
    }));
    const normal = queue.normal.filter(row => !taken.has(row.id));
    if (!queue.pilot) normal.sort((a, b) => a.now - b.now);
    return {
      empty: queue.empty.filter(row => !taken.has(row.id)),
      low: queue.low.filter(row => !taken.has(row.id)),
      normal,
      active: work.filter(row => row.done == null),
      finished: work.filter(row => row.done != null),
    };
  }

  const api = {current, change, group};
  if (typeof window !== 'undefined') window.CitiBikeShift = api;
  if (typeof module !== 'undefined') module.exports = api;
})();
