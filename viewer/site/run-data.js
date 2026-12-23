/* Answers the page's data requests from one saved run in runs/<name>/.
   Loaded first. The run name comes from ?run=, and "example" is the default.
   Nothing here contacts another computer: unknown requests get a local 404. */
(() => {
  'use strict';
  const realFetch = globalThis.fetch.bind(globalThis);
  const stillsTargets = ['streamline-stills', 'streamline-stills-velocity', 'bottom-stills-pressure', 'bottom-stills-wall-shear-stress',
    'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress', 'rear-stills-rear-wing-pressure',
    'rear-stills-rear-wing-wall-shear-stress', 'radiator-stills-upstream-pressure'];
  const reply = (status, value) => new Response(JSON.stringify(value), {status, headers: {'Content-Type': 'application/json'}});
  const requested = new URLSearchParams(location.search).get('run') || 'example';
  const run = /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(requested) ? requested : null;
  const base = `/runs/${run}/`;
  let job = null, files = [];
  const whenReady = callback => document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', callback, {once: true}) : callback();

  // Say on the page what is missing or wrong, so a gap is never mistaken for a full result.
  const unused = file => file === 'history.json' ? 'the plots show only the samples saved in runs.json' : 'it is not shown';
  const problems = new Set();
  function problem(text) {
    if (problems.has(text)) return;
    problems.add(text);
    whenReady(() => {
      const box = document.getElementById('runProblems'), line = document.createElement('p');
      line.textContent = text;
      box.append(line);
      box.hidden = false;
    });
  }
  // Every data file names the job it came from. One left over from another run must not be shown.
  function belongs(file, value) {
    const same = id => String(id) === job;
    if (file === 'runs.json') return Array.isArray(value?.jobs) && value.jobs.length === 1 && same(value.jobs[0]?.id)
      && Object.entries(value.monitors || {}).every(([id, monitor]) => same(id) && (!monitor?.data || same(monitor.data.job_id)));
    if (file === 'chains.json') return true;
    for (const key of ['snapshot', 'stills', 'media']) if (value && Object.hasOwn(value, key)) return value[key] === null || same(value[key].job_id);
    return same(value?.job_id);
  }

  // run.json names the job and lists the files this run has; then open the job as a link to it would.
  const ready = (run ? realFetch(`${base}run.json`, {headers: {Accept: 'application/json'}}).then(response => response.ok ? response.json() : null) : Promise.resolve(null))
    .then(value => {
      if (!/^[1-9][0-9]{0,17}$/.test(String(value?.job_id ?? '')) || !Array.isArray(value.files)) return false;
      job = String(value.job_id);
      files = value.files;
      whenReady(() => { document.querySelector('.brand').href = `/?run=${run}`; });
      if (!files.includes('history.json')) problem('This run has no history.json, so the plots show only the samples saved in runs.json.');
      const url = new URL(location.href);
      if (url.searchParams.get('job') !== job) { url.searchParams.set('job', job); history.replaceState(history.state, '', url); }
      globalThis.dispatchEvent(new PopStateEvent('popstate', {state: history.state}));
      return true;
    }).catch(() => false)
    .then(found => {
      if (!found) whenReady(() => { document.documentElement.classList.add('run-missing'); document.getElementById('runMissing').hidden = false; });
      return found;
    });

  // The file or fixed value that answers one request; null when unknown.
  function route(url) {
    const params = url.searchParams;
    const name = url.pathname === '/api/index' ? params.get('route') : url.pathname.replace(/^\/api\//, '');
    if (name === 'session') return {value: {user: {name: 'Viewer'}, account: 'local'}};
    if (name === 'feedback/config') return {value: {enabled: false, error: 'Not part of this viewer.'}};
    if (name === 'runs') return {file: 'runs.json'};
    if (params.get('job') !== job) return null;
    // A run may leave any of these out.
    if (name === 'history' || name === 'variables' || name === 'engineering') return {file: `${name}.json`, missing: {snapshot: null}};
    if (name === 'media') return {file: 'media.json', missing: {media: null}};
    if (name === 'youtube') return {file: 'youtube.json', missing: {enabled: true, schema_version: 1, job_id: job, clips: []}};
    if (name === 'chains') return {file: 'chains.json', missing: {chains: []}};
    if (name === 'mesh-review') return {value: {review: null}};
    if (name === 'streamline-stills') {
      const target = params.get('target') || stillsTargets[0];
      return stillsTargets.includes(target) ? {file: `${target}.json`, missing: {enabled: true, stills: null}} : null;
    }
    return null;
  }
  async function answer(url, signal) {
    if (!await ready) return reply(401, {error: 'Run not found.'});
    signal?.throwIfAborted();
    const found = route(url);
    if (!found) return reply(404, {error: 'Not part of this viewer.'});
    if (found.value) return reply(200, found.value);
    if (found.missing && !files.includes(found.file)) return reply(200, found.missing);
    const response = await realFetch(base + found.file, {signal, headers: {Accept: 'application/json'}});
    const value = response.ok ? await response.json().catch(() => null) : null;
    signal?.throwIfAborted();
    if (value === null) {
      problem(`${found.file} is missing or is not valid JSON, so ${unused(found.file)}.`);
      return reply(404, {error: `${found.file} could not be read.`});
    }
    if (!belongs(found.file, value)) {
      problem(`${found.file} belongs to a different job than run.json (${job}), so ${unused(found.file)}.`);
      return reply(409, {error: `${found.file} belongs to a different job.`});
    }
    return reply(200, value);
  }
  globalThis.fetch = (input, init = {}) => {
    const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url, location.href);
    if (url.origin !== location.origin || !/^\/(api|auth)\//.test(url.pathname)) return realFetch(input, init);
    if (String(init.method || 'GET').toUpperCase() !== 'GET') return Promise.resolve(reply(405, {error: 'This page is read-only.'}));
    return answer(url, init.signal);
  };
  // streamline-stills.js maps each picture's checksum to its file here.
  globalThis.AeroExampleRun = Object.freeze({
    get job() { return job; },
    stillUrl: sha256 => /^[a-f0-9]{64}$/.test(sha256) ? `${base}images/${sha256}.png` : null
  });
})();
