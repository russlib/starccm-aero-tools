/* Read-only whole-car comparison; monitor means are weighted by iteration. */
(() => {
  'use strict';
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const missing = reason => ({value: null, reason});
  const BACKOFF = 30000;
  const terminal = new Set(['COMPLETED', 'COMPLETE', 'FINISHED', 'FAILED', 'CANCELLED', 'CANCELED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'PREEMPTED', 'BOOT_FAIL', 'DEADLINE', 'REVOKED', 'STOPPED']);
  const {finalValue, liftDrag, deltas, tolerances} = globalThis.AeroCompareStatistics;
  function monitorData(job, monitor) {
    return monitor?.status === 'available' && String(monitor.data?.job_id) === String(job.id) ? monitor.data : null;
  }
  function metrics(job, monitor) {
    const data = monitorData(job, monitor);
    const series = name => data?.series?.find(item => item.kind === 'force' && item.name === name);
    const force = series('Full_Car_Downforce'), drag = series('Total_Car_Drag');
    const statistic = (name, unit) => {
      const item = series(name);
      if (!item) return missing(data ? `${name} was not reported.` : 'Monitor is unavailable or belongs to another run.');
      if (item.unit !== unit) return missing(`${name} has unexpected units (${item.unit || 'not reported'}).`);
      return finalValue(item.points);
    };
    const speed = job.run_variables?.featured?.speed_kph;
    return {
      speed: finite(speed) && speed >= 0 ? {value: speed} : missing('Air speed is unavailable in the captured run variables; run names are not used.'),
      downforce: statistic('Full_Car_Downforce', 'N'), drag: statistic('Total_Car_Drag', 'N'),
      cl: statistic('Full_Car_Cl', '1'), cd: statistic('Full_Car_Cd', '1'),
      ld: force?.unit === 'N' && drag?.unit === 'N' ? liftDrag(force.points, drag.points) : missing('L/D needs downforce and drag histories in N.')
    };
  }
  // Which value a saved whole-car ClA is: the Full Car CLA report as saved, or Cl × reference area (the labelled fallback,
  // or a snapshot from before the report was read), with any warning the finished results show for it.
  function claSource(vertical) {
    const report = vertical?.cla_source === 'full-car-cla-report' && typeof vertical.cla_report?.name === 'string' && finite(vertical.cla_report.reference_area_m2);
    const warnings = report ? [vertical.cla_check?.status === 'mismatch' && vertical.cla_check.warning, vertical.cla_parts_warning].filter(text => typeof text === 'string') : [];
    return {source: report ? 'report' : 'derived', text: report ? `Full Car CLA report (reference area ${String(Number(vertical.cla_report.reference_area_m2.toPrecision(12)))} m²)`
      : `Cl × reference area${vertical?.cla_source === 'fallback' && typeof vertical.cla_fallback === 'string' ? ` (fallback: ${vertical.cla_fallback})` : ''}`,
    warnings, fallback: vertical?.cla_source === 'fallback'};
  }
  function claNote(a, b) {
    if (!a || !b || (a.source === b.source && !a.warnings.length && !b.warnings.length && !a.fallback && !b.fallback)) return null;
    const side = (label, item) => `${label}: ${item.text}${item.warnings.map(text => ` ⚠ ${text}`).join('')}`;
    return `${a.source !== b.source ? 'Different ClA sources. ' : ''}${side('Run', a)}; ${side('baseline', b)}`;
  }
  function engineeringMetrics(snapshot) {
    const vertical = snapshot?.derived?.vertical, drag = snapshot?.derived?.drag, balance = snapshot?.derived?.reference_balance;
    return {
      cla: vertical?.status === 'available' && finite(vertical.whole_car_cla_m2)
        ? {value: vertical.whole_car_cla_m2, source: claSource(vertical)} : missing(vertical?.reason || 'Whole-car ClA is unavailable; domain ClA is not substituted.'),
      cda: drag?.status === 'available' && finite(drag.whole_car_cda_m2)
        ? {value: drag.whole_car_cda_m2} : missing(drag?.reason || 'Whole-car CdA is unavailable; domain CdA is not substituted.'),
      balance: snapshot?.derived?.balance?.status === 'available' && balance?.status === 'available' && finite(balance.front_percent)
        ? {value: balance.front_percent} : missing(snapshot?.derived?.balance?.reason || balance?.reason || 'Front balance is unavailable in this snapshot.')
    };
  }
  const FULL_DOMAIN_CLA = 'Whole-car ClA (full-domain Cl × reference area)', UNDETERMINED_CLA = 'Simulated-domain ClA (Cl × reference area; domain undetermined)';
  function qualifiedFullDomain(saved) {
    const g = saved?.geometry, car = g?.car_bounds_m, volume = g?.volume_bounds_m;
    const point = value => Array.isArray(value) && value.length === 3 && value.every(finite);
    if (g?.scope !== 'full-domain' || saved?.domain?.kind !== 'full' || !Array.isArray(car) || car.length !== 2 || !car.every(point) ||
        !Array.isArray(volume) || volume.length !== 6 || !volume.every(finite)) return false;
    return car[0][1] <= -.1 && car[1][1] >= .1 && volume[1] < car[0][1] - .005 && volume[4] > car[1][1] + .005;
  }
  function modelScope(job, saved, monitor) {
    const vertical = saved?.derived?.vertical;
    // Qualified saved scope outranks model flags.
    if (vertical?.status === 'available') {
      if (/unavailable|unknown/.test(vertical.scope || '')) return 'unknown';
      if (vertical.whole_car_factor === 2 || /simulated half|simulated-half/.test(vertical.scope || '')) return 'half';
      if (vertical.whole_car_factor === 1 || /full.car|whole.car/.test(vertical.scope || '')) return 'full';
    }
    if (!vertical?.scope && saved?.geometry?.scope === 'simulated-half') return 'half';
    // A full-domain snapshot whose Cl was not exported: the same test as lib/engineering-results.mjs qualification
    // (recorded full decision, car past 0.1 m each side of y=0, fluid more than 5 mm beyond the car on each side).
    if (qualifiedFullDomain(saved)) return 'full';
    // The run's own half car / full domain decision (launcher inspection, the extraction's rule) via its monitor.
    const data = monitorData(job, monitor), domain = data?.domain;
    if (domain?.kind === 'half' && domain.whole_car_factor === 2) return 'half';
    if (domain?.kind === 'full' && domain.whole_car_factor === 1) return 'full';
    if (domain?.kind === 'undetermined') return 'unknown';
    // An older collector drops the record but keeps series names: these two labels exist only when the launcher
    // decided full domain or undetermined. The half-car label is not evidence (older launchers used it for every run).
    if (!domain && Array.isArray(data?.series)) {
      const names = new Set(data.series.filter(item => item?.kind === 'force' && item.unit === 'm^2').map(item => item.name));
      if (names.has(FULL_DOMAIN_CLA)) return 'full';
      if (names.has(UNDETERMINED_CLA)) return 'unknown';
    }
    for (const scope of [job.model_scope, job.model?.scope, job.run_variables?.model_scope, job.run_variables?.featured?.model_scope]) {
      if (['simulated-half', 'half-car', 'half'].includes(scope)) return 'half';
      if (['full-car', 'whole-car', 'full'].includes(scope)) return 'full';
    }
    // No model-name convention: UV25/UV27 runs include full domains (job 6012719), so a name is not evidence.
    return 'unknown';
  }
  const basisLabel = scope => scope === 'half' ? 'half car (as simulated)' : scope === 'full' ? 'full car (as simulated)' : 'basis unknown';
  const rounded = (value, digits) => Number(value.toFixed(digits)) || 0;
  const format = (value, digits = 1) => rounded(value, digits).toLocaleString('en-CA', {minimumFractionDigits: digits, maximumFractionDigits: digits}).replace(/^-/, '−');
  const signed = (value, digits = 1) => `${rounded(value, digits) > 0 ? '+' : ''}${format(value, digits)}`;
  const speedText = value => format(value, Number.isInteger(value) ? 0 : 1);
  const differentSpeeds = (current, baseline) => finite(current.speed.value) && finite(baseline.speed.value) && Math.abs(current.speed.value - baseline.speed.value) > 1e-9 * Math.max(1, current.speed.value, baseline.speed.value);
  const speedReason = (current, baseline) => `The air speeds differ: ${speedText(current.speed.value)} vs ${speedText(baseline.speed.value)} km/h. Force % changes are hidden. Compare Cl, Cd and L/D.`;
  function forceDelta(current, baseline, key, runScope, baselineScope) {
    if (runScope === 'unknown' || baselineScope === 'unknown') return {absolute:null, percent:null, reason:'Force basis unknown; force deltas are unavailable.'};
    if (runScope !== baselineScope) return {absolute:null, percent:null, reason:'Different force scope (half vs full car); force deltas are unavailable.'};
    const delta = deltas(current[key], baseline[key]);
    return differentSpeeds(current, baseline) ? {...delta, percent:null, reason:speedReason(current, baseline)} : delta;
  }
  globalThis.AeroCompare = Object.freeze({finalValue, liftDrag, deltas, metrics, engineeringMetrics, modelScope, forceDelta, format, signed, claNote});
  if (!globalThis.AeroSlots || !globalThis.AeroBaseline || typeof document === 'undefined') return;
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  const decimals = key => ['cl', 'cd', 'ld', 'cla', 'cda'].includes(key) ? 3 : 1;
  const runLabel = job => `${job.display_name || job.name || 'Run'} · #${job.id}${finite(job.run_variables?.featured?.speed_kph) ? ` · ${speedText(job.run_variables.featured.speed_kph)} km/h` : ''}`;
  const choices = ctx => ctx.jobs.filter(other => String(other.id) !== ctx.jobId);
  function selection(ctx) {
    const id = globalThis.AeroBaseline.get(ctx.jobId);
    return choices(ctx).some(other => String(other.id) === id) ? id : '';
  }
  const state = resource => !resource ? 'idle' : ['absent', 'error'].includes(resource.state) && Date.now() - resource.at >= BACKOFF ? 'retry' : resource.state;
  function loadEngineering(ctx, job) {
    const id = String(job.id), previous = ctx.cache.get(id);
    // Ready saved results are immutable; failed/missing backoff is job-scoped.
    if (previous && !['idle', 'retry'].includes(state(previous))) return;
    const pending = {state:'loading', value:previous?.value}; ctx.cache.set(id, pending);
    const abort = () => { if (ctx.cache.get(id) === pending) previous ? ctx.cache.set(id, previous) : ctx.cache.delete(id); };
    ctx.signal.addEventListener('abort', abort, {once:true});
    ctx.engineering(id).then(value => {
      if (ctx.isCurrent() && ctx.cache.get(id) === pending) ctx.cache.set(id, {state:value ? 'ready' : 'absent', value, at:Date.now()});
    }, () => {
      if (ctx.isCurrent() && ctx.cache.get(id) === pending) ctx.cache.set(id, {state:'error', value:previous?.value, at:Date.now()});
    }).finally(() => { ctx.signal.removeEventListener('abort', abort); ctx.invalidate(); });
  }
  const snapshot = (ctx, job) => ctx.cache.get(String(job.id))?.value || null;
  const snapshotKey = (ctx, job) => snapshot(ctx, job) || state(ctx.cache.get(String(job.id)));
  function coverage(current, previous) {
    const stats = ['downforce', 'drag', 'cl', 'cd', 'ld'].flatMap(key => [current[key], previous[key]]);
    const complete = stats.every(item => finite(item.value) && finite(item.first) && finite(item.last)), first = stats[0];
    return {
      interval: complete && stats.every(item => item.first === first.first && item.last === first.last && item.count === first.count) ? first : null,
      spread: complete && stats.every(item => item.count >= 20 && finite(item.spread) && item.spread === first.spread) ? first.spread : null
    };
  }
  function valueCell(result, key, scope, shared) {
    const digits = decimals(key), cell = el('td', '', finite(result?.value) ? format(result.value, digits) : '—');
    if (!finite(result?.value)) cell.title = result?.reason || 'Not available.';
    else if (finite(result.first) && finite(result.last)) {
      if (result.count >= 20 && finite(result.spread) && (shared.spread === null || result.spread !== 0)) cell.append(el('small', '', `range ${format(result.spread, digits)}`));
      if (!shared.interval) cell.append(el('small', 'compare-window', result.count < 20 ? `n = ${result.count}` : `iterations ${format(result.first, 0)}–${format(result.last, 0)}`));
      cell.title = `Iteration-weighted mean; iterations ${format(result.first, 0)}–${format(result.last, 0)}; n = ${result.count} of ${result.total} delivered samples. ${finite(result.spread) ? `Range = ${format(result.spread, digits)} (max − min).` : result.rangeReason || 'Range unavailable.'}`;
    }
    if (scope === 'half' && ['downforce', 'drag'].includes(key) && finite(result?.value)) cell.append(el('small', '', `${format(2 * result.value)} N whole car (2 ×)`));
    return cell;
  }
  function overallAnswer(cla, cda) {
    // Use exactly the absolute precision printed in the detail and table rows.
    const downforce = Math.sign(rounded(cla, 3)), drag = Math.sign(rounded(cda, 3));
    const downText = downforce > 0 ? 'more downforce' : downforce < 0 ? 'less downforce' : 'downforce unchanged';
    const dragText = drag < 0 ? 'less drag' : drag > 0 ? 'more drag' : 'drag unchanged';
    if (!downforce && !drag) return 'Unchanged from baseline';
    if (downforce >= 0 && drag <= 0) return `Better than baseline: ${downText}, ${dragText}`;
    if (downforce <= 0 && drag >= 0) return `Worse than baseline: ${downText}, ${dragText}`;
    return `Mixed: ${downText}, but ${dragText}`;
  }
  function areaRatio(area, dragArea) {
    if (!finite(area.value) || !finite(dragArea.value) || Math.abs(dragArea.value) <= Math.max(tolerances.delta.absolute, tolerances.delta.relative * Math.abs(area.value))) return missing('Saved CdA is near zero or unavailable.');
    return {value:area.value / dragArea.value};
  }
  function headline(current, previous, savedRun, savedBaseline) {
    const title = el('p', 'compare-headline'), a = engineeringMetrics(savedRun), b = engineeringMetrics(savedBaseline);
    const saved = [a.cla, b.cla, a.cda, b.cda].every(item => finite(item.value));
    const ld = saved ? areaRatio(a.cla, a.cda) : current.ld, baseLd = saved ? areaRatio(b.cla, b.cda) : previous.ld;
    const change = deltas(ld, baseLd);
    const percent = delta => finite(delta.percent) ? `${signed(delta.percent)}%` : '—';
    if (saved) {
      const cla = deltas(a.cla, b.cla), cda = deltas(a.cda, b.cda);
      title.append(el('strong', '', overallAnswer(cla.absolute, cda.absolute)));
      title.append(el('span', 'compare-headline-detail', `Whole-car ClA ${signed(cla.absolute, 3)} m² (${percent(cla)}) · CdA ${signed(cda.absolute, 3)} m² (${percent(cda)}) · L/D ${finite(change.absolute) ? signed(change.absolute, 3) : '—'} (${percent(change)}) (saved results)`));
      const note = claNote(a.cla.source, b.cla.source);
      if (note) title.append(el('span', 'compare-headline-detail compare-cla-source', note));
    } else {
      title.append(el('strong', '', `L/D ${percent(change)} vs baseline (monitor forces)`));
      title.append(el('span', 'compare-headline-detail', 'Whole-car ClA and CdA appear when both runs have saved results.'));
    }
    if (!finite(change.percent)) title.title = change.reason || ld.reason || baseLd.reason || '';
    return title;
  }
  let invalidate = () => {};
  globalThis.AeroBaseline.subscribe(() => invalidate());
  globalThis.AeroSlots.register('compare', {
    key(job, ctx) {
      invalidate = ctx.invalidate;
      const id = selection(ctx), baseline = choices(ctx).find(other => String(other.id) === id);
      if (baseline) { loadEngineering(ctx, job); loadEngineering(ctx, baseline); }
      return JSON.stringify([ctx.jobId, id, runLabel(job), job.state, modelScope(job, snapshot(ctx, job), ctx.monitor), metrics(job, ctx.monitor), snapshotKey(ctx, job),
        baseline && [runLabel(baseline), baseline.state, modelScope(baseline, snapshot(ctx, baseline), ctx.monitorFor(id)), metrics(baseline, ctx.monitorFor(id)), snapshotKey(ctx, baseline)],
        choices(ctx).map(other => runLabel(other))]);
    },
    render(job, ctx) {
      const root = el('section', 'run-compare'), heading = el('div', 'section-heading'), title = el('h3', '', 'Baseline comparison');
      title.id = `compare-title-${ctx.jobId}`; root.setAttribute('aria-labelledby', title.id); heading.append(title); root.append(heading);
      const controls = el('div', 'variable-controls'), label = el('label', '', 'Compare against'), select = el('select');
      select.id = `compare-baseline-${ctx.jobId}`; label.htmlFor = select.id;
      const none = el('option', '', 'Choose a baseline run'); none.value = ''; select.append(none);
      for (const other of choices(ctx)) { const option = el('option', '', runLabel(other)); option.value = String(other.id); select.append(option); }
      select.value = selection(ctx); select.disabled = !choices(ctx).length; label.append(select); controls.append(label); root.append(controls);
      select.addEventListener('change', () => globalThis.AeroBaseline.set(ctx.jobId, select.value));
      const baseline = choices(ctx).find(other => String(other.id) === select.value);
      if (!baseline) { if (!choices(ctx).length) root.append(el('p', 'chart-note', 'No other run is listed for comparison.')); return root; }
      const current = metrics(job, ctx.monitor), previous = metrics(baseline, ctx.monitorFor(String(baseline.id)));
      const a = snapshot(ctx, job), b = snapshot(ctx, baseline), scope = modelScope(job, a, ctx.monitor), baseScope = modelScope(baseline, b, ctx.monitorFor(String(baseline.id)));
      root.append(headline(current, previous, a, b));
      if (differentSpeeds(current, previous)) root.append(el('p', 'chart-note compare-speed-note', speedReason(current, previous)));
      const rows = [['speed', 'Air speed · km/h'], ['downforce', 'Downforce · N'], ['drag', 'Drag · N'], ['cl', 'Cl'], ['cd', 'Cd'], ['ld', 'L/D (monitor)']];
      if (a && b) { Object.assign(current, engineeringMetrics(a)); Object.assign(previous, engineeringMetrics(b)); rows.push(['cla', 'Whole-car ClA · m² (saved)'], ['cda', 'Whole-car CdA · m² (saved)'], ['balance', 'Front aero · % (1550 mm design wheelbase)']); }
      const shared = coverage(current, previous);
      const wrap = el('div', 'variable-table-wrap'); wrap.tabIndex = 0; wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', 'Baseline comparison table');
      const table = el('table', 'variable-table'), head = el('thead'), titles = el('tr'), body = el('tbody');
      table.append(el('caption', '', 'Final monitor values and saved results'));
      for (const text of ['Quantity', runLabel(job), `Baseline: ${runLabel(baseline)}`, 'Δ absolute', 'Δ %']) { const th = el('th', '', text); th.scope = 'col'; titles.append(th); }
      head.append(titles); table.append(head, body); wrap.append(table); root.append(wrap);
      for (const [key, text] of rows) {
        const row = el('tr'); row.dataset.metric = key;
        const forceRow = ['downforce', 'drag'].includes(key), name = el('th', '', text); name.scope = 'row';
        if (forceRow) name.append(el('small', '', scope === baseScope ? basisLabel(scope) : `Run: ${basisLabel(scope)}; baseline: ${basisLabel(baseScope)}`));
        const delta = forceRow ? forceDelta(current, previous, key, scope, baseScope) : deltas(current[key], previous[key]);
        if (key === 'balance') { delta.percent = null; delta.reason = 'Front balance changes are percentage points (pp).'; }
        const absolute = el('td', '', finite(delta.absolute) ? `${signed(delta.absolute, decimals(key))}${key === 'balance' ? ' pp' : ''}` : '—');
        const percent = el('td', '', finite(delta.percent) ? `${signed(delta.percent)}%` : '—');
        if (!finite(delta.absolute)) absolute.title = delta.reason;
        if (!finite(delta.percent)) percent.title = delta.reason;
        if (forceRow && finite(delta.absolute)) absolute.append(el('small', 'compare-force-basis', scope === 'half' ? 'half car' : 'full car'));
        const claText = key === 'cla' ? claNote(current.cla?.source, previous.cla?.source) : null;
        if (claText) absolute.append(el('small', 'compare-cla-source', claText));
        absolute.dataset.label = 'Δ absolute'; percent.dataset.label = 'Δ %';
        const runCell = valueCell(current[key], key, scope, shared), baselineCell = valueCell(previous[key], key, baseScope, shared);
        runCell.dataset.label = 'This run'; baselineCell.dataset.label = 'Baseline';
        row.append(name, runCell, baselineCell, absolute, percent); body.append(row);
      }
      const active = [job, baseline].filter(other => !terminal.has(String(other.state || '').toUpperCase().split(/[ +]/)[0]));
      if (active.length) root.append(el('p', 'chart-note', `Still running: ${active.map(other => `#${other.id}`).join(', ')}.`));
      const common = [];
      if (shared.interval) common.push(shared.interval.count < 20 ? `All monitor rows: n = ${shared.interval.count}.` : `All monitor rows: iterations ${format(shared.interval.first, 0)}–${format(shared.interval.last, 0)}.`);
      if (common.length) root.append(el('p', 'chart-note compare-coverage', common.join(' ')));
      root.append(el('p', 'chart-note', 'The final value is the iteration-weighted mean over the last 10% of iterations (minimum 20 iterations). The range is max − min over that window. Cl/Cd use each run’s reference speed.'));
      if (a && b) root.append(el('p', 'chart-note', `Saved snapshots: #${job.id} iter ${format(a.source.iteration, 0)}, #${baseline.id} iter ${format(b.source.iteration, 0)}.`));
      else root.append(el('p', 'chart-note', [job, baseline].map(other => {
        const resource = ctx.cache.get(String(other.id));
        return `#${other.id}: ${resource?.state === 'ready' ? 'saved snapshot available' : resource?.state === 'error' ? 'snapshot request failed (retry after 30 s)' : resource?.state === 'absent' ? 'no saved snapshot exported' : 'checking saved snapshot'}`;
      }).join('; ') + '.'));
      return root;
    }
  });
})();
