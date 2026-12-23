/* Read-only dashboard: feed. Initialized by app.js. */
globalThis.AeroRunFeed = run => {
  'use strict';
  function showSignedOut(message = '', clearLink = false) {
    if (!clearLink && run.session) run.linkedJob = run.sharedJob || run.linkedJob;
    run.signinControl?.stop();
    run.cancelChartFit();
    globalThis.AeroRunData?.clear();
    run.chainObservations?.clear();
    document.dispatchEvent(new Event('aero:signed-out'));
    for (const section of run.mediaSections.values()) {
      section.destroy?.();
      const video = section.querySelector('video');
      if (video) { video.pause(); video.removeAttribute('src'); video.load(); }
    }
    run.mediaSections.clear();
    run.youtubeSections.clear();
    run.chartRanges.clear();
    run.runProgressSamples.clear();
    run.recentLabels.clear(); run.labelGeneration++;
    globalThis.AeroVariables?.clear();
    globalThis.AeroBaseline?.clear();
    for (const host of run.slotHosts) globalThis.AeroSlots.clear(host);
    for (const entry of run.mediaRequests.values()) { entry.button.disabled = true; entry.button.title = 'Sign in again to request media.'; entry.note.textContent = entry.button.title; }
    run.mediaRequests.clear(); run.mediaFeedbackAccess = null;
    run.sessionController?.abort(); run.sessionController = null; run.engineeringRequests.clear(); run.historyRequests.clear(); run.monitoringFeeds.clear(); run.monitoringView = null;
    run.ownershipViews.clear(); run.ownershipResets.clear();
    run.session = null; run.applySnapshot(null); run.selected = null; run.sharedJob = null; run.renameJob = null;
    run.linkedSelection = false; run.missingLinkedJob = null;
    if (clearLink) { run.linkedJob = null; run.saveSelectedJob(null); }
    run.chainFeedRevision = -1;run.chainFeedSource = undefined;run.chainFeedJobs = undefined;
    run.$('loading').hidden = true;
    run.$('login').hidden = false;
    run.$('dashboard').hidden = true;
    run.$('tabs').hidden = true;
    run.$('headerControls').hidden = true;
    run.$('identity').hidden = true;
    run.$('privateLabel').hidden = false;
    run.$('jobList').replaceChildren();
    run.$('firUsage')?.replaceChildren();
    run.$('runDetail').replaceChildren();
    run.observeCharts();
    run.$('runDetail').dataset.jobId = '';
    run.$('loginMessage').textContent = message;
    run.$('loginMessage').hidden = !message;
    updateSignInLink();
  }
  function updateSignInLink() {
    const loginLink = run.$('login').querySelector('a');
    if (loginLink) loginLink.href = /^[1-9][0-9]{0,17}$/.test(run.linkedJob || '')
      ? `/auth/login?returnTo=${encodeURIComponent('/?job=' + run.linkedJob)}` : '/auth/login';
  }
  function showSignedIn(value) {
    run.session = value;
    run.signinControl ||= globalThis.AeroFirSignin?.mount(run.$('firSignin'), () => showSignedOut('Sign in again to request Fir sign-in.'));
    if(document.querySelector('.feed-details').open)run.signinControl?.start();
    run.$('loading').hidden = true;
    run.$('login').hidden = true;
    run.$('dashboard').hidden = false;
    run.$('tabs').hidden = false;
    run.$('headerControls').hidden = false;
    run.$('identity').hidden = false;
    run.$('privateLabel').hidden = true;
    run.$('identityName').textContent = value.user?.name || 'Team member';
    run.$('accountLabel').textContent = `${value.account || 'Fir'} · FIR`;
  }
  async function request(url, options = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 20000);
    // A caller's signal (e.g. a slot's run switch) and the timeout both abort the fetch.
    const signal = options.signal ? AbortSignal.any([options.signal, controller.signal]) : controller.signal;
    try {
      const response = await fetch(url, { ...options, credentials: 'same-origin', cache: 'no-store', signal, headers: { Accept: 'application/json', ...options.headers } });
      signal.throwIfAborted();
      if (response.status === 401) { showSignedOut(run.session ? 'Your session has ended. Sign in to continue.' : ''); signal.throwIfAborted(); return null; }
      if (response.status === 403) { showSignedOut('Your identity is not approved for this dashboard. Ask the site owner to approve your account.'); signal.throwIfAborted(); return null; }
      if (response.status === 404 && url.startsWith('/api/youtube?')) return {enabled:false,clips:[]};
      if (!response.ok) {
        if (url === '/api/run-label' && response.status === 409) throw new Error('Another member renamed this run. Cancel, refresh and try again.');
        if (url === '/api/run-label' && response.status === 400) throw new Error('Use at most 100 characters without control characters.');
        throw new Error(`Request failed (${response.status}). Try again.`);
      }
      const body = response.status === 204 ? {} : await response.json();
      signal.throwIfAborted();
      return body;
    } finally { clearTimeout(timer); }
  }
  function renderFeed() {
    const interval = run.snapshot?.poll_interval_seconds;
    const thresholdMs = [30, 300].includes(interval) ? Math.max(90, 3 * interval) * 1000 : 90000;
    const stale = !run.snapshot || run.old(run.snapshot.received_at, thresholdMs) || run.old(run.snapshot.source_updated_at, thresholdMs);
    const disconnected = run.snapshot?.connection?.state && run.snapshot.connection.state !== 'connected';
    const lookback = run.snapshot?.accounting_lookback_seconds;
    const limited = [86400,3600,300].includes(lookback);
    const windowLabel = {86400:'day',3600:'hour',300:'5 minutes'}[lookback];
    const discoveryNote = limited ? `Accounting discovery covers the last ${windowLabel}. Older completed runs may be missing. Runs already kept by the collector remain listed.` : '';
    const label = !run.snapshot ? 'Waiting for monitoring' : disconnected ? 'Collector disconnected' : stale ? 'Monitoring feed outdated' : limited ? 'Recent history limited' : 'Monitoring feed current';
    run.$('feedState').replaceWith(Object.assign(run.status(label, disconnected ? 'bad' : stale || limited ? 'warn' : 'good'), { id: 'feedState' }));
    const connectionMessage = run.snapshot?.connection?.message;
    const healthyMessage = !disconnected && !stale && connectionMessage === 'Monitoring connection available.';
    run.$('feedWarning').hidden = !disconnected && !stale && !limited;
    run.$('feedWarning').classList.toggle('disconnected', Boolean(disconnected));
    run.$('feedWarningTitle').textContent = label;
    run.$('feedNote').textContent = healthyMessage ? '' : connectionMessage || '';
    const feedMessage = !disconnected && stale ? 'The last reported job state is shown. Missing updates do not prove a job stopped.' : healthyMessage ? '' : connectionMessage || '';
    run.$('feedMessage').textContent = [feedMessage, discoveryNote].filter(Boolean).join(' ');
    run.$('feedMessage').hidden = !run.$('feedMessage').textContent;
    run.$('receivedAt').textContent = `Received: ${run.date(run.snapshot?.received_at)}`;
    run.$('sourceAt').textContent = `Source: ${run.date(run.snapshot?.source_updated_at)}`;
    run.$('requestError').hidden = !run.error;
    run.$('requestError').textContent = run.error;
    run.$('refresh').disabled = run.pending;
    run.$('refresh').textContent = run.pending ? 'Refreshing…' : 'Refresh';
  }
  // Full documents are fetched only for the selected run. Each immutable hash
  // has its own entry, so an older response cannot replace a newer feed pointer.
  const historyKey = job => /^[a-f0-9]{64}$/.test(job?.history?.sha256 || '') ? `${job.id}|${job.history.sha256}` : null;
  function updateHistoryView(jobId, key) {
    const job = run.getJobs().find(item => String(item.id) === jobId), root = run.$('runDetail');
    if (!run.session || run.selected !== jobId || root.dataset.jobId !== jobId || historyKey(job) !== key || contentWithheld(job)) return;
    const monitor = root.querySelector('.run-monitor');
    if (!monitor) return;
    // Finish typing before replacing a chart. Drafts, applied bounds, hidden
    // monitors and Full range are retained by chartRanges across replacement.
    if (document.activeElement?.tagName === 'INPUT' && monitor.contains(document.activeElement)) {
      document.activeElement.addEventListener('blur', () => queueMicrotask(() => updateHistoryView(jobId, key)), {once:true});
      return;
    }
    const open = new Set([...monitor.querySelectorAll('details[open]')].map(element => element.dataset.key));
    const replacement = run.renderMonitoring(job, run.snapshot?.monitors?.[jobId], open);
    run.replaceMonitoring(monitor, replacement);
  }
  function historyFor(job) {
    if (contentWithheld(job)) return null;
    const key = historyKey(job);
    if (!key) return null;
    if (!run.historyRequests.has(key)) {
      const entry = {state:'loading'}, jobId = String(job.id), loadSession = run.session;
      run.historyRequests.set(key, entry);
      request(`/api/history?job=${encodeURIComponent(jobId)}`, {signal:(run.sessionController ||= new AbortController()).signal}).then(body => {
        if (run.session !== loadSession || run.historyRequests.get(key) !== entry) return;
        const value = body?.snapshot;
        if (body?.sha256 !== job.history.sha256 || value?.schema_version !== 1 || value.job_id !== jobId || value.updated_at !== job.history.updated_at ||
            !Array.isArray(value.series) || value.series.length > 32 || value.series.some(item => !item || !Array.isArray(item.points) || item.points.length > 20000) ||
            value.series.reduce((total, item) => total + item.points.length, 0) !== job.history.points) throw new Error('Invalid history snapshot.');
        entry.state = 'ready'; entry.snapshot = value;
      }).catch(() => {
        if (run.session === loadSession && run.historyRequests.get(key) === entry) entry.state = 'error';
      }).finally(() => {
        if (run.session === loadSession && run.historyRequests.get(key) === entry) updateHistoryView(jobId, key);
      });
    }
    return run.historyRequests.get(key);
  }
  function engineeringFor(jobId, direct = false, artifactSignal) {
    if (direct !== true && globalThis.AeroRunData) {
      const job = run.getJobs().find(row => String(row.id) === String(jobId));
      if (job && ['extract','render','encode'].includes(job.kind)) return Promise.resolve(null);
      return readArtifact('engineering',jobId);
    }
    jobId = String(jobId);
    if (!run.engineeringRequests.has(jobId)) {
      const promise = request(`/api/engineering?job=${encodeURIComponent(jobId)}`, { signal: AbortSignal.any([(run.sessionController ||= new AbortController()).signal,artifactSignal].filter(Boolean)) }).then(body => {
        if (!body) throw new Error('Signed out.');
        if (body.snapshot === null) return null;
        const value = body.snapshot;
        if (value?.schema_version !== 1 || value.job_id !== jobId || value.frame !== 'laboratory' || !value.source || !value.extraction ||
            !/^[a-f0-9]{64}$/.test(value.source.sha256 || '') || !value.derived || value.sample_kind !== 'saved-result-snapshot') throw new Error('Invalid metrics snapshot.');
        return run.frozenCopy(value);
      });
      // A missing export can appear later (including when a run finishes).
      const forget = () => { if (run.engineeringRequests.get(jobId) === promise) run.engineeringRequests.delete(jobId); };
      promise.then(value => { if (value === null) forget(); }, forget);
      run.engineeringRequests.set(jobId, promise);
    }
    return run.engineeringRequests.get(jobId);
  }
  const engineeringIdentities = new WeakMap();
  function artifactJob(id,kind) {
    const job = run.getJobs().find(row => String(row.id) === String(id)) || {id:String(id)};
    if(kind === 'youtube' && job.media)return {...job,artifact_media:job.media};
    if (kind !== 'engineering') return job;
    const jobs = run.getJobs();
    if (!engineeringIdentities.has(jobs)) engineeringIdentities.set(jobs,new Map());
    const identities = engineeringIdentities.get(jobs);
    if (identities.has(String(id))) return identities.get(String(id));
    const rows = globalThis.AeroRunChain?.family(job,jobs).rows || jobs;
    const extracts = rows.filter(row => row.kind === 'extract' && globalThis.AeroRunChain?.solveFor(row,jobs)?.id === job.id);
    const identity = {...job,artifact_engineering:[job.engineering?.state || null,job.engineering?.job_id || null],artifact_expected_extract:globalThis.AeroRunChain?.currentSuccessful(extracts)?.id || null,artifact_dependency:extracts.map(row => [row.id,row.state,row.lineage?.output_sha256 || null,row.updated_at || null,row.allocation_started_at || null]).sort((a,b) => String(a[0]).localeCompare(String(b[0])))};
    identities.set(String(id),identity);return identity;
  }
  function readArtifact(kind,id) {
    return globalThis.AeroRunData.read(kind,artifactJob(id,kind));
  }
  function chainArtifacts(job,jobs) {
    const values = run.chainObservations?.data(jobs) || {};
    for (const item of globalThis.AeroRunChain?.requirements(job,jobs) || []) {
      const data = values[item.job.id] ||= {};
      data.pending ||= [];data.errors ||= [];
      const entry = globalThis.AeroRunData?.peek(item.kind,String(item.job.id),artifactJob(item.job.id,item.kind));
      if (entry?.value !== undefined) data[item.kind] = entry.value;
      if (!entry || ['idle','queued','loading'].includes(entry.state)) data.pending.push(item.kind);
      else if (entry.error) data.errors.push(item.kind);
      else data[item.kind] = entry.value;
    }
    return values;
  }
  function ensureChainArtifacts(job) {
    if (!globalThis.AeroRunData || !globalThis.AeroRunChain) return;
    globalThis.AeroRunData.beginView(String(job.id));
    const jobs = run.getJobs(), wanted = globalThis.AeroRunChain.requirements(job,jobs);
    const group = globalThis.AeroRunChain.family(job,jobs), replaced = globalThis.AeroRunChain.replacements(group.rows);
    globalThis.AeroRunData.reconcile(wanted,[...replaced.keys()]);
    for (const item of wanted) readArtifact(item.kind,item.job.id).catch(() => {});
    const model = globalThis.AeroRunChain.derive({job,jobs,artifacts:chainArtifacts(job,jobs),monitorFor: run.monitorFor,chainSummariesStatus:run.snapshot?.chain_summaries_status});
    const videos = model.steps.filter(step => !step.excluded && ['render','encode'].includes(step.type));
    for (const step of videos) {
      if (globalThis.AeroRunChain.scheduler(step.job) !== 'done' || step.encodes?.some(row => globalThis.AeroRunChain.scheduler(row) !== 'done') ||
          step.substeps.find(part => part.label === 'on YouTube')?.status !== 'done') continue;
      for (const row of [step.job,...(step.encodes || [])])
        for (const kind of ['media','youtube']) globalThis.AeroRunData.freeze(kind,String(row.id));
    }
    if (videos.length && videos.every(step => step.status === 'done')) {
      const members = new Set(model.rows.map(row => String(row.id)));
      for (const item of wanted.filter(item => members.has(String(item.job.id)) && ['media','youtube'].includes(item.kind)))
        globalThis.AeroRunData.freeze(item.kind,String(item.job.id));
    }
  }
  if (globalThis.AeroRunArtifacts) globalThis.AeroRunData = globalThis.AeroRunArtifacts.create({
    load(kind,id,signal) {
      if (kind === 'engineering') {run.engineeringRequests.delete(id);return engineeringFor(id,true,signal);}
      return request(`/api/${kind}?job=${encodeURIComponent(id)}`,{signal:AbortSignal.any([signal,(run.sessionController ||= new AbortController()).signal])})
        .then(body => {if (!body) throw Error('Signed out.');return kind === 'media' ? body.media : body;});
    },
    changed() {run.invalidateSlots();run.refreshChainLabels();}
  });
  function ownershipDenied(job) {
    return job?.ownership_unverified === true || run.ownershipMessages.has(run.snapshot?.monitors?.[String(job?.id)]?.message);
  }
  function contentWithheld(job) {
    return ownershipDenied(job) || run.ownershipViews.get(String(job?.id))?.withheld === true;
  }
  function resetOwnershipContent(jobId) {
    // Slot disposal aborts requests and timers; generations also fence responses
    // from modules whose caches are keyed only by the reused numeric job ID.
    document.dispatchEvent(new Event('aero:artifact-reset'));
    globalThis.AeroRunData?.clear();
    if (run.slotHost) { globalThis.AeroSlots.clear(run.chainHost); globalThis.AeroSlots.clear(run.slotHost, {cache:true}); }
    globalThis.AeroVariables?.clear();
    globalThis.AeroEngineering?.clear();
    globalThis.AeroBaseline?.clear();
    run.sessionController?.abort(); run.sessionController = null;
    run.engineeringRequests.clear(); run.historyRequests.clear(); run.monitoringFeeds.clear(); run.monitoringView = null;
    run.chartRanges.clear(); run.runProgressSamples.delete(jobId); run.recentLabels.delete(jobId);
    for (const [identity, entry] of run.mediaRequests) if (identity.startsWith(`${jobId}:`)) { entry.button.disabled = true; entry.note.replaceChildren(); run.mediaRequests.delete(identity); }
    run.mediaSections.get(jobId)?.destroy?.(); run.mediaSections.delete(jobId);
    run.youtubeSections.get(jobId)?.destroy?.(); run.youtubeSections.delete(jobId);
    const root = run.$('runDetail');
    if (root.dataset.jobId === jobId) {
      globalThis.AeroCoP?.close?.();
      for (const video of root.querySelectorAll('video')) { video.pause?.(); video.removeAttribute?.('src'); video.load?.(); }
      run.renameJob = null; run.renameSequence++;
      root.replaceChildren();
    }
    run.ownershipResets.add(jobId);
  }
  function observeOwnership(job) {
    if (!job) return;
    const id = String(job.id), owner = run.submitter(job), denied = ownershipDenied(job), previous = run.ownershipViews.get(id);
    const changedOwner = previous && previous.owner !== owner;
    // An owner-only change is withheld for this feed too: cached artifact
    // pointers cannot establish that its payload belongs to the new submitter.
    const withheldSnapshot = changedOwner ? run.snapshot : previous?.withheldSnapshot;
    const withheld = denied || withheldSnapshot === run.snapshot;
    run.ownershipViews.set(id, {owner, denied, withheld, withheldSnapshot});
    if (previous && (changedOwner || previous.denied !== denied || previous.withheld !== withheld)) resetOwnershipContent(id);
  }
  function renameAvailability(button, job, note) {
    button.disabled = job.label_unavailable === true;
    button.title = button.disabled ? 'Shared names are unavailable. Refresh to retry.' : '';
    if (note) { note.hidden = !button.disabled; note.textContent = button.disabled ? 'Shared name unavailable; showing the original run name. Refresh to retry.' : ''; }
  }
  function rememberLabel(jobId, result) {
    run.recentLabels.set(jobId, {generation:++run.labelGeneration, display_name:result.display_name,
      label_revision:result.label_revision, label_unavailable:false});
  }
  function receiveSnapshot(result, startedGeneration) {
    run.applySnapshot(result);
    for (const job of result.jobs) observeOwnership(job);
    const presentOwners = new Set(result.jobs.map(job => String(job.id)));
    for (const id of run.ownershipViews.keys()) if (!presentOwners.has(id)) {
      resetOwnershipContent(id); run.ownershipViews.delete(id); run.ownershipResets.delete(id);
    }
    const currentHistories = new Set(result.jobs.map(historyKey).filter(Boolean));
    for (const [key, entry] of run.historyRequests) if (entry.state === 'error' || !currentHistories.has(key)) run.historyRequests.delete(key);
    result.jobs = result.jobs.map(job => {
      const saved = run.recentLabels.get(String(job.id));
      if (!saved || saved.generation <= startedGeneration) return job;
      return {...job, display_name:saved.display_name, label_revision:saved.label_revision, label_unavailable:false};
    });
    // The in-place local-label merge is another applied content update.
    run.contentChanged();
    run.chainObservations?.observe(run.getJobs());
    const present = new Set(result.jobs.map(job => String(job.id)));
    for (const id of run.monitoringFeeds.keys()) if (!present.has(id)) run.monitoringFeeds.delete(id);
    for (const [id, saved] of run.recentLabels) if (saved.generation <= startedGeneration || !present.has(id)) run.recentLabels.delete(id);
  }
  async function refresh() {
    if (!run.session || run.pending) return;
    const startedGeneration = run.labelGeneration, refreshSession = run.session, rechecking = !!run.snapshot;
    run.pending = true; run.lastRequest = Date.now(); run.error = ''; renderFeed();
    try { const result = await request('/api/runs'); if (result && run.session === refreshSession) receiveSnapshot(result, startedGeneration); }
    catch (failure) { run.error = failure.name === 'AbortError' ? 'The dashboard request timed out. The last data received is still shown.' : 'Couldn\'t refresh monitoring. The last data received is still shown. Try again.'; }
    finally { run.pending = false;if (rechecking) globalThis.AeroRunData?.beginPoll(); run.render(); if (rechecking) run.refreshMediaAccess(); run.refreshPublishedMedia(); }
  }

  return {
    get renderFeed() { return renderFeed; },
    set renderFeed(value) { renderFeed = value; },
    refresh,
    chainArtifacts,
    artifactJob,
    updateSignInLink,
    showSignedOut,
    contentWithheld,
    engineeringFor,
    request,
    ensureChainArtifacts,
    observeOwnership,
    renameAvailability,
    rememberLabel,
    readArtifact,
    historyKey,
    historyFor,
    showSignedIn,
    updateHistoryView,
    engineeringIdentities,
    ownershipDenied,
    resetOwnershipContent,
    receiveSnapshot
  };
};
