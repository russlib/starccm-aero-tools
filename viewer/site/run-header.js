/* Read-only dashboard: header. Initialized by app.js. */
globalThis.AeroRunHeader = run => {
  'use strict';
  // Recent solver timing only: allocation elapsed includes loading and meshing.
  // Retained in memory for this session, bounded by time, samples and jobs.
  const runProgressSamples = new Map();
  function runProgressModel(job, monitor, {now = Date.now(), connected = true} = {}) {
    const id = String(job.id);
    if (run.terminal(job)) { runProgressSamples.delete(id); return null; }
    const data = monitor?.status === 'available' && String(monitor.data?.job_id) === id ? monitor.data : null;
    if (!data) return null;
    if (data.kind === 'mesh') {
      runProgressSamples.delete(id);
      return {stage: `Mesh stage · ${String(data.mesh?.stage || 'starting').replaceAll('_', ' ')}`};
    }
    const iteration = Number.isSafeInteger(data.iteration) && data.iteration >= 0 ? data.iteration : null;
    if (iteration === null) return null;
    // The captured summary is the resolved absolute target, even for an
    // additional-iterations request. Never add the current iteration to it.
    const requested = job.run_variables?.featured?.target_iterations;
    const target = Number.isSafeInteger(requested) && requested > 0 ? requested : null;
    const percent = target === null ? null : Math.min(100, Math.max(0, Math.floor(iteration / target * 100)));
    const timing = data.solve_timing, stamp = Date.parse(data.last_solver_update_at);
    let history = runProgressSamples.get(id);
    if (!history || iteration < history.iteration || run.finite(timing?.iterations) && timing.iterations < history.timedIterations ||
        run.finite(timing?.seconds) && timing.seconds < history.timedSeconds) history = {samples: [], iteration: -1};
    if (iteration > history.iteration) {
      const delta = timing?.iterations - history.timedIterations, seconds = timing?.seconds - history.timedSeconds;
      // Use all positive timing deltas, including after a hidden tab or a long
      // poll gap. Seed from the solver average, never one slow last iteration.
      const seed = run.finite(timing?.seconds_per_iteration) && timing.seconds_per_iteration > 0
        ? timing.seconds_per_iteration : timing?.iterations > 0 ? timing.seconds / timing.iterations : null;
      const rate = delta > 0 && seconds > 0 ? seconds / delta : seed;
      if (run.finite(rate) && rate > 0 && Number.isFinite(stamp)) {
        history.samples.push({iteration, stamp, rate});
        // A newly opened viewer may first see a slow sample older than the
        // raw buffer. Preserve its measured basis before pruning that buffer.
        if (stamp <= now + 5000) history.rate = rate;
      }
      Object.assign(history, {iteration, stamp, timedIterations: timing?.iterations, timedSeconds: timing?.seconds});
    }
    history.samples = history.samples.filter(sample => now - sample.stamp <= 30 * 60000 && sample.stamp <= now + 5000).slice(-120);
    runProgressSamples.set(id, history);
    while (runProgressSamples.size > 300) runProgressSamples.delete(runProgressSamples.keys().next().value);
    const rates = history.samples.map(sample => sample.rate).sort((a, b) => a - b), middle = Math.floor(rates.length / 2);
    // Slow-iteration freshness can outlast the raw 30-minute sample buffer.
    // Retain the last rate estimate; restart resets it without renewing stamp.
    const rate = rates.length ? rates.length % 2 ? rates[middle] : rates[middle - 1] + (rates[middle] - rates[middle - 1]) / 2 : history.rate ?? null;
    history.rate = rate;
    // Slow iterations legitimately outlast the minimum sample window. A new
    // wrapper timestamp alone must still never revive an unchanged iteration.
    const freshnessMs = Math.max(90000, (rate || 0) * 3000);
    const freshSample = Number.isFinite(history.stamp) && now - history.stamp <= freshnessMs && history.stamp <= now + 5000;
    const estimating = target !== null && iteration < target && run.stateOf(job) === 'RUNNING' && data.state === 'running';
    const estimate = estimating && rate !== null && freshSample && connected ? history.stamp + (target - iteration) * rate * 1000 : null;
    const validEstimate = run.finite(estimate) && Math.abs(estimate) <= 8640000000000000;
    const finishAt = validEstimate && estimate > now ? estimate : null;
    const allocationEndAt = allocationEnd(job, data);
    return {iteration, target, percent, remainingSeconds: finishAt === null ? null : (finishAt - now) / 1000, finishAt, allocationEndAt,
      stale: estimating && !freshSample, finishing: validEstimate && estimate <= now,
      overAllocation: finishAt !== null && allocationEndAt !== null && finishAt > allocationEndAt};
  }
  function allocationEnd(job, data) {
    // The current scheduler limit outranks a held monitor from another sign-in.
    const reported = job.time_limit != null && job.time_limit !== '';
    const limit = reported ? globalThis.AeroRunChain?.elapsedSeconds(job.time_limit) : data?.wall_seconds;
    if (!run.finite(limit) || limit <= 0) return null;
    const started = Date.parse(job.allocation_started_at), sampled = Date.parse(job.scheduler_sampled_at);
    const elapsed = globalThis.AeroRunChain?.elapsedSeconds(job.elapsed);
    const end = Number.isFinite(started) ? started + limit * 1000
      : Number.isFinite(sampled) && run.finite(elapsed) ? sampled + (limit - elapsed) * 1000 : null;
    return run.finite(end) && Math.abs(end) <= 8640000000000000 ? end : null;
  }
  function progressClock(stamp, now = Date.now()) {
    const finish = new Date(stamp);
    return finish.toLocaleString(undefined, {hour: '2-digit', minute: '2-digit', hour12: false,
      ...(finish.toDateString() !== new Date(now).toDateString() ? {weekday: 'short'} : {})});
  }
  function renderRunProgress(job, monitor) {
    const root = run.node('span', 'run-progress');
    updateRunProgress(root, job, monitor);
    return root;
  }
  function updateRunProgress(root, job, monitor) {
    if (!root) return;
    const pollSeconds = run.snapshot?.poll_interval_seconds || 30, threshold = Math.max(90, pollSeconds * 3) * 1000;
    const value = runProgressModel(job, monitor, {connected: run.snapshot?.connection?.state === 'connected' && !run.old(run.snapshot.received_at, threshold) && !run.old(run.snapshot.source_updated_at, threshold)});
    root.hidden = !value;
    if (!value) { root.replaceChildren(); return; }
    // Update existing nodes so the five-second clock cannot detach a hovered
    // ETA (and its native tooltip). Optional states remove obsolete warnings.
    const child = (parent, tag, className, text) => {
      let element = parent.querySelector(`.${className.split(' ')[0]}`);
      if (!element) { element = run.node(tag, className); parent.append(element); }
      if (element.className !== className) element.className = className;
      if (text !== undefined && element.textContent !== text) element.textContent = text;
      return element;
    };
    if (value.stage) {
      for (const selector of ['.run-progress-row', '.run-progress-bar', '.run-progress-warning']) root.querySelector(selector)?.remove();
      child(root, 'span', 'run-progress-stage', value.stage); return;
    }
    root.querySelector('.run-progress-stage')?.remove();
    const format = value => value.toLocaleString(undefined, {maximumFractionDigits: 0});
    const label = `Iteration ${format(value.iteration)}${value.target === null ? '' : ` / ${format(value.target)} · ${value.percent}%`}`;
    const row = child(root, 'span', 'run-progress-row'); child(row, 'span', 'run-progress-label', label);
    if (value.finishAt !== null) {
      const clock = progressClock(value.finishAt), remaining = run.duration(Math.ceil(value.remainingSeconds / 60) * 60).replace(/^0 h /, '');
      const eta = child(row, 'span', `run-progress-eta${value.overAllocation ? ' run-progress-eta-overrun' : ''}`, `ETA ~${clock} (in ${remaining}) + saves`);
      const title = `The estimated finish is ${new Date(value.finishAt).toLocaleString()}, using the median solver rate. This excludes checkpoint saves every 100 iterations and the final result.sim save. + saves means additional saving time; its duration is unknown.`;
      if (eta.title !== title) eta.title = title;
    } else if (value.finishing || value.stale) {
      const eta = child(row, 'span', `run-progress-eta${value.stale ? ' run-progress-stale' : ''}`, value.finishing ? 'Finishing…' : 'No recent solver sample');
      if (value.finishing) eta.title = 'The estimated finish time has passed. The run has not reached its target iteration yet.';
      else eta.removeAttribute('title');
    } else row.querySelector('.run-progress-eta')?.remove();
    if (value.target !== null) {
      const bar = child(root, 'progress', 'run-progress-bar'); bar.max = value.target; bar.value = Math.min(value.iteration, value.target);
      bar.setAttribute('aria-label', `Solver progress · ${label}`);
      bar.setAttribute('aria-valuetext', label);
    } else root.querySelector('.run-progress-bar')?.remove();
    if (value.overAllocation) child(root, 'span', 'run-progress-warning', `Allocation ends ~${progressClock(value.allocationEndAt)}, before the estimated finish (~${progressClock(value.finishAt)})`);
    else root.querySelector('.run-progress-warning')?.remove();
  }
  function refreshRunProgress() {
    for (const job of run.currentJobs()) {
      const card = [...run.$('jobList').children].map(element => element.querySelector('.job-button') || element).find(element => element.dataset.jobId === String(job.id));
      updateRunProgress(card?.querySelector('.run-progress'), job, run.snapshot?.monitors?.[job.id]);
      if (String(job.id) === run.selected) {
        updateRunProgress(run.$('runDetail').querySelector('.run-progress'), job, run.snapshot?.monitors?.[job.id]);
        updateRunCompute(run.$('runDetail').querySelector('.run-compute'), job, run.snapshot?.monitors?.[job.id]);
        if (run.$('runDetail').dataset.jobId === String(job.id)) updateDetailMeta(run.$('runDetail'), job);
      }
    }
  }
  const computeNumber = value => value.toLocaleString(undefined, {minimumFractionDigits: value < 10 ? 1 : 0, maximumFractionDigits: value < 10 ? 1 : 0});
  function computeModel(job, {now = Date.now(), connected = false, remainingSeconds = null, allocationEndAt = allocationEnd(job), overAllocation = false} = {}) {
    const accounting = globalThis.AeroUsage;
    if (!accounting || job.ownership_unverified || ['PENDING', 'CONFIGURING', 'UNKNOWN'].includes(run.stateOf(job))) return null;
    const equivalents = accounting.coreEquivalents(job.cores, job.allocated_memory_gib);
    if (equivalents === null) return null;
    let elapsed = globalThis.AeroRunChain?.elapsedSeconds(job.elapsed) ?? null;
    const sampled = Date.parse(job.scheduler_sampled_at);
    const threshold = Math.max(90, (run.snapshot?.poll_interval_seconds || 30) * 3) * 1000;
    const validSample = Number.isFinite(sampled) && sampled <= now + 5000;
    const schedulerCurrent = validSample && now - sampled <= threshold;
    if (run.stateOf(job) === 'RUNNING' && validSample) {
      // Freeze at the freshness boundary, rather than resetting to the raw
      // scheduler sample when the connection/freshness indicator changes.
      const until = Math.min(now, sampled + threshold, run.finite(allocationEndAt) ? allocationEndAt : Infinity);
      const started = Date.parse(job.allocation_started_at);
      if (elapsed !== null) elapsed += Math.max(0, (until - sampled) / 1000);
      else if (Number.isFinite(started) && started <= until) elapsed = (until - started) / 1000;
    }
    const used = accounting.coreHours(equivalents, elapsed);
    if (used === null) return null;
    const limited = overAllocation && run.finite(allocationEndAt);
    const remaining = limited ? Math.min(remainingSeconds, Math.max(0, (allocationEndAt - now) / 1000)) : remainingSeconds;
    const total = schedulerCurrent && connected && !run.terminal(job) && run.finite(remainingSeconds) && remainingSeconds > 0 ? accounting.coreHours(equivalents, elapsed + remaining) : null;
    return {equivalents, elapsed, used, total, limited, coresOnly: !run.finite(job.allocated_memory_gib) || job.allocated_memory_gib <= 0,
      lastReported: !run.terminal(job) && (run.stateOf(job) !== 'RUNNING' || !connected || !schedulerCurrent)};
  }
  function renderRunCompute(job, monitor) {
    const root = run.node('div', 'run-compute');
    root.append(run.node('div', 'compute-used'), run.node('div', 'compute-total'), run.node('span', 'visually-hidden', globalThis.AeroUsage?.formula || ''));
    for (const group of root.children) if (group.className !== 'visually-hidden') group.append(run.node('span', 'compute-label'), run.node('span', 'compute-value'), run.node('small', 'compute-note'));
    const help = run.node('details', 'compute-help'), summary = run.node('summary', '', '?');
    help.dataset.key = `compute-help-${job.id}`;
    summary.setAttribute('aria-label', 'How Fir compute is billed');
    help.append(summary, run.node('p', '', 'Fir bills the larger of cores or RAM ÷ 4 GiB, per hour.'));
    root.append(help);
    root.title = globalThis.AeroUsage?.formula || '';
    updateRunCompute(root, job, monitor);
    return root;
  }
  function updateRunCompute(root, job, monitor) {
    if (!root) return;
    const threshold = Math.max(90, (run.snapshot?.poll_interval_seconds || 30) * 3) * 1000;
    const connected = run.snapshot?.connection?.state === 'connected' && !run.old(run.snapshot.received_at, threshold) && !run.old(run.snapshot.source_updated_at, threshold);
    const progress = runProgressModel(job, monitor, {connected});
    const value = computeModel(job, {connected, remainingSeconds: progress?.remainingSeconds, allocationEndAt: progress?.allocationEndAt, overAllocation: progress?.overAllocation});
    root.hidden = !value;
    if (!value) return;
    const write = (group, label, amount, note) => {
      for (const [selector, text] of [['.compute-label', label], ['.compute-value', amount], ['.compute-note', note]]) {
        const element = group.querySelector(selector);
        if (element.textContent !== text) element.textContent = text;
      }
    };
    write(root.querySelector('.compute-used'), 'Compute used', `${computeNumber(value.used)} core-hours`,
      `${computeNumber(value.equivalents)} ${value.equivalents > Number(job.cores) ? 'core-equivalents' : 'cores'} × ${(value.elapsed / 3600).toLocaleString(undefined, {minimumFractionDigits: 1, maximumFractionDigits: 1})} h${value.coresOnly ? ' · cores only; RAM n/a' : ''}${value.lastReported ? ' · last reported' : ''}`);
    const total = root.querySelector('.compute-total');
    // Reserve this column while running so ETA freshness does not move content.
    total.className = `compute-total${value.total === null ? ' compute-no-estimate' : ''}`;
    total.setAttribute('aria-hidden', value.total === null ? 'true' : 'false');
    total.hidden = run.terminal(job);
    if (value.total !== null) write(total, 'Estimated total', `≈ ${computeNumber(value.total)} core-hours`, value.limited ? 'at time limit · stops before target' : 'at completion · excludes saves');
  }
  function clockTick() {
    if (!run.session || document.hidden) return;
    run.renderFeed();
    refreshRunProgress();
    if (run.$('autoRefresh').checked && Date.now() - run.lastRequest >= 30000) run.refresh();
  }
  function requestedMemory(job) {
    // Slurm ReqMem can include a per-node (n) or per-CPU (c) suffix.
    const match = String(job.memory || '').trim().match(/^(\d+(?:\.\d+)?)\s*([KMGT])(?:i?B)?([nc])?$/i);
    if (!match) return null;
    const multiplier = match[3]?.toLowerCase() === 'c' ? Number(job.cores) : 1;
    const bytes = Number(match[1]) * 1024 ** ('KMGT'.indexOf(match[2].toUpperCase()) + 1) * multiplier;
    return Number.isFinite(bytes) && bytes > 0 ? bytes : null;
  }
  // A multi-node launcher job's memory sample and batch MaxRSS cover its first node only, which the
  // feed marks with resources.first_node_only. Without that flag memory is the whole job, as before.
  // The feed carries no node count. The launcher submits 1 or 2 nodes (ieee-desktop run-policy.mjs),
  // and only a multi-node job sets the flag, so a flagged job is 2 nodes.
  function memoryScope(job, data) {
    if (data?.resources?.first_node_only !== true) return {firstNode: false, nodes: 1};
    const requested = requestedMemory(job), perCpu = /c$/i.test(String(job.memory || '').trim());
    const allocated = run.finite(job.allocated_memory_gib) && job.allocated_memory_gib > 0 ? job.allocated_memory_gib * 1024 ** 3 : null;
    const nodes = 2;
    const perNodeBytes = allocated !== null ? allocated / nodes : requested === null ? null : perCpu ? requested / nodes : requested;
    return {firstNode: true, nodes, perNodeBytes, allocated: allocated !== null};
  }
  const shortDateFormatter = new Intl.DateTimeFormat(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
  const shortDate = value => {
    const stamp = typeof value === 'number' ? value : Date.parse(value);
    return value != null && Number.isFinite(stamp) ? shortDateFormatter.format(new Date(stamp)) : 'Not reported';
  };
  function ago(value, now = Date.now()) {
    const seconds = Math.max(0, (now - Date.parse(value)) / 1000);
    if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s ago`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
    if (seconds < 48 * 3600) return `${Math.floor(seconds / 3600)} h ago`;
    return `on ${shortDate(value)}`;
  }
  const monitorData = (job, monitor) => monitor?.status === 'available' && (monitor.data?.job_id == null || String(monitor.data.job_id) === String(job.id)) ? monitor.data : null;
  function detailChips(job, monitor) {
    const chips = globalThis.AeroVariables ? globalThis.AeroVariables.featured(job, monitor, {showCells:false}) : run.node('span', 'variable-chips');
    chips.className += ' detail-variable-chips';
    const cells = run.meshCellCount(job);
    if (cells !== null) chips.append(run.node('span', 'variable-chip mesh-cells', `${cells.toLocaleString()} cells`));
    return chips;
  }
  // One status label carries the job type. It is text, never a control.
  function jobStatus(job) {
    const state = run.stateOf(job), done = run.doneStates.has(state);
    const kind = done ? 'good' : state === 'RUNNING' ? 'live' : run.terminal(job) ? 'bad' : 'warn';
    const element = run.status(done ? run.jobType(job) : `${run.jobType(job)} · ${state.replaceAll('_', ' ').toLowerCase()}`, kind);
    element.className += ' job-status';
    if (done) element.append(run.node('span', 'visually-hidden', ' · completed'));
    element.title = `Scheduler state: ${state.replaceAll('_', ' ')}`;
    return element;
  }
  function queueStatus(job) {
    const element = run.node('p', 'job-id queue-status');
    if (run.stateOf(job) !== 'PENDING') { element.hidden = true; return element; }
    const pending = job.pending || {}, reasons = {
      Priority:'Waiting for higher-priority jobs', Resources:'Waiting for available resources',
      Dependency:'Waiting for another job to finish', DependencyNeverSatisfied:'A required job did not finish successfully',
      BeginTime:'Waiting for the requested start time', JobHeldUser:'Held by the submitter', JobHeldAdmin:'Held by an administrator',
      None:'Waiting for the scheduler', AssocGrpCpuLimit:'Waiting for account core capacity',
      QOSGrpCpuLimit:'Waiting for queue core capacity', ReqNodeNotAvail:'Waiting for requested nodes',
      QOSMaxCpuPerUserLimit:'Waiting: your core limit is reached',
      AssocGrpCPURunMinutesLimit:"Waiting: your group's core time limit is reached",
      AssocMaxJobsLimit:"Waiting: your group's job limit is reached", QOSMaxJobsPerUserLimit:'Waiting: your job limit is reached'
    };
    const parts = [reasons[pending.reason] || 'Waiting for the scheduler'];
    if (pending.reason && !reasons[pending.reason]) parts.push(`Slurm reason: ${pending.reason.replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2').replace(/([a-z])([A-Z])/g, '$1 $2').replaceAll('_', ' ')}`);
    if (!['Dependency','DependencyNeverSatisfied','JobHeldUser','JobHeldAdmin'].includes(pending.reason)) {
      const qualifier = pending.ahead_lower_bound === true ? 'at least ' : '';
      if (pending.partition && Number.isSafeInteger(pending.jobs_ahead) && Number.isSafeInteger(pending.cores_ahead))
        parts.push(`${qualifier}${pending.jobs_ahead.toLocaleString()} ${pending.jobs_ahead === 1 ? 'job' : 'jobs'} ahead by priority in ${pending.partition} (${qualifier}${pending.cores_ahead.toLocaleString()} ${pending.cores_ahead === 1 ? 'core' : 'cores'} requested ahead; backfill can change the order)`);
      else parts.push(`Queue position unavailable${pending.partition ? ` in ${pending.partition}` : ''}`);
    }
    if (Number.isSafeInteger(pending.queued_seconds)) {
      const minutes = Math.floor(pending.queued_seconds / 60);
      parts.push(`Queued for ${minutes < 1 ? 'less than a minute' : minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`} at last check`);
    }
    const estimate = pending.estimated_start_at && !(Date.parse(pending.estimated_start_at) < Date.parse(pending.sampled_at));
    parts.push(estimate ? `Estimated start: ${run.date(pending.estimated_start_at)} (Slurm estimate, may change)` : 'Estimated start unavailable');
    element.textContent = parts.join('. ');
    return element;
  }
  function updateDetailMeta(root, job) {
    const meta = root?.querySelector('.detail-meta');
    if (!meta) return;
    const data = monitorData(job, run.snapshot?.monitors?.[String(job.id)]), stamp = Date.parse(data?.updated_at), originalName = job.run_name || job.name;
    const text = [`Job ${job.id}`, run.snapshot?.slurm_account || run.snapshot?.account || run.session?.account || 'Fir',
      ...(job.display_name && originalName && job.display_name !== originalName ? [`Original name: ${originalName}`] : []),
      ...(Number.isFinite(stamp) ? [`Monitor update ${ago(data.updated_at)}`] : [])].join(' · ');
    if (meta.textContent !== text) meta.textContent = text;
    meta.title = Number.isFinite(stamp) ? `Monitor update: ${run.date(data.updated_at)}` : '';
  }
  // Important parameters: solver timing, memory and checkpoint, then the allocation.
  function requestedUsed(job) {
    if (!['COMPLETED', 'FAILED', 'TIMEOUT', 'OUT_OF_MEMORY', 'CANCELLED'].includes(run.stateOf(job))) return null;
    const section = run.node('section', 'requested-used'), heading = run.node('div', 'section-heading');
    heading.append(run.node('h3', '', 'Requested vs used')); section.append(heading);
    const usage = job.resource_usage || {}, cores = Number(job.cores);
    const elapsed = globalThis.AeroRunChain?.elapsedSeconds(job.elapsed), limit = globalThis.AeroRunChain?.elapsedSeconds(job.time_limit);
    const busy = run.finite(usage.total_cpu_seconds) && cores > 0 && elapsed > 0 ? usage.total_cpu_seconds / (cores * elapsed) * 100 : null;
    const busyMeaningful = busy !== null && busy <= 105;
    const peak = run.finite(usage.batch_max_rss_gib) ? usage.batch_max_rss_gib : null;
    const allocated = run.finite(job.allocated_memory_gib) && job.allocated_memory_gib > 0 ? job.allocated_memory_gib : null;
    // Batch MaxRSS is the first node only for a multi-node job, so it compares per node.
    const scope = memoryScope(job, monitorData(job, run.snapshot?.monitors?.[String(job.id)]));
    const perNodeGib = scope.firstNode && scope.allocated ? scope.perNodeBytes / 1024 ** 3 : null;
    const memory = allocated === null ? `${run.textValue(job.memory)}${scope.firstNode && !/c$/i.test(String(job.memory || '').trim()) ? ' per node' : ''} requested`
      : perNodeGib !== null ? `${run.number(perNodeGib)} GiB per node (${scope.nodes} nodes, ${run.number(allocated)} GiB allocated)` : `${run.number(allocated)} GiB allocated`;
    const firstNodeOnly = scope.firstNode ? ', first node only' : '';
    const accounting = globalThis.AeroUsage, equivalents = accounting?.coreEquivalents(job.cores, allocated);
    const billed = accounting?.coreHours(equivalents, elapsed), list = run.node('dl', 'param-grid');
    const item = (label, value, note) => {
      const row = run.node('div'); row.append(run.node('dt', '', label), run.node('dd', '', value), run.node('small', '', note)); list.append(row);
    };
    item('CPU cores', `${run.textValue(job.cores)} allocated`, busy === null ? 'TotalCPU not recorded' : !busyMeaningful ? 'CPU busy not meaningful for a run this short' : `${run.number(busy)} % CPU busy (TotalCPU / allocated core-time)`);
    item('Peak RAM', peak === null ? 'Batch MaxRSS not recorded' : `${run.number(peak)} GiB`, `Against ${memory} · batch-step MaxRSS${firstNodeOnly}`);
    item('Elapsed / time limit', `${run.duration(elapsed)} / ${run.duration(limit)}`, run.finite(elapsed) && run.finite(limit) ? `${run.duration(Math.max(0, limit - elapsed))} unused time` : 'Unused time not recorded');
    item('Billed core-h', run.finite(billed) ? `${run.number(billed)} core-h` : 'Not recorded', allocated === null ? 'Cores only; allocated RAM not recorded' : accounting.formula);
    section.append(list);
    const facts = [];
    if (busyMeaningful) facts.push(`Used ${run.number(busy)} % of ${run.textValue(job.cores)} cores`);
    if (peak !== null) facts.push(`${facts.length ? 'and' : 'Used'} ${run.number(peak)}${allocated === null ? ' GiB peak RAM' : ` of ${run.number(perNodeGib ?? allocated)} GiB${perNodeGib !== null ? ' per node' : ''}`}${firstNodeOnly}`);
    const timing = run.finite(elapsed) && limit > 0 ? `${run.stateOf(job) === 'COMPLETED' ? 'finished' : 'ended'} in ${run.number(elapsed / limit * 100)} % of its time limit` : '';
    section.append(run.node('p', 'usage-note requested-used-summary', `${facts.join(' ')}${facts.length && timing ? '; ' : ''}${timing}${facts.length || timing ? '.' : 'Resource use not recorded.'}`));
    return section;
  }
  function paramsCard(job, monitor) {
    const section = run.node('section', 'detail-card run-params'), heading = run.node('div', 'section-heading');
    heading.append(run.node('h3', '', 'Important parameters')); section.append(heading);
    const data = monitorData(job, monitor), list = run.node('dl', 'param-grid');
    const item = (label, value, note, className = '') => {
      const row = run.node('div', className); row.append(run.node('dt', '', label), run.node('dd', '', value));
      if (note) row.append(run.node('small', '', note));
      list.append(row);
    };
    const speedKph = job.run_variables?.featured?.speed_kph;
    if (run.finite(speedKph) && speedKph > 0) item('Air speed', `${run.number(speedKph)} km/h`);
    const meshCells = run.meshCellCount(job);
    if (meshCells !== null) item('Mesh cells', meshCells.toLocaleString());
    if (typeof run.modeNames[job.settings?.mode] === 'string') item('Requested mode', run.modeNames[job.settings.mode]);
    const target = [job.run_variables?.featured?.target_iterations, job.settings?.target_iterations].find(value => Number.isSafeInteger(value) && value > 0);
    if (target && (!data || data.kind === 'mesh')) item('Iteration target', `${target.toLocaleString()} target iterations`);
    if (data && data.kind !== 'mesh') {
      const timing = data.solve_timing, resources = data.resources || {};
      const peak = run.finite(resources.kernel_peak_bytes) ? resources.kernel_peak_bytes : resources.sampled_peak_bytes;
      const checkpoint = data.checkpoint?.complete === true ? data.checkpoint : null;
      item('Iteration', Number.isSafeInteger(data.iteration) ? data.iteration.toLocaleString() : 'Unknown', target ? job.run_variables?.featured?.target_iterations === target ? `Target ${target.toLocaleString()}` : `${target.toLocaleString()} target iterations` : '');
      item('Solver time', run.finite(timing?.seconds) ? run.duration(timing.seconds) : 'Unknown', timing?.excludes_checkpoint_io ? `${run.finite(timing.iterations) ? `${timing.iterations.toLocaleString()} iterations in this job` : 'This job only'}; excludes meshing and saves` : 'Solver timing');
      item('Average iteration', run.finite(timing?.seconds_per_iteration) ? `${run.number(timing.seconds_per_iteration)} s` : 'Unknown', timing?.excludes_checkpoint_io ? 'Excludes checkpoint saving' : 'Solver timing');
      item('Last iteration', run.finite(timing?.last_iteration_seconds) ? `${run.number(timing.last_iteration_seconds)} s` : 'Unknown');
      const scope = resources.first_node_only === true ? ['First-node RAM', ' · first node of a multi-node job'] : ['Job RAM', ''];
      item(`${scope[0]} peak`, run.ram(peak), (run.finite(resources.kernel_peak_bytes) ? 'Kernel peak' : 'Sampled peak') + scope[1]);
      item(run.terminal(job) ? `Last ${scope[0][0].toLowerCase()}${scope[0].slice(1)}` : scope[0], run.ram(resources.current_bytes), `Includes file cache${scope[1]} · Memory sample: ${run.date(run.finite(resources.sampled_at_unix) ? resources.sampled_at_unix * 1000 : null)}`);
      item('Latest completed checkpoint', checkpoint ? checkpoint.name || 'Checkpoint' : 'None reported',
        checkpoint ? `${run.ram(checkpoint.size_bytes)} · ${shortDate(checkpoint.modified_at)} · stays on Fir` : 'Checkpoint files remain on Fir', 'param-wide');
    }
    const remaining = run.finite(data?.wall_seconds) && run.finite(data?.elapsed_seconds) ? Math.max(0, data.wall_seconds - data.elapsed_seconds) : null;
    const limit = run.finite(data?.wall_seconds) ? run.duration(data.wall_seconds) : run.textValue(job.time_limit);
    const elapsed = globalThis.AeroRunChain?.elapsedSeconds(job.elapsed);
    item('CPU cores', run.textValue(job.cores));
    item('Requested RAM', run.textValue(job.memory));
    item(run.terminal(job) ? 'Unused runtime' : 'Allocation remaining', remaining === null ? 'Remaining time unavailable' : run.duration(remaining), run.terminal(job) ? `Allocation released · limit ${limit}` : remaining !== null ? `At last check · limit ${limit} · not a solve ETA` : `Limit ${limit}`);
    item('Started', shortDate(job.allocation_started_at));
    item('Allocation elapsed', run.finite(elapsed) ? run.duration(elapsed) : run.textValue(job.elapsed));
    section.append(list);
    const usage = requestedUsed(job);
    if (usage) section.append(usage);
    return section;
  }

  function populateDetailHeader(job, header) {
  if (!header.querySelector('.detail-heading')) {
    const heading = run.node('div', 'detail-heading'), title = run.node('div', 'detail-title');
    title.append(run.jobStatus(job), run.node('h2', '', run.runName(job)), run.queueStatus(job), run.node('p', 'job-id detail-meta'), run.node('p', 'job-id detail-submitter', `Submitted by ${run.submitter(job)}`));
    const labelNote = run.node('p', 'label-availability chart-note'); labelNote.id = 'runLabelAvailability'; labelNote.setAttribute('role', 'status'); title.append(labelNote);
    const rename = run.node('button', '', 'Rename'); rename.type = 'button';
    rename.setAttribute('aria-describedby', labelNote.id);
    run.renameAvailability(rename, job, labelNote);
    rename.addEventListener('click', () => {
      const editJob = run.snapshot?.jobs?.find(item => String(item.id) === String(job.id)) || job;
      if (editJob.label_unavailable === true) return;
      run.renameJob = String(job.id); const sequence = ++run.renameSequence; rename.hidden = true;
      const form = run.node('form', 'run-rename'), label = run.node('label', '', 'Run name · shared with everyone');
      const input = run.node('input'); input.type = 'text'; input.maxLength = 100; input.value = run.runName(editJob); input.id = 'runName'; label.htmlFor = input.id;
      const save = run.node('button', '', 'Save name'); save.type = 'submit';
      const reset = run.node('button', '', 'Use original name'); reset.type = 'button';
      const cancel = run.node('button', '', 'Cancel'); cancel.type = 'button';
      const message = run.node('p'); message.setAttribute('role', 'status');
      const actions = run.node('div', 'run-rename-actions'); actions.append(save, reset, cancel);
      form.append(label, input, actions, message); heading.after(form); input.focus(); input.select();
      const closeRename = () => {
        form.remove(); rename.hidden = false; run.renameJob = null;
        run.render(); run.$('runDetail').querySelector('.detail-heading button')?.focus();
      };
      cancel.addEventListener('click', closeRename);
      const commit = async value => {
        save.disabled = reset.disabled = cancel.disabled = true; message.textContent = 'Saving…';
        try {
          const result = await run.request('/api/run-label', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({job: String(job.id), label: value, revision: editJob.label_revision ?? null})});
          if (!result || !run.session || run.renameSequence !== sequence) return;
          run.rememberLabel(String(job.id), result);
          run.applyJobUpdate(job.id,{display_name:result.display_name,label_revision:result.label_revision,label_unavailable:false});
          if (run.renameJob === String(job.id) && run.renameSequence === sequence) {
            closeRename();
          } else run.render();
        } catch (failure) { message.textContent = failure.message; }
        finally { save.disabled = reset.disabled = cancel.disabled = false; }
      };
      form.addEventListener('submit', event => { event.preventDefault(); commit(input.value); });
      reset.addEventListener('click', () => commit(''));
    });
    const actions = run.node('div', 'detail-actions'), copy = run.node('button', '', 'Copy link'); copy.type = 'button';
    const status = run.node('span', 'run-link-status'); status.setAttribute('aria-live', 'polite'); status.setAttribute('role', 'status');
    const fallback = run.node('input', 'run-link-input'); fallback.type = 'text'; fallback.readOnly = true; fallback.hidden = true;
    fallback.setAttribute('aria-label', 'Run link');
    let copiedTimer;
    copy.addEventListener('click', async () => {
      const url = `${location.origin}/?job=${encodeURIComponent(job.id)}`;
      clearTimeout(copiedTimer); status.textContent = ''; fallback.hidden = true;
      try {
        await navigator.clipboard.writeText(url);
        status.textContent = 'Link copied';
        copiedTimer = setTimeout(() => { status.textContent = ''; }, 3000);
      } catch (_) {
        status.textContent = 'Copy this run link'; fallback.value = url; fallback.hidden = false; fallback.focus(); fallback.select();
      }
    });
    const feedback = run.node('div', 'run-link-feedback'); feedback.append(status, fallback);
    actions.append(rename, copy);
    heading.append(title, actions); header.append(heading, feedback);
  }
  }

  return {
    populateDetailHeader,
    runProgressSamples,
    renderRunProgress,
    updateRunProgress,
    jobStatus,
    requestedMemory,
    memoryScope,
    queueStatus,
    updateDetailMeta,
    updateRunCompute,
    detailChips,
    paramsCard,
    renderRunCompute,
    clockTick,
    runProgressModel,
    allocationEnd,
    progressClock,
    refreshRunProgress,
    computeNumber,
    computeModel,
    shortDateFormatter,
    shortDate,
    ago,
    monitorData,
    requestedUsed
  };
};
