/* Read-only dashboard. Authentication and authorization are enforced by the API. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const doneStates = new Set(['COMPLETED', 'COMPLETE', 'FINISHED']);
  const terminalStates = new Set([...doneStates, 'FAILED', 'CANCELLED', 'CANCELED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'PREEMPTED', 'BOOT_FAIL', 'DEADLINE', 'REVOKED', 'STOPPED']);
  // "Failed" narrows the Solves group only; it is offered while Solves is on.
  let failedOnly = false;
  let selectedTypes;
  let linkedSelection = false;
  // Solid, saturated series colours in the spirit of STAR-CCM+ plot defaults (#61),
  // each at least 3:1 against the white plot area.
  const colors = ['#1f4fd8', '#e3241b', '#13994a', '#c47a00', '#0089a8', '#c4168f', '#6f42c1', '#8a5a1c', '#4d4d4d', '#7a9a00'];
  let scrollToDetail = false;
  let session = null, snapshot = null, selected = null, tab = 'active', pending = false, error = '', lastRequest = 0;
  let signinControl = null;
  // Only data writes advance this revision. Rendering and clock ticks never do.
  let contentRevision = 0;
  function contentChanged() {contentRevision++;}
  function applySnapshot(value) {snapshot = value;contentChanged();}
  function applyJobUpdate(jobId, changes) {
    const job = snapshot?.jobs?.find(row => String(row.id) === String(jobId));
    if (!job) return;
    Object.assign(job,changes);contentChanged();
  }
  function readLinkedJob() {
    const jobs = new URLSearchParams(globalThis.location?.search || '').getAll('job');
    const match = jobs.length === 1 && /^[1-9][0-9]{0,17}$/.exec(jobs[0]);
    return match && match[0] === jobs[0] ? jobs[0] : null;
  }
  let linkedJob = globalThis.location?.search ? readLinkedJob() : null;
  let sharedJob = null, missingLinkedJob = null;
  const chainObservations = globalThis.AeroRunChain?.createObservations();
  const mediaSections = new Map();
  const youtubeSections = new Map();
  const chartRanges = new Map();
  const recentLabels = new Map();
  let labelGeneration = 0;
  let chartSequence = 0;
  let sortOrder = 'time-desc', completeChainsOnly = false, renameJob = null, renameSequence = 0;
  // Registered run sections (slots.js). One host is kept across refreshes so
  // unchanged slot content is never rebuilt or detached.
  // The run chain sits beside the parameters; every other slot is a beta card.
  const slotHost = globalThis.AeroSlots ? Object.assign(document.createElement('div'), { className: 'run-slots', hidden: true }) : null;
  const chainHost = slotHost ? Object.assign(document.createElement('div'), { className: 'run-slots run-chain-host', hidden: true }) : null;
  const slotHosts = [chainHost, slotHost].filter(Boolean);
  const chainSlot = id => id === 'chain', betaSlot = id => id !== 'chain';
  // Bento run detail: persistent columns keep unchanged cards attached on refresh.
  let bentoMain = null, bentoSide = null, betaGroup = null, betaHeading = null, betaBody = null;
  let chartWidth = 440;
  let chartObserver = null, observedCharts = null, chartFitTimer = null;
  const mediaRequests = new Map();
  let mediaFeedbackAccess = null;
  let slotsQueued = false;
  // Valid saved metrics shared by every slot; absent snapshots and failures retry.
  const engineeringRequests = new Map();
  const historyRequests = new Map();
  const monitoringFeeds = new Map();
  let monitoringFeedSequence = 0;
  let monitoringView = null;
  let sessionController = null;
  const ownershipViews = new Map();
  const ownershipResets = new Set();
  const ownershipMessage = 'Monitoring withheld because scheduler ownership evidence is inconsistent.';
  const ownershipMessages = new Set([ownershipMessage, 'Monitoring withheld because scheduler ownership could not be verified.']);
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const numberFormatter = new Intl.NumberFormat(undefined,{maximumSignificantDigits:4});
  const dateFormatter = new Intl.DateTimeFormat(undefined,{year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'numeric',second:'numeric'});
  const number = value => finite(value) ? numberFormatter.format(value) : 'Unknown';
  const date = value => {
    const stamp = typeof value === 'number' ? value : Date.parse(value);
    return value != null && Number.isFinite(stamp) && Math.abs(stamp) <= 8640000000000000 ? dateFormatter.format(new Date(stamp)) : 'Not reported';
  };
  const duration = value => finite(value) && value >= 0 ? `${Math.floor(value / 3600)} h ${Math.floor(value % 3600 / 60)} min` : 'Unknown';
  const ram = bytes => finite(bytes) && bytes >= 0 ? `${number(bytes / 1024 ** 3)} GiB` : 'Unknown';
  const textValue = value => ['string', 'number'].includes(typeof value) && String(value).length ? String(value) : 'Unknown';
  const stateOf = job => String(job?.state || 'UNKNOWN').toUpperCase().split(/[ +]/)[0];
  const terminal = job => job.ownership_unverified === true || terminalStates.has(stateOf(job));
  const old = (value, thresholdMs = 90000) => !Number.isFinite(Date.parse(value)) || Date.now() - Date.parse(value) > thresholdMs;
  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = String(text);
    return element;
  }
  function svg(tag, attributes = {}, text) {
    const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, String(value));
    if (text !== undefined) element.textContent = String(text);
    return element;
  }
  function status(label, kind = '') {
    const element = node('span', `status ${kind}`);
    element.append(node('span', 'dot'), node('span', '', label));
    return element;
  }
  function fact(label, value, note) {
    const element = node('div');
    element.append(node('dt', '', label), node('dd', '', value));
    if (note) element.append(node('small', '', note));
    return element;
  }
  function facts(items, className = '') {
    const element = node('dl', `facts ${className}`);
    for (const item of items) element.append(fact(...item));
    return element;
  }
  function empty(title, message) {
    const element = node('div', 'empty-detail');
    element.append(node('h2', '', title), node('p', '', message));
    return element;
  }
  // Factories share live state through this context. Register every factory
  // before installing listeners or starting requests.
  const run = {};
  Object.defineProperties(run, {
    terminal: {get: () => terminal},
    stateOf: {get: () => stateOf},
    bentoMain: {get: () => bentoMain, set: value => { bentoMain = value; }},
    node: {get: () => node},
    bentoSide: {get: () => bentoSide, set: value => { bentoSide = value; }},
    betaGroup: {get: () => betaGroup, set: value => { betaGroup = value; }},
    betaHeading: {get: () => betaHeading, set: value => { betaHeading = value; }},
    betaBody: {get: () => betaBody, set: value => { betaBody = value; }},
    finite: {get: () => finite},
    snapshot: {get: () => snapshot, set: value => { snapshot = value; }},
    old: {get: () => old},
    duration: {get: () => duration},
    $: {get: () => $},
    selected: {get: () => selected, set: value => { selected = value; }},
    session: {get: () => session, set: value => { session = value; }},
    lastRequest: {get: () => lastRequest, set: value => { lastRequest = value; }},
    contentRevision: {get: () => contentRevision, set: value => { contentRevision = value; }},
    sortOrder: {get: () => sortOrder, set: value => { sortOrder = value; }},
    linkedJob: {get: () => linkedJob, set: value => { linkedJob = value; }},
    sharedJob: {get: () => sharedJob, set: value => { sharedJob = value; }},
    signinControl: {get: () => signinControl, set: value => { signinControl = value; }},
    chainObservations: {get: () => chainObservations},
    mediaSections: {get: () => mediaSections},
    youtubeSections: {get: () => youtubeSections},
    chartRanges: {get: () => chartRanges},
    recentLabels: {get: () => recentLabels},
    labelGeneration: {get: () => labelGeneration, set: value => { labelGeneration = value; }},
    slotHosts: {get: () => slotHosts},
    mediaRequests: {get: () => mediaRequests},
    mediaFeedbackAccess: {get: () => mediaFeedbackAccess, set: value => { mediaFeedbackAccess = value; }},
    sessionController: {get: () => sessionController, set: value => { sessionController = value; }},
    engineeringRequests: {get: () => engineeringRequests},
    historyRequests: {get: () => historyRequests},
    monitoringFeeds: {get: () => monitoringFeeds},
    monitoringView: {get: () => monitoringView, set: value => { monitoringView = value; }},
    ownershipViews: {get: () => ownershipViews},
    ownershipResets: {get: () => ownershipResets},
    applySnapshot: {get: () => applySnapshot},
    renameJob: {get: () => renameJob, set: value => { renameJob = value; }},
    linkedSelection: {get: () => linkedSelection, set: value => { linkedSelection = value; }},
    missingLinkedJob: {get: () => missingLinkedJob, set: value => { missingLinkedJob = value; }},
    status: {get: () => status},
    date: {get: () => date},
    error: {get: () => error, set: value => { error = value; }},
    pending: {get: () => pending, set: value => { pending = value; }},
    tab: {get: () => tab, set: value => { tab = value; }},
    selectedTypes: {get: () => selectedTypes, set: value => { selectedTypes = value; }},
    failedOnly: {get: () => failedOnly, set: value => { failedOnly = value; }},
    completeChainsOnly: {get: () => completeChainsOnly, set: value => { completeChainsOnly = value; }},
    scrollToDetail: {get: () => scrollToDetail, set: value => { scrollToDetail = value; }},
    textValue: {get: () => textValue},
    readLinkedJob: {get: () => readLinkedJob},
    number: {get: () => number},
    svg: {get: () => svg},
    colors: {get: () => colors},
    chartSequence: {get: () => chartSequence, set: value => { chartSequence = value; }},
    doneStates: {get: () => doneStates},
    facts: {get: () => facts},
    ram: {get: () => ram},
    chartFitTimer: {get: () => chartFitTimer, set: value => { chartFitTimer = value; }},
    observedCharts: {get: () => observedCharts, set: value => { observedCharts = value; }},
    chartWidth: {get: () => chartWidth, set: value => { chartWidth = value; }},
    chartObserver: {get: () => chartObserver, set: value => { chartObserver = value; }},
    slotHost: {get: () => slotHost},
    chainHost: {get: () => chainHost},
    chainSlot: {get: () => chainSlot},
    betaSlot: {get: () => betaSlot},
    slotsQueued: {get: () => slotsQueued, set: value => { slotsQueued = value; }},
    ownershipMessages: {get: () => ownershipMessages},
    renameSequence: {get: () => renameSequence, set: value => { renameSequence = value; }},
    empty: {get: () => empty},
    applyJobUpdate: {get: () => applyJobUpdate},
    ownershipMessage: {get: () => ownershipMessage},
    monitoringFeedSequence: {get: () => monitoringFeedSequence, set: value => { monitoringFeedSequence = value; }},
    contentChanged: {get: () => contentChanged}
  });
  Object.defineProperties(run, Object.getOwnPropertyDescriptors(globalThis.AeroRunHeader(run)));
  Object.defineProperties(run, Object.getOwnPropertyDescriptors(globalThis.AeroRunCharts(run)));
  Object.defineProperties(run, Object.getOwnPropertyDescriptors(globalThis.AeroRunList(run)));
  Object.defineProperties(run, Object.getOwnPropertyDescriptors(globalThis.AeroRunDetail(run)));
  Object.defineProperties(run, Object.getOwnPropertyDescriptors(globalThis.AeroRunMedia(run)));
  Object.defineProperties(run, Object.getOwnPropertyDescriptors(globalThis.AeroRunFeed(run)));
  // Some browsers deny storage access altogether; URL filters still work.
  try { selectedTypes = run.readTypes(globalThis.location?.search); }
  catch (_) { selectedTypes = run.readTypes(globalThis.location?.search, null); }

  globalThis.AeroSlots?.subscribe(run.invalidateSlots);
  globalThis.addEventListener?.('popstate', run.restoreRunLink);
  $('refresh').addEventListener('click', run.refresh);
  document.querySelector('.feed-details').addEventListener('toggle', event => {
    if(session && event.target.open)signinControl?.start();else signinControl?.stop();
  });
  $('runSort').addEventListener('change', () => { sortOrder = $('runSort').value; run.render(); });
  $('completeChainsOnly').addEventListener('change', () => { completeChainsOnly = $('completeChainsOnly').checked; run.render(); });
  $('autoRefresh').addEventListener('change', () => { if ($('autoRefresh').checked) run.refresh(); });
  $('activeTab').addEventListener('click', () => { tab = 'active'; sharedJob = selected = missingLinkedJob = null; linkedSelection = false; run.render(); });
  $('historyTab').addEventListener('click', () => { tab = 'history'; sharedJob = selected = missingLinkedJob = null; linkedSelection = false; run.render(); });
  $('logout').addEventListener('click', async () => {
    $('logout').disabled = true;
    try {
      const response = await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin', headers: { 'X-Requested-With': 'Aero' } });
      if (!response.ok) throw new Error('Sign-out failed');
      run.showSignedOut('You have signed out of Aero.', true);
    } catch (_) { error = 'Couldn\'t sign you out. Try again.'; run.renderFeed(); }
    finally { $('logout').disabled = false; }
  });
  document.addEventListener('visibilitychange', run.clockTick);
  setInterval(() => {
    run.clockTick();
  }, 5000);
  (async () => {
    try {
      const value = await run.request('/api/session');
      if (value?.user) { run.showSignedIn(value); run.render(); await run.refresh(); }
      else if (value) run.showSignedOut();
    } catch (_) { run.showSignedOut('Sign-in is unavailable. Try again in a minute.'); }
  })();
})();
