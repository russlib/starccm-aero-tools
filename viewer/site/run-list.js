/* Read-only dashboard: list. Initialized by app.js. */
globalThis.AeroRunList = run => {
  'use strict';
  const typeGroups = [
    ['solves', 'Solves', ['solve', 'mesh+solve', 'resume']],
    ['meshes', 'Meshes', ['mesh']],
    ['renders', 'Renders', ['render']],
    ['post', 'Encodes & extracts', ['encode', 'extract']],
    ['preflights', 'Preflights', ['preflight']],
    ['other', 'Other', []]
  ];
  const typeStorageKey = 'aero-run-types';
  const defaultTypes = () => new Set(['solves']);
  // Filtering and counts use exactly the purpose shown on the card, including
  // the legacy monitor fallback when the collector has no recognized kind.
  const typeGroup = job => {
    const label = jobType(job);
    return typeGroups.find(([, , kinds]) => kinds.some(kind => jobTypes[kind] === label))?.[0] || 'other';
  };
  function parseTypes(value) {
    if (value === 'none') return new Set();
    if (typeof value !== 'string' || !value) return null;
    const values = value.split(',');
    return values.every(id => typeGroups.some(([key]) => key === id)) ? new Set(values) : null;
  }
  const serializeTypes = types => typeGroups.filter(([id]) => types.has(id)).map(([id]) => id).join(',') || 'none';
  function readTypes(search = '', storage = globalThis.localStorage) {
    if (search) {
      const params = new URLSearchParams(search);
      if (params.has('types')) return params.getAll('types').length === 1 ? parseTypes(params.get('types')) || defaultTypes() : defaultTypes();
    }
    try { return parseTypes(storage?.getItem(typeStorageKey)) || defaultTypes(); }
    catch (_) { return defaultTypes(); }
  }
  const failedStates = new Set(['FAILED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'BOOT_FAIL', 'DEADLINE']);
  const failedJob = job => run.terminal(job) && failedStates.has(run.stateOf(job));
  function typeCounts(jobs) {
    const counts = Object.fromEntries(typeGroups.map(([id]) => [id, {total: 0, running: 0, pending: 0, active: 0, failed: 0}]));
    for (const job of jobs) {
      const count = counts[typeGroup(job)], state = run.stateOf(job);
      count.total++;
      if (!run.terminal(job)) {
        if (state === 'PENDING') count.pending++;
        else if (state === 'RUNNING') count.running++;
        else count.active++;
      } else if (failedStates.has(state)) count.failed++;
    }
    return counts;
  }
  const currentJobs = () => (Array.isArray(run.snapshot?.jobs) ? run.snapshot.jobs : []).filter(job => job && job.id != null).slice(0,300);
  let chainFeedRevision = -1, chainFeedSource, chainFeedJobs;
  function getJobs() {
    // Freeze once per applied data revision; the array identity also fences
    // replacement input in integrations. No content scans on render or clock.
    if (chainFeedRevision !== run.contentRevision || chainFeedSource !== run.snapshot?.jobs || !chainFeedJobs) {
      chainFeedRevision = run.contentRevision;chainFeedSource = run.snapshot?.jobs;
      chainFeedJobs = Object.freeze(currentJobs().map(run.frozenCopy));
    }
    return chainFeedJobs;
  }
  const runName = job => job.display_name || job.run_name || job.name || 'Fir run';
  // Old combined feeds did not record the submitter. Supplied invalid values
  // must not be attributed to the legacy feed owner.
  const submitter = job => !Object.hasOwn(job, 'fir_user') ? 'cfdops'
    : typeof job.fir_user === 'string' && /^[a-z][a-z0-9_-]{0,31}$/.test(job.fir_user) ? job.fir_user : 'Unknown';
  const jobTypes = {mesh:'Mesh', solve:'Solve', 'mesh+solve':'Mesh + solve', resume:'Resume', preflight:'Preflight', render:'Render', encode:'Encode video', extract:'Extract results', audit:'Audit', other:'Other', unknown:'Unknown'};
  const jobType = job => {
    if (job.kind && job.kind !== 'unknown' && Object.hasOwn(jobTypes, job.kind)) return jobTypes[job.kind];
    const monitor = run.snapshot?.monitors?.[job.id];
    if (!job.ownership_unverified && monitor?.status === 'available' && monitor.data) return monitor.data.kind === 'mesh' ? 'Mesh' : 'Solve';
    return 'Unknown';
  };
  const modeNames = {'mesh-only':'Mesh only', 'mesh-solve':'Mesh and solve', solve:'Solve', preview:'Preview', render:'Render', encode:'Encode video'};
  function parentReference(job) {
    if (!/^[1-9][0-9]{0,17}$/.test(job.source_job || '') || String(job.source_job) === String(job.id)) return null;
    const parent = getJobs().find(candidate => String(candidate.id) === String(job.source_job));
    return parent ? jobLink(parent.id, `For job ${parent.id} \u00b7 ${jobType(parent)} \u00b7 ${runName(parent)}`)
      : run.node('span', 'job-meta', `For job ${job.source_job} (not in recent runs)`);
  }
  function jobLink(id, label) {
    const link = run.node('a', 'job-link', label); link.href = `/?job=${encodeURIComponent(id)}`;
    link.addEventListener('click', event => event.stopPropagation());
    link.addEventListener('keydown', event => event.stopPropagation());
    return link;
  }
  function meshCellCount(job) {
    const monitor = run.snapshot?.monitors?.[job.id];
    // Legacy monitors omit status; monitoring-copy fallbacks use the same cells fields.
    const data = (!monitor?.status || monitor.status === 'available') && (monitor?.data?.job_id == null || String(monitor.data.job_id) === String(job.id)) ? monitor?.data : null;
    return [data?.cells, data?.mesh?.cells].find(cells => Number.isSafeInteger(cells) && cells > 0) ?? null;
  }
  function chainSummary(job) {
    return run.snapshot?.chain_summaries_status === 'unavailable' ? undefined : run.snapshot?.chain_summaries?.[job.id];
  }
  function chainCardLabel(job,models) {
    if (run.snapshot?.chain_summaries_status === 'unavailable') return globalThis.AeroRunChain?.unavailableMessage ?? 'Chain details unavailable \u2014 refresh to retry';
    const prefix = chainSummary(job)?.status === 'complete' ? 'Verified \u00b7 ' : '';
    if (!globalThis.AeroRunChain) return prefix ? `${prefix}Chain` : 'Standalone job';
    if (prefix) return 'Verified \u00b7 open to check';
    const jobs = getJobs();
    const result = models?.get(String(job.id)) || globalThis.AeroRunChain.derive({job,jobs,artifacts:run.chainArtifacts(job,jobs),monitorFor: run.monitorFor,chainSummariesStatus:run.snapshot?.chain_summaries_status});
    for (const member of result.rows) models?.set(String(member.id),result);
    if (!result.related && !prefix) return chainSummary(job)?.status === 'partial' ? 'Recorded lineage' : 'Standalone job';
    const states = result.artifactStates ||= globalThis.AeroRunChain.requirements(job,jobs).map(item => globalThis.AeroRunData?.peek(item.kind,String(item.job.id),run.artifactJob(item.job.id,item.kind)).state || 'idle');
    if (!result.total) return `${prefix}Chain \u00b7 replaced`;
    if (states.includes('loading')) return `${prefix}Chain checking\u2026`;
    if (states.some(state => ['idle','queued'].includes(state))) return `${prefix}Chain \u00b7 ${result.total} steps`;
    return `${prefix}Chain ${result.done}/${result.total}${result.complete ? ' complete' : ''}`;
  }
  function refreshChainLabels() {
    if (!run.session) return;
    const models = new Map();
    for (const button of run.$('jobList').querySelectorAll('.job-button')) {
      const job = getJobs().find(row => String(row.id) === button.dataset.jobId), label = button.querySelector('.job-chain');
      if (job && label) label.textContent = chainCardLabel(job,models);
    }
  }
  function sortJobs(jobs, order = run.sortOrder) {
    const [key, direction] = order.split('-'), sign = direction === 'asc' ? 1 : -1;
    const value = job => {
      if (key === 'kind') return jobType(job);
      if (key === 'name') return runName(job);
      if (key === 'cells') return meshCellCount(job);
      // Never use job number, feed arrival, or monitor/wrapper start as time.
      const stamp = job.allocation_started_at ? Date.parse(job.allocation_started_at) : NaN;
      return Number.isFinite(stamp) ? stamp : null;
    };
    return [...jobs].sort((a, b) => {
      const av = value(a), bv = value(b);
      if (av === null || bv === null) return av === bv ? 0 : av === null ? 1 : -1;
      return sign * ((key === 'name' || key === 'kind') ? av.localeCompare(bv, undefined, {sensitivity: 'base', numeric: true}) : av - bv);
    });
  }
  function render() {
    if (!run.session) return;
    run.$('accountLabel').textContent = `${run.session.account || 'Runs'}`;
    run.renderFeed();
    globalThis.AeroUsage?.render(run.$('firUsage'), run.snapshot);
    const all = getJobs(), active = all.filter(job => !run.terminal(job)), history = all.filter(run.terminal);
    // Run-chain links select only a job actually present in the authorized feed.
    if (run.snapshot && run.linkedJob) {
      const linked = all.find(job => String(job.id) === run.linkedJob);
      run.missingLinkedJob = linked ? null : run.linkedJob;
      run.sharedJob = run.selected = null; run.linkedSelection = false;
      if (linked) { run.sharedJob = run.selected = run.linkedJob; run.linkedSelection = true; run.tab = run.terminal(linked) ? 'history' : 'active'; }
      run.linkedJob = null;
    }
    // Keep the selected run visible when its scheduler state becomes terminal.
    if (run.tab === 'active' && run.selected && history.some(job => String(job.id) === run.selected)) run.tab = 'history';
    run.$('activeCount').textContent = active.length;
    run.$('historyCount').textContent = history.length;
    run.$('pageTitle').textContent = run.tab === 'active' ? 'Active runs' : 'Run history';
    run.$('listTitle').textContent = run.tab === 'active' ? 'Active jobs' : 'Past runs';
    for (const [id, value] of [['activeTab', 'active'], ['historyTab', 'history']]) {
      if (run.tab === value) run.$(id).setAttribute('aria-current', 'page'); else run.$(id).removeAttribute('aria-current');
    }
    const inTab = run.tab === 'active' ? active : history;
    const jobs = sortJobs(inTab.filter(job => run.selectedTypes.has(typeGroup(job)) && (!run.failedOnly || typeGroup(job) !== 'solves' || failedJob(job)) && (!run.completeChainsOnly || chainSummary(job)?.status === 'complete')));
    const linked = run.linkedSelection && all.find(job => String(job.id) === run.selected);
    if (!linked && !jobs.some(job => String(job.id) === run.selected)) { run.selected = jobs.length ? String(jobs[0].id) : null; run.sharedJob = null; }
    // Wait for the first feed before replacing a pending one-shot deep link.
    // Automatic defaults stay unlinked; only a click or incoming link opts in.
    if (run.snapshot) saveSelectedJob(run.sharedJob);
    renderTypeFilters(inTab);
    run.$('runCount').textContent = `Showing ${jobs.length} of ${inTab.length} ${run.tab === 'active' ? 'active' : 'past'} jobs (${all.length} total)`;
    const outsideFilters = linked && !jobs.some(job => String(job.id) === run.selected);
    run.$('linkedRunNote').hidden = !run.missingLinkedJob && !outsideFilters;
    run.$('linkedRunNote').textContent = run.missingLinkedJob ? `Job #${run.missingLinkedJob} is not in recent runs.` : outsideFilters ? `Linked job #${run.selected} is open alongside the list; it is outside the current filters.` : '';
    const focusedId = document.activeElement?.dataset?.jobId;
    const cards = new Map([...run.$('jobList').querySelectorAll('.job-button')].map(card => [card.dataset.jobId, card]));
    const retained = new Set(jobs.map(job => String(job.id)));
    for (const card of cards.values()) if (!retained.has(card.dataset.jobId)) card.parentElement.remove();
    run.$('jobList').querySelector('.empty')?.remove();
    if (!jobs.length) run.$('jobList').append(run.node('p', 'empty', !run.selectedTypes.size ? 'No job types selected. Turn on a type above to show jobs.' : run.completeChainsOnly && run.snapshot?.chain_summaries_status === 'unavailable' ? 'Chain details unavailable. Turn off Complete chains only to view jobs; refresh to retry.' : run.completeChainsOnly ? 'No verified chains recorded in this list.' : inTab.length ? 'No jobs match the selected types in this tab. Turn on another type or switch tabs.' : run.tab === 'active' ? 'No active jobs in the latest snapshot.' : 'No completed run records received yet.'));
    const chainModels = new Map();
    for (const [index, job] of jobs.entries()) {
      let button = cards.get(String(job.id));
      if (!button) {
        button = run.node('button');
        const entry = run.node('div', 'job-entry'); entry.append(button);
        button.addEventListener('click', () => { run.linkedSelection = false; run.missingLinkedJob = null; run.scrollToDetail = String(job.id) !== run.selected; run.sharedJob = run.selected = String(job.id); render(); });
      }
      button.className = `job-button${String(job.id) === run.selected ? ' selected' : ''}`;
      button.type = 'button'; button.dataset.jobId = String(job.id);
      button.setAttribute('aria-pressed', String(String(job.id) === run.selected));
      // Keep the card and progress subtree attached during polling. Replacing
      // their ancestors would close a native ETA tooltip despite a stable ETA.
      const progress = button.querySelector('.run-progress') || run.renderRunProgress(job, run.snapshot?.monitors?.[job.id]);
      run.updateRunProgress(progress, job, run.snapshot?.monitors?.[job.id]);
      for (const child of [...button.children]) if (child !== progress) child.remove();
      for (const child of [run.node('span', 'job-id', `#${job.id}`), run.jobStatus(job), run.node('span', 'job-name', runName(job)), run.node('span', 'job-meta', `${run.textValue(job.cores)} cores · ${run.textValue(job.memory)} RAM · `), run.node('span', 'job-meta job-submitter', `Submitted by ${submitter(job)}`)]) {
        button.insertBefore(child, progress.parentNode === button ? progress : null);
      }
      if (job.run_name && job.display_name) button.insertBefore(run.node('span', 'job-meta', job.run_name), progress.parentNode === button ? progress : null);
      if (progress.parentNode !== button) button.append(progress);
      if (globalThis.AeroVariables) button.append(globalThis.AeroVariables.featured(job, run.snapshot?.monitors?.[job.id], {showCells:false}));
      const cells = meshCellCount(job);
      if (cells !== null || run.sortOrder.startsWith('cells-')) button.append(run.node('span', 'job-meta', cells !== null ? `${cells.toLocaleString()} mesh cells` : 'Mesh cells not reported'));
      button.append(run.node('span', 'job-meta job-chain', chainCardLabel(job,chainModels)));
      if (run.sortOrder.startsWith('time-')) button.append(run.node('span', 'job-meta', `Allocation: ${run.date(job.allocation_started_at)}`));
      const entry = button.parentElement;
      entry.classList.toggle('selected', String(job.id) === run.selected);
      entry.querySelector('.job-parent-link')?.remove();
      const parent = parentReference(job);
      if (parent) { parent.classList.add('job-parent-link'); entry.append(parent); }
      if (run.$('jobList').children[index] !== entry) run.$('jobList').insertBefore(entry, run.$('jobList').children[index] || null);
      if (focusedId === String(job.id)) button.focus({ preventScroll: true });
    }
    run.renderDetail(linked || jobs.find(job => String(job.id) === run.selected));
    run.observeCharts();
    run.scrollToDetail = false;
  }
  function saveSelectedJob(job = run.selected) {
    if (!globalThis.location?.href || !globalThis.history?.replaceState) return;
    const url = new URL(location.href);
    if (job) url.searchParams.set('job', job); else url.searchParams.delete('job');
    if (url.href !== location.href) globalThis.history.replaceState(globalThis.history.state, '', url);
  }
  function restoreRunLink() {
    const job = run.readLinkedJob();
    if (job === run.sharedJob) return;
    // Browser history is a new incoming link; replaceState never enters here.
    run.linkedJob = job; run.sharedJob = run.selected = run.missingLinkedJob = null;
    run.linkedSelection = false; run.scrollToDetail = false;
    if (run.session) render(); else run.updateSignInLink();
  }
  function saveTypes() {
    const value = serializeTypes(run.selectedTypes);
    try { globalThis.localStorage?.setItem(typeStorageKey, value); } catch (_) { /* Private browsing may deny storage. */ }
    const url = new URL(location.href);
    url.searchParams.set('types', value);
    globalThis.history.replaceState(globalThis.history.state, '', url);
  }
  function renderTypeFilters(jobs) {
    const counts = typeCounts(jobs), root = run.$('runTypeFilters');
    for (const [id, label] of typeGroups) {
      let button = root.querySelector(`[data-run-type="${id}"]`);
      if (!button) {
        button = run.node('button', 'run-type-toggle'); button.type = 'button'; button.dataset.runType = id;
        button.addEventListener('focus', () => button.scrollIntoView({block:'nearest', inline:'nearest', behavior:'instant'}));
        button.addEventListener('click', () => {
          if (run.selectedTypes.has(id)) run.selectedTypes.delete(id); else run.selectedTypes.add(id);
          if (id === 'solves' && !run.selectedTypes.has(id)) run.failedOnly = false;
          run.linkedSelection = false; saveTypes(); render();
        });
        root.append(button);
      }
      const count = counts[id], notes = ['running', 'pending', 'active', 'failed'].filter(key => count[key]).map(key => `${count[key]} ${key}`);
      button.textContent = `${label} (${count.total}${notes.length ? ` · ${notes.join(' · ')}` : ''})`;
      button.setAttribute('aria-pressed', String(run.selectedTypes.has(id)));
    }
    let failed = root.querySelector('[data-run-type="failed"]');
    if (!failed) {
      failed = run.node('button', 'run-type-toggle run-type-failed'); failed.type = 'button'; failed.dataset.runType = 'failed';
      failed.addEventListener('focus', () => failed.scrollIntoView({block:'nearest', inline:'nearest', behavior:'instant'}));
      failed.addEventListener('click', () => { run.failedOnly = !run.failedOnly; run.linkedSelection = false; render(); });
    }
    const solves = root.querySelector('[data-run-type="solves"]');
    if (solves.nextElementSibling !== failed) solves.after(failed);
    failed.hidden = !run.selectedTypes.has('solves');
    failed.textContent = `Failed (${counts.solves.failed})`;
    failed.setAttribute('aria-label', `Failed solves only (${counts.solves.failed})`);
    failed.setAttribute('aria-pressed', String(run.failedOnly));
  }

  return {
    readTypes,
    currentJobs,
    saveSelectedJob,
    get chainFeedRevision() { return chainFeedRevision; },
    set chainFeedRevision(value) { chainFeedRevision = value; },
    get chainFeedSource() { return chainFeedSource; },
    set chainFeedSource(value) { chainFeedSource = value; },
    get chainFeedJobs() { return chainFeedJobs; },
    set chainFeedJobs(value) { chainFeedJobs = value; },
    getJobs,
    meshCellCount,
    jobType,
    modeNames,
    refreshChainLabels,
    submitter,
    runName,
    get render() { return render; },
    set render(value) { render = value; },
    restoreRunLink,
    typeGroups,
    typeStorageKey,
    defaultTypes,
    typeGroup,
    parseTypes,
    serializeTypes,
    failedStates,
    failedJob,
    typeCounts,
    jobTypes,
    parentReference,
    jobLink,
    chainSummary,
    chainCardLabel,
    sortJobs,
    saveTypes,
    renderTypeFilters
  };
};
