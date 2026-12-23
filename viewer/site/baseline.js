/* Session-only baseline selection shared by run settings and AeroSlots consumers.
 * get(runId), set(runId, baselineId), subscribe(listener), clear().
 * Listeners receive (runId, baselineId); empty string clears that run's selection.
 */
(() => {
  'use strict';
  const selected = new Map(), listeners = new Set();
  const id = value => /^[1-9]\d{0,17}$/.test(String(value));
  const storageKey = 'aero-baselines';
  try {
    const entries = JSON.parse(sessionStorage.getItem(storageKey) || '[]');
    if (Array.isArray(entries)) for (const pair of entries) {
      if (Array.isArray(pair) && pair.length === 2 && id(pair[0]) && id(pair[1]) && String(pair[0]) !== String(pair[1]))
        selected.set(String(pair[0]), String(pair[1]));
    }
  } catch { /* Storage may be disabled or contain an older, invalid value. */ }
  function persist() {
    try { sessionStorage.setItem(storageKey, JSON.stringify([...selected])); } catch { /* In-memory selection still works. */ }
  }
  const get = run => selected.get(String(run)) || '';
  function set(run, baseline) {
    run = String(run); baseline = String(baseline || '');
    if (!id(run) || baseline && (!id(baseline) || baseline === run) || get(run) === baseline) return;
    if (baseline) selected.set(run, baseline); else selected.delete(run);
    persist();
    for (const listener of listeners) listener(run, baseline);
  }
  function clear() {
    const runs = [...selected.keys()]; selected.clear(); persist();
    for (const run of runs) for (const listener of listeners) listener(run, '');
  }
  globalThis.AeroBaseline = Object.freeze({get, set, clear, subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); }});
})();
