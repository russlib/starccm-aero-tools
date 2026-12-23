/* Cp vs x Y-sweep data file: shared by the browser component and Node tools.
 *
 * One JSON file holds every Y station of one run's saved Cp plot. Each series at
 * each station is a base64 little-endian int16 array of interleaved (x, value)
 * pairs, quantised to `quant.x_m` and `quant.value` (0.1 mm and 0.001 Cp by
 * default, far inside the 0.02 Cp acceptance band). Points keep STAR's order:
 * they are a section of a surface, drawn as dots, never joined or resampled.
 */
export const CP_SWEEP_FORMAT = 'aero-cp-y-sweep';
export const CP_SWEEP_SCHEMA = 1;
export const DEFAULT_QUANT = Object.freeze({x_m: 1e-4, value: 1e-3});
const MAX_STATIONS = 2000, MAX_SERIES = 16, MAX_POINTS = 200000, INT16 = 32767;
const finite = value => typeof value === 'number' && Number.isFinite(value);
const text = (value, max = 300) => typeof value === 'string' && value.length > 0 && value.length <= max;

function fail(message) { throw new Error(`Invalid Cp sweep: ${message}`); }

function toBase64(bytes) {
  if (typeof Buffer === 'function') return Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength).toString('base64');
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}
function fromBase64(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9+/]*={0,2}$/.test(value) || value.length % 4) fail('series data is not base64');
  const binary = atob(value), bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

/** Quantise interleaved [x0, v0, x1, v1, ...] to base64 int16; throws if a value does not fit. */
export function packPoints(points, quant = DEFAULT_QUANT) {
  if (!Array.isArray(points) && !ArrayBuffer.isView(points) || points.length % 2) fail('points must be interleaved x, value pairs');
  const out = new Int16Array(points.length);
  for (let i = 0; i < points.length; i++) {
    const value = points[i];
    if (!finite(value)) fail(`non-finite point at ${i}`);
    const q = Math.round(value / (i % 2 ? quant.value : quant.x_m));
    if (Math.abs(q) > INT16) fail(`${i % 2 ? 'value' : 'x'} ${value} does not fit the quantisation`);
    out[i] = q;
  }
  const bytes = new Uint8Array(out.length * 2), view = new DataView(bytes.buffer);
  out.forEach((q, i) => view.setInt16(i * 2, q, true));
  return toBase64(bytes);
}

/** Decode one packed series into a Float64Array of interleaved x [m], value pairs. */
export function unpackPoints(data, quant = DEFAULT_QUANT) {
  const bytes = fromBase64(data);
  if (bytes.length % 4) fail('series data is not whole (x, value) int16 pairs');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), out = new Float64Array(bytes.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = view.getInt16(i * 2, true) * (i % 2 ? quant.value : quant.x_m);
  return out;
}

/**
 * The Cp axis every viewer starts with, fixed over the whole sweep (the team, 2026-11-27: "should include whatever the
 * largest non-outlier value is"). Over every station's Cp series pooled, a value is an outlier beyond Tukey's
 * far-out fences, Q1 - 3 IQR and Q3 + 3 IQR (quartiles by linear interpolation). The default range spans the
 * smallest and largest values inside the fences, widened to hold every part-outline value, padded by 7 % of
 * that span on each side and rounded outward to a multiple of 0.5 Cp. The outliers are
 * typically single points at sharp trailing edges; the fences keep the real suction peaks.
 */
export const CP_AXIS_RULE = Object.freeze({fence_iqr: 3, pad_fraction: 0.07, round_to: 0.5,
  text: "Cp axis: the smallest and largest Cp inside Tukey's far-out fences (Q1 - 3 IQR, Q3 + 3 IQR) over every station, widened to the part outline, padded 7 % and rounded outward to 0.5"});

function quantile(sorted, p) {
  const at = (sorted.length - 1) * p, low = Math.floor(at), high = Math.ceil(at);
  return sorted[low] + (sorted[high] - sorted[low]) * (at - low);
}

/** Axis ranges over every station of a file's decoded data: x, full Cp and the robust default Cp range. */
export function sweepAxes(file, rule = CP_AXIS_RULE) {
  const cp = [], outline = [], x = [Infinity, -Infinity];
  for (let s = 0; s < file.stations.length; s++) for (const {series, points} of stationSeries(file, s)) {
    for (let i = 0; i < points.length; i += 2) {
      x[0] = Math.min(x[0], points[i]); x[1] = Math.max(x[1], points[i]);
      (series.role === 'cp' ? cp : outline).push(points[i + 1]);
    }
  }
  if (!cp.length && !outline.length) return null;
  cp.sort((a, b) => a - b);
  const all = cp.length ? [cp[0], cp.at(-1)] : [Infinity, -Infinity];
  for (const v of outline) { all[0] = Math.min(all[0], v); all[1] = Math.max(all[1], v); }
  let inside = [Infinity, -Infinity], quartiles = null, fences = null;
  if (cp.length) {
    quartiles = [quantile(cp, 0.25), quantile(cp, 0.75)];
    const iqr = quartiles[1] - quartiles[0];
    fences = [quartiles[0] - rule.fence_iqr * iqr, quartiles[1] + rule.fence_iqr * iqr];
    for (const v of cp) if (v >= fences[0] && v <= fences[1]) { inside[0] = Math.min(inside[0], v); inside[1] = Math.max(inside[1], v); }
  }
  for (const v of outline) { inside[0] = Math.min(inside[0], v); inside[1] = Math.max(inside[1], v); }
  const span = inside[1] - inside[0] || 1, step = rule.round_to;
  const cpDefault = [Math.floor((inside[0] - rule.pad_fraction * span) / step) * step, Math.ceil((inside[1] + rule.pad_fraction * span) / step) * step];
  let below = 0, above = 0;
  for (const v of cp) { if (v < cpDefault[0]) below++; else if (v > cpDefault[1]) above++; }
  for (const v of outline) { if (v < cpDefault[0]) below++; else if (v > cpDefault[1]) above++; }
  return {x_m: x, cp_full: all, cp_default: cpDefault, cp_inside_fences: inside, quartiles, fences, beyond_default: {below, above}, rule: rule.text};
}

/** Build the data file. stations: [{y_m, series:[[x0, v0, ...] per series]}]. */
export function encodeCpSweep({job_id, source = {}, x_axis, y_axis, series, stations, reference_y_m, initial_y_m, cp_plot_y_parameter_m = null, dy_m, y_extent_m, domain = null, quant = DEFAULT_QUANT}) {
  const sorted = [...stations].sort((a, b) => a.y_m - b.y_m);
  const file = {
    format: CP_SWEEP_FORMAT, schema_version: CP_SWEEP_SCHEMA, job_id: String(job_id), source,
    x_axis, y_axis, quant: {x_m: quant.x_m, value: quant.value}, dtype: 'int16le-interleaved',
    reference_y_m, initial_y_m: finite(initial_y_m) ? initial_y_m : reference_y_m, cp_plot_y_parameter_m,
    dy_m, y_extent_m, domain, series,
    stations: sorted.map(station => ({
      y_m: Math.round(station.y_m * 1e6) / 1e6,
      counts: station.series.map(points => points.length / 2),
      data: station.series.map(points => packPoints(points, quant))
    }))
  };
  file.axis = sweepAxes(file);
  return validateCpSweep(file) && file;
}

/** Check shape and bounds without decoding the point data. Returns the file. */
export function validateCpSweep(file) {
  if (!file || typeof file !== 'object') fail('not an object');
  if (file.format !== CP_SWEEP_FORMAT || file.schema_version !== CP_SWEEP_SCHEMA) fail('unknown format or schema version');
  if (!/^[1-9][0-9]{0,17}$/.test(file.job_id)) fail('job_id');
  if (!finite(file.quant?.x_m) || !finite(file.quant?.value) || file.quant.x_m <= 0 || file.quant.value <= 0) fail('quant');
  if (file.dtype !== 'int16le-interleaved') fail('dtype');
  for (const axis of ['x_axis', 'y_axis']) if (!text(file[axis]?.label, 120)) fail(`${axis}.label`);
  if (!Array.isArray(file.series) || !file.series.length || file.series.length > MAX_SERIES) fail('series');
  const ids = new Set();
  for (const s of file.series) {
    if (!/^[a-z0-9-]{1,40}$/.test(s?.id) || ids.has(s.id)) fail('series id');
    ids.add(s.id);
    if (!text(s.name, 160) || !['cp', 'outline'].includes(s.role)) fail(`series ${s.id}`);
    if (s.color != null && !/^#[0-9a-f]{6}$/i.test(s.color)) fail(`series ${s.id} color`);
  }
  for (const key of ['reference_y_m', 'initial_y_m', 'dy_m']) if (!finite(file[key])) fail(key);
  if (file.cp_plot_y_parameter_m != null && !finite(file.cp_plot_y_parameter_m)) fail('cp_plot_y_parameter_m');
  if (file.domain != null && !['half', 'full', 'one-side'].includes(file.domain)) fail('domain');
  const range = value => Array.isArray(value) && value.length === 2 && value.every(v => finite(v) && Math.abs(v) <= 1000) && value[0] < value[1];
  const axis = file.axis;
  if (!axis || typeof axis !== 'object' || !range(axis.x_m) || !range(axis.cp_default) || !(range(axis.cp_full) || (axis.cp_full?.[0] === axis.cp_full?.[1] && finite(axis.cp_full?.[0])))) fail('axis');
  if (!Number.isInteger(axis.beyond_default?.below) || !Number.isInteger(axis.beyond_default?.above) || axis.beyond_default.below < 0 || axis.beyond_default.above < 0) fail('axis.beyond_default');
  if (!text(axis.rule, 400)) fail('axis.rule');
  if (!Array.isArray(file.stations) || !file.stations.length || file.stations.length > MAX_STATIONS) fail('stations');
  let previous = -Infinity;
  for (const station of file.stations) {
    if (!finite(station?.y_m) || station.y_m <= previous) fail('stations must have finite, strictly increasing y_m');
    previous = station.y_m;
    if (!Array.isArray(station.counts) || !Array.isArray(station.data) || station.counts.length !== file.series.length || station.data.length !== file.series.length) fail(`station ${station.y_m} series count`);
    station.counts.forEach((count, i) => {
      if (!Number.isInteger(count) || count < 0 || count > MAX_POINTS) fail(`station ${station.y_m} count`);
      if (typeof station.data[i] !== 'string' || station.data[i].length !== Math.ceil(count * 4 / 3) * 4) fail(`station ${station.y_m} series ${file.series[i].id} length`);
    });
  }
  return file;
}

/** Index of the station nearest to y (ties go to the lower y). */
export function nearestStation(file, y) {
  const stations = file.stations;
  if (!finite(y)) return -1;
  let lo = 0, hi = stations.length - 1;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (stations[mid].y_m < y) lo = mid + 1; else hi = mid; }
  return lo > 0 && Math.abs(stations[lo - 1].y_m - y) <= Math.abs(stations[lo].y_m - y) ? lo - 1 : lo;
}

/** Decoded series of one station: [{series, points: Float64Array}]. */
export function stationSeries(file, index) {
  const station = file.stations[index];
  if (!station) return [];
  return file.series.map((series, i) => {
    const points = unpackPoints(station.data[i], file.quant);
    if (points.length !== station.counts[i] * 2) fail(`station ${station.y_m} series ${series.id} decoded length`);
    return {series, points};
  });
}

/**
 * Compare a station against a reference point set (STAR's own export of the
 * saved plot), point by point in STAR's order. Sorting by x is not used: the
 * upper and lower surfaces share x near the leading and trailing edges, so a
 * sort pairs different surfaces. `matched` needs equal counts and every x
 * within `xTolerance` [m]. Returns {count, reference_count, matched,
 * max_abs_dx, max_abs_dvalue, rms_dvalue}.
 */
export function compareToReference(points, reference, {xTolerance = DEFAULT_QUANT.x_m, maxAbsValue = null} = {}) {
  const count = points.length / 2, referenceCount = reference.length / 2;
  if (count !== referenceCount) return {count, reference_count: referenceCount, matched: false};
  let max = 0, sum = 0, maxDx = 0, clippedReference = 0;
  for (let i = 0; i < points.length; i += 2) {
    let refVal = reference[i + 1];
    if (finite(maxAbsValue) && maxAbsValue > 0 && Math.abs(refVal) > maxAbsValue) {
      refVal = refVal > maxAbsValue ? maxAbsValue : -maxAbsValue;
      clippedReference++;
    }
    const d = Math.abs(points[i + 1] - refVal);
    max = Math.max(max, d); sum += d * d; maxDx = Math.max(maxDx, Math.abs(points[i] - reference[i]));
  }
  return {count, reference_count: referenceCount, matched: maxDx <= xTolerance, max_abs_dx: maxDx, max_abs_dvalue: max,
    rms_dvalue: count ? Math.sqrt(sum / count) : 0, ...(clippedReference ? {clipped_reference: clippedReference} : {})};
}

/**
 * Parse a STAR XY plot CSV export: a header row of quoted names, then rows of
 * numbers. Columns come in (x, value) pairs per data set. STAR 20.04 pads every
 * shorter data set to the longest by repeating its last point, and writes
 * "null" for a data set with no points; both are removed here (`padding`
 * counts the dropped repeats). Returns [{label, xHeader, valueHeader, points, padding}].
 * Padding repeats the last point exactly, so it cannot be told apart from a genuine run of identical final points.
 * Dropping those is safe: an exact copy of the last point is the same dot (same x, same Cp), nothing is joined or
 * interpolated, and STAR's reference export goes through the same rule, so the 0.02 Cp gate compares like with like.
 */
export function parsePlotCsv(csv) {
  const rows = csv.replace(/\r/g, '').split('\n').filter(line => line.length);
  if (!rows.length) fail('empty plot export');
  const cells = line => { const out = []; let cur = '', quoted = false; for (const ch of line) { if (ch === '"') quoted = !quoted; else if (ch === ',' && !quoted) { out.push(cur); cur = ''; } else cur += ch; } out.push(cur); return out; };
  const header = cells(rows[0]);
  if (header.length % 2) fail('plot export has an odd number of columns');
  const sets = [];
  for (let c = 0; c < header.length; c += 2) {
    const colon = header[c].lastIndexOf(': ');
    sets.push({label: colon > 0 ? header[c].slice(0, colon) : header[c], xHeader: header[c], valueHeader: header[c + 1], points: []});
  }
  for (let r = 1; r < rows.length; r++) {
    const row = cells(rows[r]);
    for (let s = 0; s < sets.length; s++) {
      const x = row[2 * s], v = row[2 * s + 1];
      if (x === undefined || v === undefined || [x, v].some(cell => cell.trim() === '' || cell.trim() === 'null')) continue;
      const xn = Number(x), vn = Number(v);
      if (!Number.isFinite(xn) || !Number.isFinite(vn)) fail(`non-numeric cell in row ${r + 1}`);
      sets[s].points.push(xn, vn);
    }
  }
  for (const set of sets) {
    const p = set.points;
    let end = p.length;
    while (end >= 4 && p[end - 4] === p[p.length - 2] && p[end - 3] === p[p.length - 1]) end -= 2;
    set.padding = (p.length - end) / 2;
    set.points = p.slice(0, end);
  }
  return sets;
}
