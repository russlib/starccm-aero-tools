/* Read-only dashboard: charts. Initialized by app.js. */
globalThis.AeroRunCharts = run => {
  'use strict';
  function variation(points) {
    const ys = points.slice(-20).map(point => point[1]);
    if (ys.length < 20) return 'Needs 20 samples';
    const mean = ys.reduce((sum, value) => sum + value, 0) / ys.length;
    if (Math.abs(mean) <= Math.max(1e-9, Math.max(...ys.map(Math.abs)) * 1e-6)) return 'Unknown · mean near zero';
    return `${run.number((Math.max(...ys) - Math.min(...ys)) / Math.abs(mean) * 100)}%`;
  }
  const regionPrefix = 'Aero_Region_Downforce__';
  const carBoundaries = new Set(['Bodywork', 'Chassis', 'Flow Conditioning', 'Front Tires', 'Front Wing', 'Nose Cone', 'Percy', 'Rear Tires', 'Rear Wing', 'Rear Wing Mounting', 'Undertray', 'UV22 Powertrain', 'UV26 Suspention']);
  // Derived on Fir by the launcher monitor: 2 × Cl × area for a half car, Cl × area for a full domain, and the
  // simulated domain's own Cl × area (never called whole-car) when the domain is undetermined.
  const claName = 'Whole-car ClA (2 × half-domain Cl × reference area)', claFullName = 'Whole-car ClA (full-domain Cl × reference area)',
    claDomainName = 'Simulated-domain ClA (Cl × reference area; domain undetermined)',
    // Older launchers wrote the 2 × trend for every run, full domains included. Without the run's own half-car record
    // the stored values are shown unchanged under this label instead of as whole-car ClA.
    claLegacyName = 'Legacy 2 × Cl × reference area (half car not verified for this run; not whole-car ClA)';
  const halfProven = monitor => monitor?.domain?.kind === 'half' && monitor.domain.whole_car_factor === 2;
  // Newer launchers: the saved Full Car CLA report's own value (as STAR computes it, with the reference area named in the
  // series), with no factor applied. The run's cla_report record says which value the trend is (report or fallback).
  const claReportName = /^Whole-car ClA \(Full Car CLA report, reference area [0-9][0-9.e+-]{0,24} m\^2\)$/;
  const fallbackReasons = {missing:'no Full Car CLA report in this file', ambiguous:'more than one Full Car CLA report in this file',
    'wrong-type':'the Full Car CLA report is not a force coefficient report', unreadable:'the Full Car CLA reference area could not be read',
    'wrong-direction':'the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used', 'direction-unreadable':'the Full Car CLA report was found but its direction could not be read, so it was not used',
    'unavailable-on-fir':'the Full Car CLA report could not be read on Fir', 'sample-failed':'the Full Car CLA report sample failed on Fir, so the rest of the run uses the fallback'};
  const areaText = area => String(Number(area.toPrecision(12)));
  // Notes shown with the ClA trend: which value it is, its reference area, and the warning-only geometry check. None for
  // a run without the record (older runs display as before).
  function claNotes(monitor) {
    const cla = monitor?.cla_report;
    if (cla?.source === 'fallback' && fallbackReasons[cla.reason]) return [{className:'chart-note cla-source',
      text:`Whole-car ClA fallback: ${fallbackReasons[cla.reason]}. The trend is Full_Car_Cl × reference area × domain factor.`}];
    if (cla?.source !== 'report' || typeof cla.name !== 'string' || !run.finite(cla.reference_area_m2)) return [];
    const area = areaText(cla.reference_area_m2), notes = [{className:'chart-note cla-source',
      text:`Whole-car ClA: the ${cla.name} report as STAR computes it, reference area ${area} m². No factor applied.`}];
    if (cla.check === 'mismatch') notes.push({className:'alert cla-warning', text:cla.expected_area_m2 === .5
      ? `Reference area ${area} m², but the setup has a symmetry plane on y=0 (half car: 0.5 m² expected). The value is shown as the report gives it.`
      : `Reference area ${area} m², but the setup has no symmetry plane (full domain: 1 m² expected). The value is shown as the report gives it.`});
    else if (cla.check === 'match') notes.push({className:'chart-note cla-check', text:cla.expected_area_m2 === .5
      ? 'Matches the setup: symmetry plane on y=0, half car at 0.5 m².' : 'Matches the setup: no symmetry plane, full domain at 1 m².'});
    else notes.push({className:'chart-note cla-check', text:'Half car or full domain undetermined: reference area not checked.'});
    return notes;
  }
  function regionReport(name) {
    return typeof name === 'string' && /^Aero_Region_Downforce__[A-Za-z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*$/.test(name) && carBoundaries.has(name.slice(regionPrefix.length));
  }
  function monitorGroups(series) {
    const groups = new Map();
    for (const item of series.filter(item => item.kind === 'force')) {
      const coefficient = ['1', '', 'dimensionless', 'unitless', 'none'].includes(item.unit.toLowerCase()) || (([claName, claFullName, claDomainName, claLegacyName].includes(item.name) || claReportName.test(item.name)) && item.unit === 'm^2');
      const title = coefficient ? 'Coefficients · Cl/Cd unitless, ClA m²' : item.unit === 'N' ? 'Forces · N' : `Force / coefficient monitors · ${item.unit}`;
      if (!groups.has(title)) groups.set(title, []);
      groups.get(title).push(item);
    }
    return groups;
  }
  // domainSource: the run's monitor data, whose domain record decides whether a stored 2 × trend is whole-car ClA
  // (saved histories are labelled from the same live record, so both copies merge under one name).
  function cleanSeries(data, fullHistory = false, domainSource = data) {
    const legacy = !halfProven(domainSource);
    return (Array.isArray(data.series) ? data.series : []).filter(item => item && ['residual', 'force'].includes(item.kind) && item.name !== 'Full_Car_ClA' &&
      !(typeof item.name === 'string' && item.name.startsWith(regionPrefix) && (!regionReport(item.name) || item.kind !== 'force' || item.unit !== 'N'))).slice(0, 32).map(item => {
      let previous = -1;
      const received = (Array.isArray(item.points) ? item.points : []).slice(0, 20000).filter(point => {
        if (!Array.isArray(point) || point.length !== 2 || !run.finite(point[0]) || !run.finite(point[1]) || point[0] < 0 || point[0] <= previous || (item.kind === 'residual' && point[1] <= 0)) return false;
        previous = point[0]; return true;
      });
      // Keep both history endpoints and the latest 20 contiguous samples used by
      // variation, while bounding SVG and table work for long delivered histories.
      const points = fullHistory || received.length <= 500 ? received : [
        ...Array.from({ length: 480 }, (_, i) => received[Math.round(i * (received.length - 21) / 479)]),
        ...received.slice(-20)
      ];
      const recoveredHistory = item.history?.source === 'bounded-star-log' && item.history.complete === false;
      const history = recoveredHistory ? item.history : null;
      const sampling = item.sampling?.source === 'received-monitor' && item.sampling.sampled === true &&
        Number.isSafeInteger(item.sampling.observed_points) && item.sampling.observed_points >= received.length && item.sampling.observed_points <= 20000 ? item.sampling : null;
      const observed = Number.isSafeInteger(history?.observed_points) && history.observed_points >= received.length && history.observed_points <= 20000 ? history.observed_points : null;
      const readBytes = Number.isSafeInteger(history?.bytes_examined) && history.bytes_examined > 0 && history.bytes_examined <= 2097152 ? history.bytes_examined : null;
      const fileBytes = Number.isSafeInteger(history?.file_size_bytes) && history.file_size_bytes >= readBytes && history.file_size_bytes <= 1e15 ? history.file_size_bytes : null;
      const label = regionReport(item.name) ? `${item.name.slice(regionPrefix.length)} downforce` : legacy && item.name === claName && item.unit === 'm^2' ? claLegacyName : run.textValue(item.name);
      return { region: regionReport(item.name), name: label, kind: item.kind, unit: run.textValue(item.unit), points,
        fullHistory, recoveredHistory, historyCoverage: history ? {observed, sampled:history.sampled === true,
          skipped:history.skipped_middle === true && history.read_strategy === 'head-tail',
          strategy:['full','head-tail'].includes(history.read_strategy) ? history.read_strategy : null,
          readBytes, fileBytes} : null,
        upstreamCount:sampling?.observed_points ?? null,
        receivedPoints: received,
        receivedCount: received.length, firstIteration: received[0]?.[0], lastIteration: received.at(-1)?.[0] };
    });
  }
  function projectUndertraySeries(series) {
    const report = name => series.find(item => item.kind === 'force' && item.unit === 'N' && item.name === name);
    const upper = report('Downforce_Undertray'), lower = report('Downforce_undertray');
    // Compare every delivered sample before chart decimation, or the complete
    // displayed union after saved/feed merging. Matching latest values alone
    // do not establish that these distinct STAR reports measured the same data.
    const samples = item => item.liveMerge ? item.points : item.receivedPoints;
    if (!upper || !lower) return series;
    const a = samples(upper), b = samples(lower);
    if (!a.length || a.length !== b.length || !a.every((point, index) => point[0] === b[index][0] && point[1] === b[index][1])) return series;
    // Keep the exact saved report name as the label. Differing reports retain
    // both exact names in the plot, controls, sample table and numeric readings.
    return series.filter(item => item !== lower);
  }
  function mergeCurrentSeries(saved, current, finished = false) {
    const identity = item => JSON.stringify([item.kind, item.name, item.unit]);
    const merged = new Map(saved.map(item => [identity(item), item]));
    for (const delivered of current.filter(item => item.points.length)) {
      const key = identity(delivered), previous = merged.get(key);
      const feed = delivered;
      // Each sanitized input has at most 20,000 points. Their union retains up
      // to 40,000, including inline samples omitted by saved-history sampling.
      // Saved values win at shared iterations for active and finished runs.
      const byIteration = new Map(feed.points.map(point => [point[0], point]));
      for (const point of previous?.points || []) byIteration.set(point[0], point);
      const points = [...byIteration.values()].sort((a, b) => a[0] - b[0]);
      merged.set(key, {...(previous || feed), points, fullHistory:true,
        recoveredHistory:!!previous?.recoveredHistory || feed.recoveredHistory,
        firstIteration:points[0][0], lastIteration:points.at(-1)[0],
        liveMerge:{saved:previous || null, feed, finished}});
    }
    return [...merged.values()];
  }
  function parseChartRange(draft, log) {
    const range = {};
    for (const name of ['xmin', 'xmax', 'ymin', 'ymax']) {
      const raw = String(draft[name] ?? '').trim();
      range[name] = raw === '' ? null : Number(raw);
      if (range[name] !== null && !run.finite(range[name])) throw new Error('Enter finite numbers or leave bounds blank for automatic scaling.');
    }
    if ([range.xmin, range.xmax].some(value => value !== null && (value < 0 || !Number.isInteger(value)))) throw new Error('Iteration bounds must be whole numbers of zero or greater.');
    for (const axis of ['x', 'y']) {
      const low = range[`${axis}min`], high = range[`${axis}max`];
      if (low !== null && high !== null && (low >= high || !run.finite(high - low))) throw new Error(`${axis === 'x' ? 'Iteration' : 'Y-axis'} minimum must be below its maximum within a finite range.`);
    }
    if (log && [range.ymin, range.ymax].some(value => value !== null && value <= 0)) throw new Error('Residual bounds must exceed zero for the logarithmic scale.');
    return range;
  }
  function chartDomain(points, range = {}, log = false) {
    const xmin = range.xmin ?? points.reduce((min, point) => Math.min(min, point[0]), Infinity);
    let xmax = range.xmax ?? points.reduce((max, point) => Math.max(max, point[0]), -Infinity);
    if (xmax <= xmin) {
      if (range.xmax != null) return { empty: true };
      xmax = xmin + 1;
    }
    const visible = points.filter(point => point[0] >= xmin && point[0] <= xmax);
    if (!visible.length) return { empty: true, xmin, xmax };
    const values = visible.map(point => log ? Math.log10(point[1]) : point[1]);
    let ymin = values.reduce((min, value) => Math.min(min, value), Infinity), ymax = values.reduce((max, value) => Math.max(max, value), -Infinity);
    const padding = ymin === ymax ? .5 : (ymax - ymin) * .08;
    ymin = range.ymin == null ? ymin - padding : log ? Math.log10(range.ymin) : range.ymin;
    ymax = range.ymax == null ? ymax + padding : log ? Math.log10(range.ymax) : range.ymax;
    // A single manual bound can be outside the data. Keep it and provide a valid
    // automatic opposite bound, rather than silently inverting the axis.
    if (ymin >= ymax) {
      if (range.ymax == null) ymax = ymin + Math.max(padding, Math.abs(ymin) * .08);
      else if (range.ymin == null) ymin = ymax - Math.max(padding, Math.abs(ymax) * .08);
    }
    return { xmin, xmax, ymin, ymax, empty: false };
  }
  // Round spacing (1, 2, 2.5, 5 × 10^n), independent of tick label precision.
  function linearStep(min, max, target = 5, integer = false) {
    const raw = (max - min) / target, power = 10 ** Math.floor(Math.log10(raw)), fraction = raw / power;
    if (!(raw > 0) || !run.finite(raw) || !(power > 0) || !run.finite(power)) return NaN;
    let step = (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10) * power;
    if (integer) step = Math.max(1, Math.round(step));
    return step > 0 && run.finite(step) ? step : NaN;
  }
  function linearTicks(min, max, target = 5, integer = false) {
    const step = linearStep(min, max, target, integer);
    if (!run.finite(min) || !run.finite(max) || !run.finite(step)) return [];
    const ticks = [];
    const first = Math.ceil(min / step - 1e-9);
    for (let offset = 0; offset < 50; offset++) {
      const value = (first + offset) * step;
      if (!run.finite(value) || value > max + step * 1e-9) break;
      if (value >= min - step * 1e-9 && (!ticks.length || value > ticks.at(-1))) ticks.push(value);
    }
    return ticks;
  }
  const exponent = (value, digits) => { const [mantissa, power] = value.toExponential(digits).split('e'); return `${mantissa}e${power[0]}${power.slice(1).padStart(2, '0')}`; };
  // One label format per axis: plain decimals when the longest label fits the
  // gutter, otherwise 1.5e+05-style labels with a shared mantissa precision.
  function tickLabels(values, step) {
    let decimals = 0;
    while (decimals < 10 && Math.abs(Math.round(step * 10 ** decimals) - step * 10 ** decimals) > 1e-6 * Math.abs(step) * 10 ** decimals) decimals++;
    // A few ULPs cover binary representation noise without erasing nearby ticks.
    const magnitude = Math.max(0, ...values.map(Math.abs));
    const tolerance = Math.max(Math.abs(step) * 1e-6, Number.EPSILON * magnitude * 4);
    // Bounds need their own precision too: a 0.1 span may start at 0.95.
    while (decimals < 16 && values.some(value => Math.abs(Number(value.toFixed(decimals)) - value) > tolerance)) decimals++;
    let digits = 0;
    while (digits < 16 && (values.some(value => Math.abs(Number(value.toExponential(digits)) - value) > tolerance) ||
      new Set(values.map(value => value.toExponential(digits))).size !== values.length)) digits++;
    const scientific = values.map(value => value === 0 ? '0' : exponent(value, digits));
    const plain = values.map(value => value === 0 ? '0' : value.toFixed(decimals));
    const longest = labels => Math.max(0, ...labels.map(label => label.length));
    if (new Set(plain).size === values.length && (longest(plain) <= 9 || longest(plain) <= longest(scientific)) &&
      values.every((value, index) => Math.abs(Number(plain[index]) - value) <= tolerance)) return plain;
    return scientific;
  }
  // Y-axis bounds and ticks; automatic bounds snap to round ticks (log: whole decades).
  // A user-set bound is never moved; only the automatic opposite bound adapts.
  function yScale(points, applied, domain, log) {
    const values = points.map(point => log ? Math.log10(point[1]) : point[1]);
    const userMin = applied.ymin != null, userMax = applied.ymax != null;
    let min = !userMin && values.length ? values.reduce((min, value) => Math.min(min, value), Infinity) : domain.ymin;
    let max = !userMax && values.length ? values.reduce((max, value) => Math.max(max, value), -Infinity) : domain.ymax;
    // A one-sided bound beyond the data: chartDomain already chose a valid opposite bound.
    if (userMax && !userMin && min >= max) min = domain.ymin;
    if (userMin && !userMax && max <= min) max = domain.ymax;
    if (log) {
      if (!userMin) min = Math.floor(min + 1e-9);
      if (!userMax) max = Math.ceil(max - 1e-9);
      if (max <= min) { if (!userMax) max = min + 1; else min = max - 1; }
      const decades = [], ticks = [];
      for (let power = Math.ceil(min - 1e-9); power <= max + 1e-9; power++) decades.push(power);
      const every = Math.max(1, Math.ceil(decades.length / 8));
      for (const power of decades) ticks.push({ value: power, label: power % every === 0 ? exponent(10 ** power, 0) : '' });
      if (decades.length <= 6) for (let power = Math.floor(min); power < max; power++) for (let m = 2; m <= 9; m++) {
        const value = power + Math.log10(m);
        if (value > min && value < max) ticks.push({ value, minor: true, label: decades.length < 2 && [2, 5].includes(m) ? exponent(m * 10 ** power, 0) : '' });
      }
      if (ticks.filter(tick => tick.label).length < 2) {
        // Narrow custom ranges may contain no decade or preferred 2/5 tick.
        // Label both bounds so even a range between adjacent minor ticks has a scale.
        const bounds = [min, max], raw = bounds.map(value => 10 ** value);
        for (const [index, value] of bounds.entries()) {
          const existing = ticks.find(tick => Math.abs(tick.value - value) < 1e-12);
          if (existing) existing.label = String(raw[index]);
          else ticks.push({value, label: String(raw[index])});
        }
        const labeled = ticks.filter(tick => tick.label);
        const labels = tickLabels(labeled.map(tick => 10 ** tick.value), raw[1] - raw[0]);
        labeled.forEach((tick, index) => { tick.label = labels[index]; });
      }
      return { min, max, ticks };
    }
    // Degenerate or unrepresentable spacing must never reach division/snapping.
    // A finite padded domain also covers constant and subnormal histories.
    if (!(max > min) || !run.finite(max - min) || !run.finite(linearStep(min, max))) {
      const center = run.finite(min) && run.finite(max) ? min / 2 + max / 2 : run.finite(min) ? min : run.finite(max) ? max : 0;
      const pad = Math.max(Math.abs(center) * .05, .5);
      min = userMin && run.finite(min) ? min : Math.max(-Number.MAX_VALUE, center - pad);
      max = userMax && run.finite(max) ? max : Math.min(Number.MAX_VALUE, center + pad);
      if (!(max > min) || !run.finite(max - min)) {
        min = Math.max(-Number.MAX_VALUE, center - pad); max = Math.min(Number.MAX_VALUE, center + pad);
      }
    }
    const step = linearStep(min, max), unsnapped = {min, max};
    if (!userMin) min = Math.floor(min / step + 1e-9) * step;
    if (!userMax) max = Math.ceil(max / step - 1e-9) * step;
    if (max <= min) { if (!userMax) max = min + step; else min = max - step; }
    // Floating-point snapping can land just inside the data; automatic bounds must contain it.
    if (!userMin && min > unsnapped.min) min = Math.min(min - step, unsnapped.min);
    if (!userMax && max < unsnapped.max) max = Math.max(max + step, unsnapped.max);
    if (!run.finite(min) || !run.finite(max) || !(max > min) || !run.finite(max - min)) ({min, max} = unsnapped);
    const ticks = linearTicks(min, max), labels = tickLabels(ticks, linearStep(min, max));
    return { min, max, ticks: ticks.map((value, index) => ({ value, label: labels[index] })) };
  }
  // First iteration used for the default force/coefficient Y scale: skip the
  // first 5% of the plotted iterations (at least 50) on histories of 100+ iterations.
  const startupCutoff = (xmin, xmax) => xmax - xmin + 1 >= 100 ? xmin + Math.max(50, Math.ceil((xmax - xmin) * .05)) : null;
  const swatch = color => {
    const icon = run.svg('svg', { class: 'swatch', viewBox: '0 0 24 8', 'aria-hidden': 'true' });
    icon.append(run.svg('line', { x1: 0, x2: 24, y1: 4, y2: 4, stroke: color, 'stroke-width': 2.5 }));
    return icon;
  };
  // A card-width plot: title and legend above, disclosures in one row below.
  function chart(series, title, log = false, jobId = '', width = 440, notes = []) {
    const element = run.node('section', 'chart'), head = run.node('div', 'chart-head'), tools = run.node('div', 'chart-tools');
    let resizePlot = null;
    // Width changes redraw geometry only; controls keep their nodes and focus.
    element.fitWidth = value => { width = value; resizePlot?.(); };
    head.append(run.node('h4', '', title)); element.append(head);
    for (const note of notes) element.append(run.node('p', note.className, note.text));
    const add = child => element.append(child), finish = () => { element.append(tools); return element; };
    const delivered = series.filter(item => item.points.length);
    if (!delivered.length) { element.append(run.node('p', 'empty', 'No samples exported yet.')); return element; }
    const key = JSON.stringify([String(jobId), title, series[0]?.unit || '']);
    if (!run.chartRanges.has(key)) run.chartRanges.set(key, { draft: {}, applied: {}, hidden: new Set(), seen: new Set() });
    const settings = run.chartRanges.get(key), controls = run.node('details', 'chart-controls');
    const identities = new Map(), keyed = delivered.map((item, index) => {
      const identity = JSON.stringify([item.kind, item.name, item.unit]), occurrence = identities.get(identity) || 0;
      identities.set(identity, occurrence + 1);
      return { item, index, key: JSON.stringify([identity, occurrence]) };
    });
    for (const entry of keyed) {
      if (!settings.seen.has(entry.key) && entry.item.region) settings.hidden.add(entry.key);
      settings.seen.add(entry.key);
    }
    const visible = keyed.filter(entry => log || !settings.hidden.has(entry.key));
    const available = visible.map(entry => entry.item), points = available.flatMap(item => item.points);
    controls.dataset.key = `ranges-${key}`;
    controls.append(run.node('summary', '', Object.values(settings.applied).some(value => value != null) ? 'Plot range · custom' : 'Plot range · automatic'));
    const form = run.node('form'), inputs = {}, fields = run.node('div', 'chart-range-fields');
    for (const [name, label] of [['xmin', 'First iteration'], ['xmax', 'Last iteration'], ['ymin', 'Y minimum'], ['ymax', 'Y maximum']]) {
      const field = run.node('label', '', label), input = run.node('input');
      input.type = 'number'; input.step = name.startsWith('x') ? '1' : 'any';
      if (name.startsWith('x')) input.min = '0';
      input.placeholder = 'Auto'; input.value = settings.draft[name] ?? '';
      input.setAttribute('aria-label', `${title}: ${label}`);
      input.addEventListener('input', () => { settings.draft[name] = input.value; });
      inputs[name] = input; field.append(input); fields.append(field);
    }
    const message = run.node('p', 'chart-range-error'); message.setAttribute('role', 'alert');
    const actions = run.node('div', 'chart-range-actions'), apply = run.node('button', '', 'Apply'), reset = run.node('button', '', 'Reset to auto');
    apply.type = 'submit'; reset.type = 'button';
    const redraw = (seriesIndex = null, focus = null) => {
      const replacement = chart(series, title, log, jobId, width, notes);
      replacement.querySelector('.chart-controls').open = focus ? controls.open : seriesIndex === null || controls.open;
      element.replaceWith(replacement);
      ((focus && replacement.querySelector(focus)) || (seriesIndex === null ? replacement.querySelector('summary') : replacement.querySelectorAll('.chart-series-toggle')[seriesIndex])).focus({ preventScroll: true });
    };
    form.addEventListener('submit', event => {
      event.preventDefault();
      try { settings.applied = parseChartRange(Object.fromEntries(Object.entries(inputs).map(([name, input]) => [name, input.value])), log); redraw(); }
      catch (error) { message.textContent = error.message; }
    });
    reset.addEventListener('click', () => { settings.draft = {}; settings.applied = {}; redraw(); });
    actions.append(apply, reset); form.append(fields, actions, message);
    form.append(run.node('p', 'chart-note', `Blank bounds follow the data.${log ? ' Residual Y values use a logarithmic scale.' : ''}`));
    controls.append(form); tools.append(controls);
    if (!log) {
      const choices = run.node('fieldset', 'chart-series');
      choices.append(run.node('legend', 'visually-hidden', 'Visible monitors'));
      for (const entry of keyed) {
        const label = run.node('label'), input = run.node('input', 'chart-series-toggle');
        input.type = 'checkbox'; input.checked = !settings.hidden.has(entry.key);
        input.setAttribute('aria-label', `${title}: show ${entry.item.name}`);
        input.addEventListener('change', () => {
          if (input.checked) settings.hidden.delete(entry.key); else settings.hidden.add(entry.key);
          redraw(entry.index);
        });
        label.append(input, swatch(run.colors[entry.index % run.colors.length]), document.createTextNode(entry.item.name)); choices.append(label);
      }
      head.append(choices);
    }
    if (!available.length) { add(run.node('p', 'empty', 'Select a monitor to show its trace.')); return finish(); }
    const histories = available.map(item => ({ item, first: item.firstIteration ?? item.points[0][0], last: item.lastIteration ?? item.points.at(-1)[0] }));
    if (settings.applied.xmin != null) {
      const earliest = Math.min(...histories.map(history => history.first));
      if (settings.applied.xmin < earliest) add(run.node('p', 'chart-note chart-range-history', `No data before iteration ${earliest} for this run.`));
      else for (const {item, first} of histories.filter(history => settings.applied.xmin < history.first)) {
        add(run.node('p', 'chart-note chart-range-history', `${item.name}: no data before iteration ${first} for this run.`));
      }
    }
    if (histories.some(history => history.first > 1)) add(run.node('p', 'chart-note chart-history-warning', 'Some selected monitors start after iteration 1. Earlier samples are unavailable in this snapshot.'));
    const coverage = run.node('details', 'chart-coverage'); coverage.dataset.key = `coverage-${key}`;
    coverage.append(run.node('summary', '', `History coverage · iterations ${Math.min(...histories.map(history => history.first))}–${Math.max(...histories.map(history => history.last))}`));
    const appendLogRead = (source, label = 'Log read') => {
      const history = source.historyCoverage;
      if (history?.readBytes != null && history.fileBytes != null && history.strategy) coverage.append(run.node('p', 'chart-note',
        `${label}: ${run.number(history.readBytes / 1024 ** 2)} of ${run.number(history.fileBytes / 1024 ** 2)} MiB.${history.skipped ? ' The head and tail were read. History uses the recent tail only; the middle was not read.' : ' The entire current file was read. Full run coverage remains unverified.'}`));
    };
    for (const { item, first, last } of histories) {
      const history = item.historyCoverage;
      const counts = item.liveMerge ? `All ${item.points.length.toLocaleString()} distinct saved and feed samples are displayed. Saved values take precedence at shared iterations.` : history?.observed != null ? `${history.observed.toLocaleString()} observed samples; showing ${item.points.length.toLocaleString()} points${history.sampled || history.observed > item.points.length ? ' (sampled)' : ''}.` : item.upstreamCount != null ?
        `${item.upstreamCount.toLocaleString()} received monitor samples upstream; showing ${item.points.length.toLocaleString()} points (sampled).` :
        `${(item.receivedCount ?? item.points.length).toLocaleString()} received samples.${item.receivedCount > item.points.length ? ' Showing 500 sampled points, including the first and latest 20 received samples.' : history?.sampled ? ' Sampled upstream.' : ''}`;
      coverage.append(run.node('p', 'chart-note', `${item.name}: iterations ${first}–${last} · ${counts}`));
      if (item.liveMerge) {
        for (const [label, source] of [['Saved history', item.liveMerge.saved], ['Current feed', item.liveMerge.feed]]) {
          if (!source) continue;
          const observed = source.historyCoverage?.observed ?? source.upstreamCount;
          coverage.append(run.node('p', 'chart-note', `${label} portion: ${source.points.length.toLocaleString()} delivered samples, iterations ${source.firstIteration}–${source.lastIteration}.${observed != null ? ` ${observed.toLocaleString()} observed upstream${source.historyCoverage?.sampled || observed > source.points.length ? ' (sampled)' : ''}.` : ''}`));
          appendLogRead(source, `${label} log read`);
        }
      } else appendLogRead(item);
    }
    if (available.some(item => item.recoveredHistory)) coverage.append(run.node('p', 'chart-note', 'These samples include data recovered from the saved solver log. Earlier segments and unread intervals may be missing.'));
    tools.append(coverage);
    const domain = chartDomain(points, settings.applied, log);
    if (domain.empty) { add(run.node('p', 'empty', 'No exported samples in this iteration range. Adjust the bounds or reset to auto.')); return finish(); }
    const { xmin, xmax } = domain;
    // Monitor plots: by default the automatic Y scale ignores the startup
    // transient so the converging value is readable; "Full range" restores it.
    // Any user-set first iteration or Y bound turns the trim off.
    const { xmin: userXmin, ymin: userYmin, ymax: userYmax } = settings.applied;
    const cutoff = !log && userXmin == null && userYmin == null && userYmax == null ? startupCutoff(xmin, xmax) : null;
    // Sparse or differently sampled monitors must each retain a useful trace.
    const startup = cutoff != null && available.every(item => item.points.filter(point => point[0] >= cutoff && point[0] <= xmax).length >= 3) ? cutoff : null;
    const inWindow = points.filter(point => point[0] >= xmin && point[0] <= xmax);
    const fullScale = yScale(inWindow, settings.applied, domain, log);
    const settledScale = startup ? yScale(inWindow.filter(point => point[0] >= startup), settings.applied, domain, log) : null;
    const transient = !!settledScale && inWindow.some(point => point[0] < startup && (point[1] < settledScale.min || point[1] > settledScale.max));
    const { min: ymin, max: ymax, ticks: yTicks } = transient && settings.view !== 'full' ? settledScale : fullScale;
    if (transient) {
      const full = settings.view === 'full', view = run.node('p', 'chart-note chart-view');
      const skipped = new Set(inWindow.filter(point => point[0] < startup).map(point => point[0])).size;
      const note = run.node('span', '', full ? 'Full range shown, including the startup transient.' : `Y axis scaled from iteration ${startup} (skipping ${skipped} iteration${skipped === 1 ? '' : 's'}); the startup transient runs off-scale.`);
      note.id = `chart-view-note-${++run.chartSequence}`; view.append(note);
      // Fixed visible label; aria-pressed carries the on/off state.
      const button = run.node('button', 'chart-view-toggle', 'Full range');
      button.type = 'button'; button.setAttribute('aria-pressed', String(full));
      button.setAttribute('aria-label', `Full range · ${title}`); button.setAttribute('aria-describedby', note.id);
      button.addEventListener('click', () => { settings.view = full ? 'settled' : 'full'; redraw(null, '.chart-view-toggle'); });
      view.append(button); add(view);
    }
    const drawPlot = () => {
      // Widen the gutter for long tick labels so they clear the rotated Y title at
      // the phone font size (12.5 user units, about 7.5 units per character).
      const longest = Math.max(0, ...yTicks.map(tick => tick.label.length));
      const height = width >= 560 ? 236 : 250, left = Math.max(56, Math.ceil(24 + 7.5 * longest)), right = width - 12, top = 12, bottom = height - 52;
      const x = value => left + (value - xmin) / (xmax - xmin) * (right - left);
      const y = value => bottom - ((log ? Math.log10(value) : value) - ymin) / (ymax - ymin) * (bottom - top);
      const unit = available[0].unit, unitless = ['1', '', 'dimensionless', 'unitless', 'none', 'unknown'].includes(unit.toLowerCase());
      const mixedUnits = new Set(available.map(item => item.unit)).size > 1;
      const yTitle = log ? 'Residual' : mixedUnits ? 'Value (units per monitor)' : available.length === 1 ? `${available[0].name}${unitless ? '' : ` (${unit})`}` : unit === 'N' ? 'Force (N)' : unitless ? 'Coefficient' : `Value (${unit})`;
      const graph = run.svg('svg', { class: 'plot', viewBox: `0 0 ${width} ${height}`, 'data-y-min': log ? 10 ** ymin : ymin, 'data-y-max': log ? 10 ** ymax : ymax, role: 'img', 'aria-label': `${title}: ${yTitle} against Iteration; ${log ? 'logarithmic' : 'linear'} vertical scale. Samples are available below.` });
      graph.append(run.svg('rect', { class: 'plot-area', x: left, y: top, width: right - left, height: bottom - top }));
      for (const tick of yTicks) {
        const py = bottom - (tick.value - ymin) / (ymax - ymin) * (bottom - top);
        graph.append(run.svg('line', { class: tick.minor ? 'grid minor' : 'grid', x1: left, x2: right, y1: py, y2: py }));
        if (tick.label) graph.append(run.svg('line', { class: 'tick', x1: left - 4, x2: left, y1: py, y2: py }), run.svg('text', { x: left - 6, y: py + 3.5, 'text-anchor': 'end' }, tick.label));
      }
      for (const value of linearTicks(xmin, xmax, Math.max(7, Math.round(width / 85)), true)) {
        const px = x(value);
        graph.append(run.svg('line', { class: 'grid', x1: px, x2: px, y1: top, y2: bottom }), run.svg('line', { class: 'tick', x1: px, x2: px, y1: bottom, y2: bottom + 4 }),
          run.svg('text', { x: px, y: bottom + 15, 'text-anchor': 'middle' }, String(value)));
      }
      const clipId = `plot-clip-${++run.chartSequence}`, defs = run.svg('defs'), clip = run.svg('clipPath', { id: clipId });
      clip.append(run.svg('rect', { x: left, y: top, width: right - left, height: bottom - top })); defs.append(clip); graph.append(defs);
      for (const { item, index: i } of visible) {
        const color = run.colors[i % run.colors.length];
        graph.append(run.svg('polyline', { fill: 'none', stroke: color, 'stroke-width': 1.5, 'stroke-linejoin': 'round', 'clip-path': `url(#${clipId})`, points: item.points.map(point => `${x(point[0]).toFixed(2)},${y(point[1]).toFixed(2)}`).join(' ') }));
        const inView = item.points.filter(point => point[0] >= xmin && point[0] <= xmax && y(point[1]) >= top && y(point[1]) <= bottom);
        const xs = inView.map(point => x(point[0])), ys = inView.map(point => y(point[1]));
        // Eight viewBox units are about eight CSS px at fitted card widths;
        // phone plots scale down from the 440-unit minimum. Recheck on each fit.
        const tiny = Math.max(...xs) - Math.min(...xs) < 8 && Math.max(...ys) - Math.min(...ys) < 8;
        // Only in-range centers qualify; leave their radius visible at the frame.
        if (inView.length <= 2 || tiny) for (const point of inView) graph.append(run.svg('circle', { class: 'plot-point', cx: x(point[0]), cy: y(point[1]), r: 3, fill: color }));
      }
      graph.append(run.svg('rect', { class: 'plot-frame', x: left, y: top, width: right - left, height: bottom - top }));
      graph.append(run.svg('text', { class: 'axis-title', x: (left + right) / 2, y: bottom + 36, 'text-anchor': 'middle' }, 'Iteration'));
      const yLabel = run.svg('text', { class: 'axis-title', x: -(top + bottom) / 2, y: 11, transform: 'rotate(-90)', 'text-anchor': 'middle' }, yTitle.length > 38 ? `${yTitle.slice(0, 37)}…` : yTitle);
      if (yTitle.length > 38) yLabel.append(run.svg('title', {}, yTitle));
      graph.append(yLabel);
      return graph;
    };
    let graph = drawPlot();
    resizePlot = () => { const replacement = drawPlot(); graph.replaceWith(replacement); graph = replacement; };
    const figure = run.node('div', 'chart-figure');
    figure.append(graph); add(figure);
    // Monitor toggles double as the legend; residuals get a plain legend.
    if (log) {
      const legend = run.node('div', 'legend'); legend.setAttribute('role', 'list'); legend.setAttribute('aria-label', `${title} legend`);
      for (const { item, index: i } of visible) {
        const label = run.node('span'); label.setAttribute('role', 'listitem');
        label.append(swatch(run.colors[i % run.colors.length]), document.createTextNode(item.name)); legend.append(label);
      }
      head.append(legend);
    } else {
      const latest = run.node('p', 'chart-note chart-latest');
      for (const item of available) {
        const unitless = ['1', '', 'dimensionless', 'unitless', 'none'].includes(item.unit.toLowerCase());
        const value = run.node('span'); value.append(run.node('strong', '', item.name), document.createTextNode(` ${run.number(item.points.at(-1)[1])}${unitless ? '' : ` ${item.unit}`} · variation ${variation(item.points)}`));
        latest.append(value);
      }
      add(latest);
    }
    const details = run.node('details', 'chart-samples'); details.dataset.key = `samples-${title}`;
    details.append(run.node('summary', '', `View samples (${points.length})`));
    const scroll = run.node('div', 'table-scroll'); scroll.tabIndex = 0; scroll.setAttribute('aria-label', `${title} sample table`);
    const table = run.node('table'), thead = run.node('thead'), header = run.node('tr'), body = run.node('tbody');
    table.append(run.node('caption', '', `${title} · ${available.some(item => item.liveMerge) ? 'saved and feed samples (up to 40,000 per selected monitor)' : `displayed samples (up to ${available.some(item => item.fullHistory) ? '20,000' : '500'} per selected monitor)`}`));
    for (const heading of ['Monitor', 'Iteration', 'Value', 'Unit']) { const th = run.node('th', '', heading); th.scope = 'col'; header.append(th); }
    thead.append(header);
    let populated = false;
    const populate = () => {
      if (populated) return;
      populated = true;
      for (const item of available) for (const point of item.points) {
        const row = run.node('tr');
        for (const value of [item.name, run.number(point[0]), run.number(point[1]), item.unit]) row.append(run.node('td', '', value));
        body.append(row);
      }
    };
    // Long histories remain in the SVG and backing series; defer their hidden
    // table DOM until it is requested, including restored open sample tables.
    if (available.some(item => item.fullHistory)) details.addEventListener('toggle', () => { if (details.open) populate(); });
    else populate();
    table.append(thead, body); scroll.append(table); details.append(scroll); tools.append(details);
    return finish();
  }
  function cancelChartFit() {
    if (run.chartFitTimer !== null) clearTimeout(run.chartFitTimer);
    run.chartFitTimer = null;
  }
  // Large steps and height-breakpoint crossings fit before paint. Small changes
  // wait until resizing settles: rebuilding traces costs work per saved point.
  function fitCharts(job, measuredWidth, charts = run.observedCharts, exact = false) {
    const root = run.$('runDetail');
    if (!run.session || !job || run.selected !== String(job.id) || root.dataset.jobId !== String(job.id) || run.contentWithheld(job) || !charts?.isConnected || charts !== run.observedCharts || charts !== root.querySelector('.charts')) return;
    cancelChartFit();
    if (!measuredWidth) return;
    const width = Math.max(440, measuredWidth);
    if (width === run.chartWidth) return;
    if (!exact && (width >= 560) === (run.chartWidth >= 560) && Math.abs(width - run.chartWidth) <= run.chartWidth * .06) {
      const owner = run.session, jobId = String(job.id);
      run.chartFitTimer = setTimeout(() => {
        run.chartFitTimer = null;
        if (run.session === owner) fitCharts(run.getJobs().find(row => String(row.id) === jobId), width, charts, true);
      }, 100);
      return;
    }
    run.chartWidth = width;
    for (const chart of charts.querySelectorAll('.chart')) chart.fitWidth?.(width);
  }
  function replaceMonitoring(existing, replacement) {
    if (existing !== replacement) existing.replaceWith(replacement);
    observeCharts();
  }
  // Use the browser's completed layout instead of forcing layout immediately
  // after mounting the detail cards. CSS reserves plot height, so both immediate
  // SVG fits and trailing exact fits keep controls mounted without resizing the
  // observed container. Reconcile observation only when its node changes.
  function observeCharts() {
    if (!globalThis.ResizeObserver) return;
    const charts = run.$('runDetail').querySelector('.charts');
    if (charts === run.observedCharts) return;
    cancelChartFit();
    run.chartObserver?.disconnect();
    run.observedCharts = charts;
    if (!charts) return;
    if (!run.chartObserver) run.chartObserver = new ResizeObserver(entries => {
      const entry = entries.find(entry => entry.target === run.observedCharts);
      if (!entry) return;
      if (!entry.contentRect.width) { cancelChartFit(); return; }
      const root = run.$('runDetail'), job = run.getJobs().find(row => String(row.id) === run.selected);
      if (root.contains(entry.target) && run.session && job && root.dataset.jobId === String(job.id) && !run.contentWithheld(job)) fitCharts(job, entry.contentRect.width);
    });
    run.chartObserver.observe(charts);
  }
  function monitoringRevision(job, monitor) {
    const id = String(job.id);
    const {series, ...metadata} = monitor?.data || {};
    // Metadata may refresh in place while a settings control keeps focus.
    // Point arrays are replaced on feed receipt and stay off this cheap path.
    const metadataSignature = JSON.stringify([monitor?.status, monitor?.message, metadata]);
    let feed = run.monitoringFeeds.get(id);
    if (!feed || feed.source !== monitor || feed.metadataSignature !== metadataSignature || feed.series !== series) {
      // Compare each newly received monitor once. Clock ticks and other renders
      // reuse its revision without walking point arrays or saved history bytes.
      // Delivery/check timestamps do not change the plotted solver samples.
      const signature = JSON.stringify([monitor?.status, monitor?.message, monitor?.data]);
      feed = {source:monitor, series, metadataSignature, signature,
        revision:feed?.signature === signature ? feed.revision : ++run.monitoringFeedSequence};
      run.monitoringFeeds.set(id, feed);
    }
    return JSON.stringify([String(job.id), run.stateOf(job), job.history || null, !!job.history_error,
      run.historyRequests.get(run.historyKey(job))?.state || null, feed.revision]);
  }
  function renderMonitoring(job, monitor, open = new Set()) {
    const key = monitoringRevision(job, monitor);
    if (run.monitoringView?.key === key) {
      const root = run.monitoringView.node, warning = root.querySelector('.monitor-stale-warning');
      const stale = monitor?.status === 'available' && monitor.data?.kind !== 'mesh' && run.old(monitor.data?.updated_at) && !run.terminal(job);
      if (stale && !warning) root.querySelector('.section-heading').after(staleMonitorWarning());
      else if (!stale && warning) warning.remove();
      const checked = root.querySelector('.monitor-checked');
      if (checked) checked.textContent = `Monitoring checked: ${run.date(monitor?.checked_at)}`;
      return root;
    }
    const root = buildMonitoring(job, monitor, open);
    run.monitoringView = {key:monitoringRevision(job, monitor), node:root};
    return root;
  }
  const staleMonitorWarning = () => run.node('p', 'alert monitor-stale-warning', 'Solver monitoring is outdated. Loading or saving can delay samples. Missing updates do not prove the job stopped or failed.');
  function buildMonitoring(job, monitor, open = new Set()) {
    const root = run.node('section', 'detail-card run-monitor');
    let data = monitor?.data;
    const unavailable = monitor?.status !== 'available' || !data || (data.job_id != null && String(data.job_id) !== String(job.id));
    const meshOnly = !unavailable && data.kind === 'mesh', history = meshOnly ? null : run.historyFor(job), fullHistory = history?.state === 'ready';
    root.dataset.historyState = history?.state || 'none';
    const sectionHeading = run.node('div', 'section-heading');
    sectionHeading.append(run.node('h3', '', meshOnly ? 'Mesh-only monitoring' : 'Solver monitoring')); root.append(sectionHeading);
    if (!unavailable && monitor.message === 'Monitoring unavailable via current sign-in')
      root.append(run.node('p', 'alert monitor-source-unavailable', monitor.message));
    if (job.history_error) root.append(run.node('p', 'chart-note chart-history-final-warning', run.terminal(job) ?
      'Final saved history is pending or unavailable. The feed samples are shown below.' :
      'The saved history update is unavailable. The feed samples are shown below.'));
    if (unavailable) {
      root.append(run.node('p', 'alert', monitor?.message || 'No solver monitoring has been received for this run. Queue state is reported separately.'));
      root.append(run.node('p', 'update monitor-checked', `Monitoring checked: ${run.date(monitor?.checked_at)}`));
      if (!history) return root;
      data = {updated_at:fullHistory ? history.snapshot.updated_at : job.history.updated_at, series:[]};
    }
    // The cell count appears once, as a header chip.
    if (meshOnly) {
      run.renderMesh(root, job, data);
      for (const detail of root.querySelectorAll('details')) if (detail.dataset.key === `mesh-job-details-${job.id}` && open.has(detail.dataset.key)) detail.open = true;
      return root;
    }
    if (run.old(data.updated_at) && !run.terminal(job)) root.append(staleMonitorWarning());
    sectionHeading.append(run.node('p', 'update monitor-update', `Last solver sample ${run.date(data.last_solver_update_at)} · solver state: ${run.textValue(data.state)}`));
    // Solver errors stay above the charts; collector warnings remain available
    // as plain text in the technical disclosure below them.
    const errors = Array.isArray(data.errors) ? data.errors : [];
    const messages = [...new Set([...errors, ...(Array.isArray(data.warnings) ? data.warnings : [])])].slice(0, 20);
    if (errors.length) {
      const box = run.node('div', 'alert error'), list = run.node('ul');
      box.append(run.node('strong', '', 'Solver messages'));
      for (const message of messages) list.append(run.node('li', '', message)); box.append(list); root.append(box);
    }
    const saved = fullHistory ? cleanSeries(history.snapshot, true, data) : null;
    const all = projectUndertraySeries(saved ? mergeCurrentSeries(saved, cleanSeries(data, true), run.terminal(job)) : cleanSeries(data));
    if (history?.state === 'error') {
      const note = run.node('p', 'chart-note chart-history-status', `Saved history unavailable; ${unavailable ? 'feed samples are unavailable' : 'showing feed samples'}. Refresh to retry.`);
      note.setAttribute('role', 'status'); root.append(note);
    }
    // Residuals over coefficients, each the full width of the card.
    const charts = run.node('div', 'charts'), groups = monitorGroups(all); root.append(charts);
    charts.append(chart(all.filter(item => item.kind === 'residual'), 'Residuals', true, job.id, run.chartWidth));
    const coefficientTitle = 'Coefficients · Cl/Cd unitless, ClA m²', cla = claNotes(data);
    for (const [title, items] of groups) charts.append(chart(items, title, false, job.id, run.chartWidth, title === coefficientTitle ? cla : []));
    if (!groups.size) charts.append(chart([], 'Forces & coefficients', false, '', 440, cla));
    else if (cla.length && !groups.has(coefficientTitle)) charts.append(chart([], coefficientTitle, false, job.id, run.chartWidth, cla));
    const guide = run.node('details', 'technical'); guide.dataset.key = 'trends';
    guide.append(run.node('summary', '', 'Trend definitions'), run.node('p', '', 'Force variation = (maximum − minimum) / |mean| × 100%, using the latest 20 samples. Variation is reported as unknown when the mean is near zero. Residuals use a logarithmic scale; non-positive samples are omitted. Plots do not certify convergence. Check force stability against the case’s acceptance criteria.'));
    if (!errors.length) for (const message of messages) guide.append(run.node('p', 'chart-note', message));
    root.append(guide);
    for (const detail of root.querySelectorAll('details')) if (detail.dataset.key && open.has(detail.dataset.key)) detail.open = true;
    return root;
  }

  return {
    cancelChartFit,
    observeCharts,
    renderMonitoring,
    replaceMonitoring,
    variation,
    regionPrefix,
    carBoundaries,
    claName,
    claFullName,
    claDomainName,
    claLegacyName,
    claReportName,
    claNotes,
    regionReport,
    monitorGroups,
    cleanSeries,
    projectUndertraySeries,
    mergeCurrentSeries,
    parseChartRange,
    chartDomain,
    linearStep,
    linearTicks,
    exponent,
    tickLabels,
    yScale,
    startupCutoff,
    swatch,
    chart,
    fitCharts,
    monitoringRevision,
    staleMonitorWarning,
    buildMonitoring
  };
};
