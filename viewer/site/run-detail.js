/* Read-only dashboard: detail. Initialized by app.js. */
globalThis.AeroRunDetail = run => {
  'use strict';
  function ensureBento() {
    if (run.bentoMain) return;
    run.bentoMain = run.node('div', 'bento-col bento-main'); run.bentoSide = run.node('div', 'bento-col bento-side');
    // Collapsed by default; the element persists, so a user's choice survives refreshes.
    run.betaGroup = run.node('details', 'beta-group'); run.betaGroup.open = true; run.betaHeading = run.node('summary', 'beta-heading');
    run.betaGroup.setAttribute('aria-labelledby', 'betaTitle'); run.betaHeading.setAttribute('role', 'button'); run.betaHeading.setAttribute('aria-labelledby', 'betaTitle'); run.betaBody = run.node('div', 'beta-body');
  }
  function renderMesh(root, job, data) {
    if (run.doneStates.has(run.stateOf(job)) && globalThis.AeroMeshReview) {
      root.append(globalThis.AeroMeshReview.mount(String(job.id), status => run.showSignedOut(status === 403 ? 'Your identity is not approved for this dashboard.' : 'Your session has ended. Sign in to continue.')));
      const details = run.node('details', 'mesh-job-details');
      details.dataset.key = `mesh-job-details-${job.id}`;
      details.append(run.node('summary', '', 'Mesh job details'));
      root.append(details); root = details;
    }
    const mesh = data.mesh || {}, resources = data.resources || {};
    if (mesh.private_progress === true) {
      root.append(run.node('p', 'mesh-note', "Mesh progress isn't shared for this run; the cell count appears when meshing completes."));
      return;
    }
    const stages = { starting: 'Starting', loading: 'Loading case', preflight: 'Checking case', clearing_mesh: 'Clearing previous mesh', meshing: 'Generating mesh', mesh_report: 'Preparing mesh report', saving_mesh: 'Saving mesh', finalizing: 'Finalizing mesh output', completed: 'Mesh saved', failed: 'Meshing stopped', unknown: 'Not reported' };
    const threshold = [30, 300].includes(run.snapshot?.poll_interval_seconds) ? Math.max(90, 3 * run.snapshot.poll_interval_seconds) * 1000 : 90000;
    const disconnected = run.snapshot?.connection?.state && run.snapshot.connection.state !== 'connected';
    const stale = disconnected || run.old(data.updated_at, threshold);
    const memoryStale = !run.finite(resources.sampled_at_unix) || Date.now() - resources.sampled_at_unix * 1000 > threshold;
    const lastReported = run.terminal(job) || stale || memoryStale;
    if (stale && !run.terminal(job)) root.append(run.node('p', 'alert', 'Mesh monitoring is outdated. The stage and RAM show the last reported values. The scheduler state appears above.'));
    else if (memoryStale && !run.terminal(job)) root.append(run.node('p', 'alert', 'RAM monitoring is outdated or lacks a sample timestamp. The last reported measurements are shown.'));
    root.append(run.node('p', 'update', `Monitor update: ${run.date(data.updated_at)} · Mesh process: ${run.textValue(data.state)}`));
    root.append(run.facts([
      [run.terminal(job) || stale ? 'Last reported stage' : 'Stage', stages[mesh.stage] || 'Not reported'],
      ['Mesh operation', mesh.operation || 'Not reported'],
      [run.terminal(job) ? 'Last reported phase' : 'Phase', mesh.phase || 'Not reported'],
      ['Mesh process elapsed', run.duration(data.elapsed_seconds)]
    ], 'mesh-stages'));
    root.append(run.node('p', 'mesh-note', 'This run saves the mesh without solving. Mesh stages have no completion percentage or finish estimate.'));
    const peak = run.finite(resources.kernel_peak_bytes) ? resources.kernel_peak_bytes : resources.sampled_peak_bytes;
    // A multi-node job samples its first node only, so it compares with one node's allocation.
    const scope = run.memoryScope(job, data), first = scope.firstNode ? 'first-node ' : '';
    const limit = scope.firstNode ? scope.perNodeBytes : run.requestedMemory(job), current = resources.current_bytes;
    root.append(run.facts([
      [lastReported ? `Last reported ${first}RAM` : `Current ${first || 'job '}RAM`, run.ram(current), 'Includes file cache'],
      [`Peak ${first || 'job '}RAM`, run.ram(peak), run.finite(resources.kernel_peak_bytes) ? 'Kernel peak' : 'Sampled peak'],
      [scope.firstNode ? 'RAM allocation per node' : 'RAM allocation', run.ram(limit), run.terminal(job) ? 'Job ended; allocation released' : scope.firstNode ? `Per node of ${scope.nodes}` : 'Scheduler request']
    ], 'metrics'));
    if (run.finite(current) && current >= 0 && run.finite(limit)) {
      const percent = current / limit * 100, box = run.node('div', 'memory-usage');
      const label = run.node('p', '', `${lastReported ? `Last reported ${first}RAM` : scope.firstNode ? 'First-node RAM' : 'RAM'}: ${run.number(percent)}% of ${scope.firstNode ? 'per-node ' : ''}allocation`);
      label.id = 'meshMemoryLabel';
      const meter = run.node('meter'); meter.min = 0; meter.max = limit; meter.value = Math.min(current, limit);
      meter.low = limit * .75; meter.high = limit * .9; meter.optimum = 0;
      meter.setAttribute('aria-labelledby', label.id);
      meter.setAttribute('aria-valuetext', `${run.ram(current)} of ${run.ram(limit)}; ${run.number(percent)} percent of RAM allocation`);
      box.append(label, meter, run.node('p', 'mesh-note', 'RAM usage, not mesh completion. Memory demand can change between stages.'));
      root.append(box);
    }
    root.append(run.node('p', 'update', `Memory sample: ${run.date(run.finite(resources.sampled_at_unix) ? resources.sampled_at_unix * 1000 : null)}${run.terminal(job) ? ' · Historical measurement; this job is no longer running.' : ''}`));
    const messages = [...(Array.isArray(data.errors) ? data.errors : []), ...(Array.isArray(data.warnings) ? data.warnings : [])].slice(0, 20);
    if (messages.length) {
      const box = run.node('div', `alert${data.errors?.length ? ' error' : ''}`), list = run.node('ul');
      box.append(run.node('strong', '', 'Mesh messages'));
      for (const message of messages) list.append(run.node('li', '', message));
      box.append(list); root.append(box);
    }
    const support = run.node('section', 'support'), checkpoint = data.checkpoint?.complete === true ? data.checkpoint : null;
    support.append(run.node('h4', '', 'Saved mesh'));
    if (checkpoint) support.append(run.node('p', 'checkpoint-name', checkpoint.name || 'meshed.sim'), run.node('p', '', `${run.ram(checkpoint.size_bytes)} · ${run.date(checkpoint.modified_at)}`), run.node('p', '', 'Saved on Fir. Mesh quality still needs review before solving.'));
    else support.append(run.node('p', '', 'No completed mesh file reported yet.'));
    root.append(support);
  }
  // Insert only out-of-place children so unchanged cards are never detached.
  function place(parent, nodes) {
    if (typeof parent.insertBefore !== 'function') { parent.replaceChildren(...nodes); return; }
    // Remove obsolete siblings first. Leaving an old header ahead of retained
    // columns would move those columns and blur their focused controls.
    const retained = new Set(nodes);
    for (const child of [...parent.children]) if (!retained.has(child)) child.remove();
    nodes.forEach((child, index) => { if (parent.children[index] !== child) parent.insertBefore(child, parent.children[index] || null); });
  }
  function betaHeadingFor() {
    if (!run.betaHeading.firstChild) {
      const title = run.node('span', 'beta-title', 'Aero balance and metrics'); title.id = 'betaTitle';
      const text = run.node('span'); text.append(title, run.node('span', 'beta-note', 'Experimental views. Check values against the saved results before relying on them.'));
      run.betaHeading.append(text);
    }
    return run.betaHeading;
  }
  // Slots receive frozen copies so they cannot change dashboard state.
  const frozenCopy = value => {
    if (value == null || typeof value !== 'object') return value;
    const copy = JSON.parse(JSON.stringify(value)), freeze = item => {
      if (item && typeof item === 'object' && !Object.isFrozen(item)) { Object.freeze(item); for (const child of Object.values(item)) freeze(child); }
      return item;
    };
    return freeze(copy);
  };
  const monitorCopies = new WeakMap();
  function monitorFor(jobId) {
    const monitor = run.snapshot?.monitors?.[String(jobId)];
    if (monitor == null || typeof monitor !== 'object') return undefined;
    if (monitorCopies.get(monitor)?.revision !== run.contentRevision) monitorCopies.set(monitor,{revision:run.contentRevision,value:frozenCopy(monitor)});
    return monitorCopies.get(monitor).value;
  }
  function slotContext(job) {
    const jobId = String(job.id), monitor = monitorFor(jobId);
    return Object.freeze({ jobId, job:frozenCopy(job), monitor, jobs: run.getJobs(), terminal: run.terminal(job), meshOnly: monitor?.data?.kind === 'mesh',
      chainSummariesStatus:run.snapshot?.chain_summaries_status, artifacts:frozenCopy(run.chainArtifacts(job,run.getJobs())), monitorFor, engineering: (id = jobId) => run.engineeringFor(id), request: run.request,
      youtube: id => globalThis.AeroRunData ? run.readArtifact('youtube', String(id)) : run.request(`/api/youtube?job=${encodeURIComponent(id)}`), invalidate: invalidateSlots });
  }
  function updateSlots(job) {
    if (job && !run.contentWithheld(job)) run.ensureChainArtifacts(job);
    if (run.slotHost && job && !run.contentWithheld(job)) {
      const ctx = slotContext(job);
      globalThis.AeroSlots.update(run.chainHost,ctx.job,ctx,run.chainSlot);
      globalThis.AeroSlots.update(run.slotHost,ctx.job,ctx,run.betaSlot);
    }
  }
  function invalidateSlots() {
    if (run.slotsQueued) return;
    run.slotsQueued = true;
    queueMicrotask(() => {
      run.slotsQueued = false;
      const root = run.$('runDetail'), job = run.getJobs().find(item => String(item.id) === run.selected);
      if (run.session && job && run.slotHost && root.contains(run.slotHost) && root.dataset.jobId === String(job.id)) updateSlots(job);
    });
  }
  function renderDetail(job) {
    run.observeOwnership(job);
    const withheld = run.contentWithheld(job), resetOwnership = run.ownershipResets.delete(String(job?.id));
    let slotsUpdated = false;
    // Slots own their <details>; only keyed dashboard sections are reopened here.
    const ownDetails = element => element.dataset.key && !run.slotHosts.some(host => host.contains(element));
    const root = run.$('runDetail'), open = new Set([...root.querySelectorAll('details[open]')].filter(ownDetails).map(element => element.dataset.key));
    const switched = root.dataset.jobId !== (job ? String(job.id) : '');
    if (switched) run.cancelChartFit();
    const existingRename = root.querySelector('.detail-heading button');
    if (!withheld && !resetOwnership && existingRename && root.dataset.jobId === String(job?.id)) {
      run.renameAvailability(existingRename, job, root.querySelector('.label-availability'));
      const existingTitle = root.querySelector('.detail-heading h2');
      if (existingTitle) existingTitle.textContent = run.runName(job);
    }
    // Header, chips and parameters stay live even while settings controls keep focus.
    if (!withheld && !resetOwnership && job && root.dataset.jobId === String(job.id)) {
      const owner = root.querySelector('.detail-submitter');
      if (owner) owner.textContent = `Submitted by ${run.submitter(job)}`;
      const monitor = run.snapshot?.monitors?.[String(job.id)];
      root.querySelector('.job-status')?.replaceWith(run.jobStatus(job));
      root.querySelector('.queue-status')?.replaceWith(run.queueStatus(job));
      run.updateDetailMeta(root, job);
      run.updateRunProgress(root.querySelector('.run-progress'), job, monitor);
      run.updateRunCompute(root.querySelector('.run-compute'), job, monitor);
      const chips = root.querySelector('.detail-variable-chips');
      if (chips) chips.replaceChildren(...run.detailChips(job, monitor).children);
      root.querySelector('.run-params')?.replaceWith(run.paramsCard(job, monitor));
      if (run.slotHost && root.contains(run.slotHost)) { updateSlots(job); slotsUpdated = true; }
      if (document.activeElement?.closest?.('.run-variables')) {
        const existing = root.querySelector('.run-monitor'), replacement = run.renderMonitoring(job, monitor, open);
        if (existing) run.replaceMonitoring(existing, replacement);
      }
    }
    // Refresh settings independently while preserving focused controls/media.
    if (!withheld && !resetOwnership && job && globalThis.AeroVariables && root.dataset.jobId === String(job.id)) {
      const existingVariables = root.querySelector('.run-variables');
      if (existingVariables) {
        const variables = globalThis.AeroVariables.mount(job, run.getJobs(), status => run.showSignedOut(status === 403 ? 'Your identity is not approved for this dashboard.' : 'Your session has ended. Sign in to continue.'));
        if (variables !== existingVariables) existingVariables.replaceWith(variables);
      }
    }
    // Keep the info-dot opener attached while its static modal has focus.
    const preserve = !withheld && !resetOwnership && !switched;
    if (preserve && globalThis.AeroCoP?.isOpen()) return;
    if (root.dataset.jobId !== String(job?.id)) run.renameJob = null;
    // Do not replace focused range inputs while a user is typing during refresh.
    if (preserve && root.dataset.jobId === String(job?.id) && (run.renameJob === String(job?.id) || document.activeElement?.closest?.('.run-variables') || document.activeElement?.tagName === 'INPUT' && document.activeElement?.closest?.('.chart-controls'))) return;
    // Keep loaded media attached even when paused: detaching it can reload the
    // source or reset the player while only chain metadata is being refreshed.
    const playing = root.querySelector('video');
    if (preserve && job && root.dataset.jobId === String(job.id) && (root.querySelector('.youtube-media iframe') || playing)) {
      const existing = root.querySelector('.run-monitor'), replacement = run.renderMonitoring(job, run.snapshot?.monitors?.[String(job.id)], open);
      if (existing) run.replaceMonitoring(existing, replacement);
      // Shared names can change while playback retains the existing DOM.
      const title = root.querySelector('.detail-heading h2');
      if (title) title.textContent = run.runName(job);
      return;
    }
    if (playing && root.dataset.jobId !== String(job?.id || '')) playing.pause();
    // Only clicking a different run scrolls to its detail heading. Initial load,
    // tab changes, automatic fallback selection and refresh keep the page position.
    const resetScroll = switched && !!root.dataset.jobId && run.scrollToDetail;
    run.scrollToDetail = false;
    root.dataset.jobId = job ? String(job.id) : '';
    root.className = `run-detail${job && !withheld ? ' bento' : ''}`;
    if (!job) {
      for (const host of run.slotHosts) globalThis.AeroSlots.clear(host);
      root.replaceChildren(run.empty(run.tab === 'active' ? 'No active runs' : 'No run history yet', run.tab === 'active' ? 'Active jobs appear after the collector publishes them. Refresh loads the saved feed without starting jobs.' : 'Finished and failed jobs appear here once the collector keeps them. Fir accounting history may contain additional jobs.'));
      return;
    }
    const header = preserve && root.querySelector('.detail-header') || run.node('header', 'detail-card detail-header');
    run.populateDetailHeader(job, header);
    run.updateDetailMeta(header, job);
    // Signed-in dashboard only (run-publish.js); absent on the public pages.
    globalThis.AeroPublish?.sync(header, job, run.snapshot?.monitors?.[String(job.id)], {withheld, done: run.doneStates.has(run.stateOf(job)),
      signedOut: status => run.showSignedOut(status === 403 ? 'Your identity is not approved for this dashboard.' : 'Your session has ended. Sign in to continue.')});
    if (withheld) {
      header.querySelector('button').disabled = true;
      const blocked = run.node('section', 'run-monitor');
      const reason = run.snapshot?.monitors?.[String(job.id)]?.message;
      blocked.append(run.node('p', 'alert', run.ownershipMessages.has(reason) ? reason : run.ownershipMessage));
      place(root, [header, blocked]);
      return;
    }
    const monitor = run.snapshot?.monitors?.[String(job.id)], data = monitor?.data;
    if (!header.querySelector('.detail-variable-chips')) header.append(run.detailChips(job, monitor));
    if (!header.querySelector('.run-progress')) header.append(run.renderRunProgress(job, monitor));
    if (!header.querySelector('.run-compute')) header.append(run.renderRunCompute(job, monitor));
    // Bento order (also the phone reading order): monitoring, parameters, chain,
    // video, settings, then the beta group.
    ensureBento();
    const meshOnly = data?.kind === 'mesh', main = [run.renderMonitoring(job, monitor, open)], side = [run.paramsCard(job, monitor)];
    if (run.chainHost) side.push(run.chainHost);
    if (run.terminal(job)) {
      if (!meshOnly) main.push(run.mediaSection(String(job.id)));
      if (globalThis.AeroYouTube) {
        const jobId = String(job.id);
        if (!run.youtubeSections.has(jobId)) run.youtubeSections.set(jobId, globalThis.AeroYouTube.create({jobId, mediaStatus:() => run.getJobs().find(job => String(job.id) === jobId)?.media, canRequest:() => run.mediaSections.get(jobId)?.hasExport?.() === true, request:() => run.mediaRequest(jobId, 'YouTube copy'), load:id => globalThis.AeroRunData ? run.readArtifact('youtube',id) : run.request(`/api/youtube?job=${encodeURIComponent(id)}`)}));
        main.push(run.youtubeSections.get(jobId));
      }
      // Stills come from completed solves; the section hides itself while the feature is off.
      if (!meshOnly && run.doneStates.has(run.stateOf(job)) && globalThis.AeroStreamlineStills)
        main.push(globalThis.AeroStreamlineStills.mount(String(job.id), status => run.showSignedOut(status === 403 ? 'Your identity is not approved for this dashboard.' : 'Your session has ended. Sign in to continue.'), () => run.getJobs().find(row => String(row.id) === String(job.id))?.media));
    }
    place(run.bentoMain, main); place(run.bentoSide, side);
    const beta = [];
    if (run.slotHost) beta.push(run.slotHost);
    if (!meshOnly && globalThis.AeroEngineering) beta.push(globalThis.AeroEngineering.mount(String(job.id), run.engineeringFor, undefined, job.engineering));
    place(run.betaBody, beta); place(run.betaGroup, [betaHeadingFor(), run.betaBody]);
    const rows = [header, run.bentoMain, run.bentoSide];
    if (globalThis.AeroVariables) rows.push(globalThis.AeroVariables.mount(job, run.getJobs(), status => run.showSignedOut(status === 403 ? 'Your identity is not approved for this dashboard.' : 'Your session has ended. Sign in to continue.')));
    rows.push(run.betaGroup);
    place(root, rows);
    if (run.slotHost && !slotsUpdated) updateSlots(job);
    for (const detail of root.querySelectorAll('details')) if (!detail.open && ownDetails(detail) && open.has(detail.dataset.key)) detail.open = true;
    if (resetScroll) root.scrollIntoView?.({block: 'start', behavior: 'instant'});
  }

  return {
    frozenCopy,
    monitorFor,
    renderDetail,
    invalidateSlots,
    renderMesh,
    ensureBento,
    place,
    betaHeadingFor,
    monitorCopies,
    slotContext,
    updateSlots
  };
};
