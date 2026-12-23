/* Saved ground-plane aerodynamic axle balance; no live or half-domain inference. */
(() => {
  'use strict';
  const backoff = 30000;
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const fixed = (value, digits) => finite(value) ? (Math.abs(value) < .5 * 10 ** -digits ? 0 : value).toFixed(digits) : 'Unavailable';
  const minus = text => text.replace(/^-/, '−');
  const formatPercent = value => minus(fixed(value, 1));
  // Round the pair together so the displayed shares always total 100.0 %.
  const pairPercent = front => { const shown = Math.round(front * 10) / 10; return [formatPercent(shown), formatPercent(100 - shown)]; };
  const reasonText = reason => ({
    'saved-center-of-loads-not-exported': 'The saved center of loads was not exported.',
    'geometry-not-qualified': 'Ground and axle geometry are not qualified for this run.',
    'axle-axes-not-exported': 'The saved wheel rotation axes were not exported.',
    'vertical-force-near-zero': 'Vertical force is too close to zero to determine aero balance.',
    'result-not-finite': 'The balance calculation did not produce finite values.'
  })[reason] || 'Qualified balance evidence is missing for this run.';
  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const svg = (tag, attributes, text) => {
    const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, String(value));
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const panelObservers = new WeakMap();
  let titleSequence = 0;
  const panelTitle = section => {
    const title = node('h3', '', 'CoP / aero balance');
    title.id = `cop-balance-title-${++titleSequence}`;
    section.setAttribute('aria-labelledby', title.id);
    return title;
  };
  function panel(snapshot) {
    const section = node('section', 'cop-balance-panel');
    const title = panelTitle(section);
    const heading = node('div', 'section-heading');
    heading.append(title);
    if (globalThis.AeroCoP) heading.append(globalThis.AeroCoP.createInfo());
    section.append(heading);
    const raw = snapshot.saved_report_cop, b = snapshot.derived?.balance, g = snapshot.geometry;
    // One CoP when the saved report matches the ground-plane CoP this panel shows (cop-agreement.js); otherwise both, as before.
    const groundShown = b?.status === 'available' && [b.front_percent, b.rear_percent, b.ground_equivalent_x_m].every(finite);
    const sameCop = groundShown && globalThis.AeroCoPAgreement?.savedReportAgrees(snapshot) === true;
    if (finite(raw?.value_m) && !sameCop) section.append(node('p', 'cop-balance-position cop-raw-value', `STAR CoP report x (raw): ${minus(fixed(raw.value_m, 4))} m`));
    if (b?.status !== 'available') {
      section.append(node('p', 'cop-balance-unavailable', `The aero balance cannot be shown. ${reasonText(b?.reason)}`));
      return section;
    }
    if (![b.front_percent, b.rear_percent, b.ground_equivalent_x_m].every(finite)) {
      section.append(node('p', 'cop-balance-unavailable', `The aero balance cannot be shown. ${reasonText('result-not-finite')}`));
      return section;
    }
    const reference = snapshot.derived?.reference_balance;
    if (reference?.status === 'available' && [reference.front_percent, reference.front_axle_x_m, reference.rear_axle_x_m, reference.wheelbase_m].every(finite)) {
      const [share] = pairPercent(reference.front_percent);
      section.append(node('p', 'cop-balance-value cop-reference-value', `Front aero ${share} % (${fixed(reference.wheelbase_m * 1000, 0)} mm design wheelbase)`));
      section.append(node('p', 'cop-balance-position', `Design projection (front axle fixed): front axle x = ${minus(fixed(reference.front_axle_x_m, 3))} m; rear axle x = ${minus(fixed(reference.rear_axle_x_m, 3))} m (+x forward). Same ground-plane CoP.`));
      if (reference.outside_axle_span) section.append(node('p', 'cop-balance-warning', 'CoP is outside the design axle span; signed shares are kept without clamping.'));
    }
    section.append(node('h4', '', 'Saved geometry'));
    const [frontShare, rearShare] = pairPercent(b.front_percent);
    const lift = finite(snapshot.cop?.force_n?.[2]) && snapshot.cop.force_n[2] > 0;
    section.append(node('p', 'cop-balance-position', `Saved CAD axles ${fixed((g?.front_axle_m?.[0] - g?.rear_axle_m?.[0]) * 1000, 0)} mm apart. Aero balance: ${frontShare} % front / ${rearShare} % rear`));
    section.append(node('p', 'cop-balance-meaning', lift
      ? 'This shows each axle’s share of net aero lift. This setup produces lift. It is not weight distribution.'
      : 'This shows each axle’s share of aero downforce. It is not weight distribution.'));
    const cop = b.ground_equivalent_x_m, front = g?.front_axle_m?.[0], rear = g?.rear_axle_m?.[0];
    section.append(node('p', 'cop-balance-position', `CoP x at the ground = ${minus(fixed(cop, 3))} m (+x forward). This includes drag’s pitching moment about the ground plane. It differs from STAR’s center-of-loads report.`));
    if ([front, rear, front - rear].every(finite) && front > rear) {
      section.append(node('p', 'cop-balance-position', `Front axle x = ${minus(fixed(front, 3))} m; rear axle x = ${minus(fixed(rear, 3))} m.`));
      // Expand to include out-of-span positions, retaining the saved signed shares.
      // Normalise before subtracting so finite but extreme values cannot overflow SVG attributes.
      const scale = Math.max(1, Math.abs(cop), Math.abs(front), Math.abs(rear));
      const low = Math.min(rear, cop) / scale, high = Math.max(front, cop) / scale;
      const x = value => 40 + 320 * (value / scale - low) / (high - low);
      const rx = x(rear), fx = x(front), cx = x(cop);
      const plot = svg('svg', {class:'cop-balance-bar', viewBox:'0 0 400 96', role:'img',
        'aria-label':`Ground-plane CoP between saved axles; x increases forward. Rear ${minus(fixed(rear, 3))} m, front ${minus(fixed(front, 3))} m, CoP ${minus(fixed(cop, 3))} m.${b.outside_axle_span ? ' CoP is outside the axle span.' : ''}`});
      // Labels near either end grow inward so they stay inside the panel at any text size.
      const anchor = position => position < 110 ? 'start' : position > 290 ? 'end' : 'middle';
      plot.append(svg('line', {x1:40, x2:360, y1:47, y2:47, class:'cop-balance-guide'}));
      plot.append(svg('line', {x1:rx, x2:fx, y1:47, y2:47, class:'cop-balance-span'}));
      const axleLabels = [];
      for (const [axleX, label] of [[rx, 'Rear'], [fx, 'Front']]) {
        plot.append(svg('line', {x1:axleX, x2:axleX, y1:36, y2:58, class:'cop-balance-axle', 'data-axle':label.toLowerCase()}));
        const text = svg('text', {x:axleX, y:75, 'text-anchor':anchor(axleX)}, `${label} axle`);
        axleLabels.push(text); plot.append(text);
      }
      plot.append(svg('path', {d:`M ${cx} 37 l -6 -10 h 12 Z`, class:'cop-balance-marker', 'data-cop-x-m':cop}));
      plot.append(svg('text', {x:cx, y:18, 'text-anchor':anchor(cx)}, 'CoP'));
      section.append(plot);
      // Measure after mounting, and again on resize/font load: end anchors and
      // phone font sizes can make labels intersect even with a wide axle gap.
      const layoutLabels = () => {
        if (!plot.isConnected) return;
        const [rearLabel, frontLabel] = axleLabels;
        frontLabel.setAttribute('y', 75);
        const rearBox = rearLabel.getBBox(), frontBox = frontLabel.getBBox();
        const overlap = rearBox.x < frontBox.x + frontBox.width && frontBox.x < rearBox.x + rearBox.width;
        const offset = overlap ? Math.max(rearBox.height, frontBox.height) + 4 : 0;
        frontLabel.setAttribute('y', 75 + offset);
        plot.setAttribute('viewBox', `0 0 400 ${Math.max(96, Math.ceil(frontBox.y + frontBox.height + offset + 5))}`);
      };
      if (globalThis.ResizeObserver) {
        // layoutLabels resizes the observed plot (its viewBox height), so running it
        // inside the callback is a ResizeObserver loop. Lay out a frame later, and
        // only for a new width: the height change it causes then needs no reply.
        let frame = 0, laidOutWidth = null;
        const observer = new ResizeObserver(entries => {
          const width = entries.at(-1).contentRect.width;
          if (frame || width === laidOutWidth) return;
          frame = requestAnimationFrame(() => { frame = 0; laidOutWidth = width; layoutLabels(); });
        });
        observer.observe(plot);
        panelObservers.set(section, observer);
      }
      document.fonts?.ready.then(layoutLabels);
    } else section.append(node('p', 'cop-balance-unavailable', 'The axle diagram cannot be shown because saved axle coordinates are missing or invalid.'));
    if (b.outside_axle_span) section.append(node('p', 'cop-balance-warning', 'CoP is outside the axle span. The signed front / rear shares are kept without clamping to 0–100%.'));
    const iteration = Number.isInteger(snapshot.source?.iteration) ? `saved iteration ${snapshot.source.iteration}` : 'one saved iteration';
    const run = typeof snapshot.job_id === 'string' && snapshot.job_id ? ` of run ${snapshot.job_id}` : '';
    section.append(node('p', 'cop-balance-note', `From ${iteration}${run}: one saved result, not a live or averaged value.`));
    return section;
  }
  const revision = (job, ctx) => JSON.stringify([job.state, job.updated_at, ctx.monitor?.data?.updated_at, ctx.monitor?.data?.last_solver_update_at]);
  const expired = entry => ['error', 'missing'].includes(entry?.state) && Date.now() - entry.at >= backoff;
  function entryFor(job, ctx) {
    const entry = ctx.cache.get(ctx.jobId);
    if (entry?.state === 'ready' && entry.jobState === String(job.state)) return entry;
    // A request failure always respects backoff, even on a new monitor revision.
    return entry?.revision === revision(job, ctx) || entry?.state === 'error' && !expired(entry) ? entry : undefined;
  }
  globalThis.AeroCoPBalance = Object.freeze({formatPercent, pairPercent, reasonText});
  // One script tag integrates the slot and its CSP-compatible external stylesheet.
  const stylesheet = node('link'); stylesheet.rel = 'stylesheet'; stylesheet.href = '/cop-balance.css'; document.head.append(stylesheet);
  globalThis.AeroSlots.register('cop-balance', {
    dispose(section) { panelObservers.get(section)?.disconnect(); panelObservers.delete(section); },
    key(job, ctx) {
      const entry = entryFor(job, ctx);
      if (entry?.state === 'ready') return `${ctx.jobId}|ready|${entry.value?.source?.iteration}|${entry.jobState}|${ctx.meshOnly}`;
      return `${ctx.jobId}|${revision(job, ctx)}|${expired(entry) ? 'retry' : entry?.state || 'idle'}|${ctx.meshOnly}`;
    },
    render(job, ctx) {
      if (ctx.meshOnly) return null;
      let entry = entryFor(job, ctx);
      if (!entry || expired(entry)) {
        const cache = ctx.cache, id = ctx.jobId, pending = {state:'loading', revision:revision(job, ctx)};
        cache.set(id, pending);
        const aborted = () => { if (cache.get(id) === pending) cache.delete(id); };
        ctx.signal.addEventListener('abort', aborted, {once:true});
        ctx.engineering().then(value => {
          if (ctx.isCurrent() && cache.get(id) === pending) cache.set(id, {state:value ? 'ready' : 'missing', value, at:Date.now(), revision:pending.revision, jobState:String(job.state)});
        }, () => {
          if (ctx.isCurrent() && cache.get(id) === pending) cache.set(id, {state:'error', at:Date.now(), revision:pending.revision});
        }).finally(() => { ctx.signal.removeEventListener('abort', aborted); ctx.invalidate(); });
        entry = pending;
      }
      if (entry.state === 'ready') return panel(entry.value);
      if (entry.state === 'error') {
        const section = node('section', 'cop-balance-panel');
        section.append(panelTitle(section), node('p', 'cop-balance-unavailable', 'The saved metrics couldn\'t be loaded. The aero balance cannot be shown. Refreshing the dashboard will try again.'));
        return section;
      }
      return null;
    }
  });
})();
