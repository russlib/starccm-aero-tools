import { createHash, randomUUID } from 'node:crypto';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const finite = n => typeof n === 'number' && Number.isFinite(n);
const text = (s, max, empty = false) => typeof s === 'string' && s.isWellFormed() && s.length <= max && (empty || s.length > 0) && s === s.trim() && !/[\x00-\x1f\x7f]/.test(s);
export function canonicalJson(value) {
  if (Array.isArray(value)) return '[' + value.map(canonicalJson).join(',') + ']';
  if (value && typeof value === 'object') return '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + canonicalJson(value[k])).join(',') + '}';
  return JSON.stringify(value);
}
export function normalizeParameters(plan) {
  const overrides = plan.overrides ?? [];
  if (!Array.isArray(overrides) || overrides.length > 32) throw new TypeError('Use at most 32 parameter overrides.');
  const names = new Set();
  const normalized = overrides.map(row => {
    if (!row || Object.keys(row).sort().join(',') !== 'kind,name,units,value' || !text(row.name, 160) || !text(row.units, 40, true) ||
        names.has(row.name) || !['scalar', 'vector'].includes(row.kind) ||
        (row.kind === 'scalar' ? !finite(row.value) : !Array.isArray(row.value) || row.value.length !== 3 || !row.value.every(finite))) {
      throw new TypeError('Invalid or duplicate scalar/vector parameter override.');
    }
    names.add(row.name);
    return { name: row.name, kind: row.kind, value: structuredClone(row.value), units: row.units };
  });
  const study_id = plan.study_id ?? null;
  if (study_id !== null && !UUID.test(study_id)) throw new TypeError('Invalid study_id UUID.');
  if (overrides.length && !study_id) throw new TypeError('Parameter overrides require a study_id.');
  const parameters_sha256 = createHash('sha256').update(canonicalJson(normalized)).digest('hex');
  if (plan.parameters_sha256 !== undefined && plan.parameters_sha256 !== parameters_sha256) throw new TypeError('Parameter hash differs from the reviewed overrides.');
  const correction = plan.correct_coefficient_reference_velocity ?? false;
  if (typeof correction !== 'boolean') throw new TypeError('Coefficient reference-velocity correction must be explicit.');
  return { overrides: normalized, study_id, parameters_sha256, correct_coefficient_reference_velocity: correction };
}

/** Numeric lists/ranges are raw values in the captured units; vectors vary one explicit component. */
export function sweepValues(parameter, specification) {
  if (!parameter || parameter.status !== 'resolved' || !['scalar', 'vector'].includes(parameter.kind)) throw new TypeError('Choose a resolved captured global parameter.');
  if (!specification || Object.keys(specification).some(k => !['values', 'start', 'stop', 'step', 'component', 'range_endpoints'].includes(k))) throw new TypeError('Invalid sweep values.');
  let values;
  if (Object.hasOwn(specification, 'values')) {
    if (['start', 'stop', 'step'].some(k => Object.hasOwn(specification, k))) throw new TypeError('Choose a list or a range.');
    values = specification.values;
  } else {
    const { start, stop, step } = specification;
    if (![start, stop, step].every(finite) || step === 0 || (stop - start) * step < 0) throw new TypeError('Range step must progress from start toward stop.');
    const intervals = (stop - start) / step;
    const count = Math.floor(intervals + 1e-10) + 1;
    if (!Number.isSafeInteger(count) || count < 1 || count > 100) throw new TypeError('Use 1–100 sweep values.');
    values = Array.from({ length: count }, (_, i) => Number((start + i * step).toPrecision(15)));
  }
  if (!Array.isArray(values) || !values.length || values.length > 100 || !values.every(finite)) throw new TypeError('Use 1–100 finite numeric sweep values.');
  if (Object.hasOwn(specification, 'range_endpoints')) {
    const endpoints = specification.range_endpoints;
    if (!Object.hasOwn(specification, 'values') || !Array.isArray(endpoints) || endpoints.length !== 2 || !endpoints.every(finite) ||
        values.some(value => value < Math.min(...endpoints) || value > Math.max(...endpoints))) throw new TypeError('Invalid converted range endpoints.');
  }
  if (new Set(values).size !== values.length) throw new TypeError('Sweep values must be unique.');
  if (parameter.kind === 'scalar') {
    if (Object.hasOwn(specification, 'component')) throw new TypeError('Scalar sweeps have no vector component.');
    return [...values];
  }
  const component = specification.component;
  if (![0, 1, 2].includes(component) || !Array.isArray(parameter.value) || parameter.value.length !== 3 || !parameter.value.every(finite)) throw new TypeError('Choose a vector component (0, 1, or 2).');
  return values.map(value => parameter.value.map((v, i) => i === component ? value : v));
}

/** Informational comparison with the recorded full-car UC27 run, not a resource-fit check. */
export function sweepResourceWarnings(run) {
  const resources = run?.resources ?? run;
  const below = [['cores', 192, 'cores'], ['ram_gib', 725, 'GiB RAM'], ['hours', 12, 'hours']]
    .filter(([key, baseline]) => finite(resources?.[key]) && resources[key] < baseline);
  return below.length ? [`Below the UC27 reference (192 cores, 725 GiB, 12 h): ${below.map(([key, , unit]) => `${resources[key]} ${unit}`).join(', ')}. Large meshes may run out of memory or time.`] : [];
}

export function sweepSignChange(parameter, specification) {
  const generated = sweepValues(parameter, specification);
  const saved = parameter.kind === 'vector' ? parameter.value[specification.component] : parameter.value;
  if (!finite(saved)) throw new TypeError('The captured saved parameter value must be finite.');
  const values = generated.map(value => parameter.kind === 'vector' ? value[specification.component] : value);
  const range = !Object.hasOwn(specification, 'values') || Object.hasOwn(specification, 'range_endpoints');
  const endpoints = specification.range_endpoints || [specification.start, specification.stop];
  // Check requested endpoints as well: a step may stop short of a zero crossing.
  const requested = range ? [...values, ...endpoints] : values;
  const crosses = range && (endpoints[0] < 0 && endpoints[1] > 0 || endpoints[0] > 0 && endpoints[1] < 0);
  const required = crosses || requested.some(value => Math.sign(value) !== Math.sign(saved));
  const low = Math.min(...requested), high = Math.max(...requested);
  const axis = parameter.kind === 'vector' ? ` ${['X', 'Y', 'Z'][specification.component]} component` : '';
  const units = parameter.units ? ` ${parameter.units}` : '';
  return { required, description: `${parameter.name}${axis}: saved ${saved}${units} -> ${low === high ? low : `${low} to ${high}`}${units}${crosses ? '; requested range crosses zero' : required ? '; sign changes from the saved value' : '; sign preserved'}.` };
}

export function generateSweepPlans(base, parameter, specification, { study_id = randomUUID(), correct_coefficient_reference_velocity = false, acknowledge_sign_change = false } = {}) {
  if (!['mesh-solve', 'solve'].includes(base.mode)) throw new TypeError('Sweep requires Mesh then solve or Solve saved mesh.');
  if (typeof acknowledge_sign_change !== 'boolean') throw new TypeError('Sign-change acknowledgement must be an explicit boolean.');
  const sign = sweepSignChange(parameter, specification);
  if (sign.required && !acknowledge_sign_change) throw new TypeError(`Acknowledge the sign change before reviewing this sweep. ${sign.description}`);
  const sign_change = { ...sign, acknowledged: sign.required && acknowledge_sign_change };
  return sweepValues(parameter, specification).map((value, index) => {
    const suffix = `-c${String(index + 1).padStart(2, '0')}`;
    const plan = { ...structuredClone(base), ...(base.run_name ? { sweep_run_name: base.run_name, run_name: base.run_name.slice(0, 40 - suffix.length) + suffix } : {}), id: randomUUID(), study_id,
      overrides: [{ name: parameter.name, kind: parameter.kind, units: parameter.units, value }],
      correct_coefficient_reference_velocity, sign_change: { ...sign_change }, resource_warnings: sweepResourceWarnings(base) };
    return { ...plan, ...normalizeParameters(plan) };
  });
}
