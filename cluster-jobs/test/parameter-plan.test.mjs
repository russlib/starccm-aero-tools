import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { canonicalJson, normalizeParameters, sweepValues, generateSweepPlans, sweepSignChange, sweepResourceWarnings } from '../lib/parameter-plan.mjs';
import { slurmJobName } from '../lib/validation.mjs';

const parameter = { name: 'Air_Speed', kind: 'vector', units: 'kph', value: [-100, 0, 0], status: 'resolved' };
const study_id = '11111111-1111-4111-8111-111111111111';
test('parameter digest is canonical sorted-key JSON and binds every override', () => {
  const a = { study_id, overrides: [{ name: 'Speed', kind: 'scalar', value: 80, units: 'kph' }] };
  const b = { study_id, overrides: [{ units: 'kph', value: 80, kind: 'scalar', name: 'Speed' }] };
  const expected = '[{"kind":"scalar","name":"Speed","units":"kph","value":80}]';
  assert.equal(canonicalJson(a.overrides), expected);
  assert.equal(normalizeParameters(a).parameters_sha256, createHash('sha256').update(expected).digest('hex'));
  assert.deepEqual(normalizeParameters(a), normalizeParameters(b));
  assert.notEqual(normalizeParameters(a).parameters_sha256, normalizeParameters({ ...a, overrides: [{ ...a.overrides[0], value: 90 }] }).parameters_sha256);
  assert.equal(normalizeParameters({}).correct_coefficient_reference_velocity, false);
  assert.throws(() => normalizeParameters({ ...a, parameters_sha256: '0'.repeat(64) }), /hash/);
  assert.throws(() => normalizeParameters({ overrides: a.overrides }), /study/);
  assert.throws(() => normalizeParameters({ ...a, overrides: [a.overrides[0], a.overrides[0]] }), /duplicate/);
  assert.throws(() => normalizeParameters({ ...a, overrides: [{ ...a.overrides[0], kind: 'vector', value: [1, 2] }] }));
});
test('reviewed sweep plans have distinct identities and preserve source, units, vector axes and mode', () => {
  const base = { mode: 'mesh-solve', source: { sha256: 'a'.repeat(64) }, resources: { cores: 48 } };
  const plans = generateSweepPlans(base, parameter, { start: -80, stop: -130, step: -10, component: 0 }, { study_id });
  assert.equal(plans.length, 6);
  assert.equal(new Set(plans.map(p => p.id)).size, 6);
  assert.equal(new Set(plans.map(p => p.parameters_sha256)).size, 6);
  assert.ok(plans.every(p => p.study_id === study_id && p.mode === base.mode && p.overrides[0].units === 'kph'));
  assert.deepEqual(plans.at(-1).overrides[0].value, [-130, 0, 0]);
  assert.deepEqual(base, { mode: 'mesh-solve', source: { sha256: 'a'.repeat(64) }, resources: { cores: 48 } });
  plans[0].source.sha256 = 'changed'; assert.equal(plans[1].source.sha256, 'a'.repeat(64));
  assert.equal(generateSweepPlans({ ...base, mode: 'solve' }, parameter, { values: [-90], component: 0 })[0].mode, 'solve');
  assert.throws(() => generateSweepPlans({ ...base, mode: 'mesh-only' }, parameter, { values: [-90], component: 0 }));
});
test('sweep ranges and lists are finite, bounded and unambiguous', () => {
  const scalar = { ...parameter, kind: 'scalar', value: 1 };
  assert.deepEqual(sweepValues(scalar, { start: 0, stop: 0.3, step: 0.1 }), [0, 0.1, 0.2, 0.3]);
  assert.deepEqual(sweepValues(parameter, { values: [2, 3], component: 1 }), [[-100, 2, 0], [-100, 3, 0]]);
  for (const spec of [{ values: [] }, { values: [1, 1] }, { values: [Infinity] }, { start: 1, stop: 2, step: -1 },
    { start: 1, stop: 2, step: 0 }, { start: 0, stop: 100, step: 1 }, { values: [1], start: 1 }, { values: [1], component: 3 }]) {
    assert.throws(() => sweepValues(parameter, spec));
  }
  assert.throws(() => sweepValues({ ...scalar, status: 'unresolved' }, { values: [1] }));
});

test('sign changes require separate explicit acknowledgement and preserve reviewed evidence outside the override hash', () => {
  const base = { mode: 'mesh-solve', resources: { cores: 192, ram_gib: 725, hours: 12 } };
  const positive = { values: [80, 90], component: 0 };
  assert.throws(() => generateSweepPlans(base, parameter, positive), /Acknowledge.*Air_Speed X component.*-100.*80 to 90/);
  assert.throws(() => generateSweepPlans(base, parameter, positive, { correct_coefficient_reference_velocity: true }), /Acknowledge/);
  assert.throws(() => generateSweepPlans(base, parameter, positive, { acknowledge_sign_change: 'true' }), /explicit boolean/);
  const plans = generateSweepPlans(base, parameter, positive, { acknowledge_sign_change: true, study_id });
  assert.ok(plans.every(plan => plan.sign_change.required && plan.sign_change.acknowledged));
  assert.match(plans[0].sign_change.description, /Air_Speed X component.*saved -100 kph -> 80 to 90 kph/);
  assert.equal(plans[0].correct_coefficient_reference_velocity, false);
  assert.deepEqual(plans[0].overrides[0].value, [80, 0, 0]);
  assert.deepEqual(plans[0].resource_warnings, []);
  assert.equal(normalizeParameters({ ...plans[0], sign_change: { required: false }, resource_warnings: ['different review note'] }).parameters_sha256, plans[0].parameters_sha256);
  const sameSign = generateSweepPlans(base, parameter, { values: [-80], component: 0 })[0];
  assert.equal(sameSign.sign_change.required, false);
  assert.equal(sameSign.sign_change.acknowledged, false);
  const scalar = { ...parameter, name: 'ScalarSpeed', kind: 'scalar', value: 100 };
  assert.throws(() => generateSweepPlans(base, scalar, { values: [-80] }), /ScalarSpeed.*100.*-80/);
  assert.throws(() => generateSweepPlans(base, parameter, { values: [0], component: 0 }), /Acknowledge/);
  assert.throws(() => generateSweepPlans(base, parameter, { values: [1], component: 1 }), /Air_Speed Y component.*saved 0/);
});

test('requested ranges crossing zero require acknowledgement even when the opposite endpoint is not sampled', () => {
  const saved = { ...parameter, kind: 'scalar', value: -1 };
  const range = { start: -1, stop: 1, step: 3 };
  assert.deepEqual(sweepValues(saved, range), [-1]);
  assert.equal(sweepSignChange(saved, range).required, true);
  assert.match(sweepSignChange(saved, range).description, /range crosses zero/);
  assert.throws(() => generateSweepPlans({ mode: 'solve' }, saved, range), /Acknowledge/);
  const plan = generateSweepPlans({ mode: 'solve' }, saved, range, { acknowledge_sign_change: true })[0];
  assert.equal(plan.overrides[0].value, -1);
  assert.equal(plan.sign_change.acknowledged, true);
  assert.throws(() => generateSweepPlans({ mode: 'solve' }, { ...saved, value: 1 }, { start: 1, stop: -1, step: -3 }), /range crosses zero/);
});

test('resource warnings compare requested resources with the source-specific UC27 baseline without changing requests', () => {
  const run = { cores: 192, ram_gib: 512, hours: 2 };
  const warnings = sweepResourceWarnings(run);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /192 cores, 725 GiB, 12 h.*512 GiB RAM, 2 hours/);
  assert.match(warnings[0], /Large meshes may run out of memory or time/);
  assert.deepEqual(run, { cores: 192, ram_gib: 512, hours: 2 });
  assert.deepEqual(sweepResourceWarnings({ resources: run }), warnings);
  assert.deepEqual(sweepResourceWarnings({ cores: 192, ram_gib: 725, hours: 12 }), []);
  assert.deepEqual(sweepResourceWarnings({ cores: 192, ram_gib: 750, hours: 24 }), []);
  assert.match(sweepResourceWarnings({ cores: 48, ram_gib: 750, hours: 24 })[0], /48 cores/);
  const plan = generateSweepPlans({ mode: 'solve', resources: run }, parameter, { values: [-80], component: 0 })[0];
  assert.deepEqual(plan.resource_warnings, warnings);
});

test('converted range endpoints enforce acknowledgement on the server even when no case crosses zero', () => {
  const spec = { values: [-3.6], range_endpoints: [-3.6, 3.6], component: 0 };
  assert.throws(() => generateSweepPlans({ mode: 'solve' }, parameter, spec), /Acknowledge.*range crosses zero/);
  const plan = generateSweepPlans({ mode: 'solve' }, parameter, spec, { acknowledge_sign_change: true })[0];
  assert.deepEqual(plan.overrides[0].value, [-3.6, 0, 0]);
  assert.equal(plan.sign_change.required, true);
  assert.equal(plan.sign_change.acknowledged, true);
  for (const range_endpoints of [null, [-1], [-1, Infinity], [-1, 1, 2], [-1, 1]]) {
    assert.throws(() => sweepValues(parameter, { ...spec, range_endpoints }), /endpoints/);
  }
  assert.throws(() => sweepValues(parameter, { start: -1, stop: 1, step: 3, component: 0, range_endpoints: [-1, 1] }), /endpoints/);
});

test('named sweeps suffix each case within the label limit and preserve unnamed plans', () => {
  const base = { mode: 'solve', run_name: 'R'.repeat(40) };
  const plans = generateSweepPlans(base, parameter, { values: [-100, -90, -80], component: 0 });
  assert.deepEqual(plans.map(p => p.run_name), ['-c01', '-c02', '-c03'].map(s => 'R'.repeat(36) + s));
  assert.equal(new Set(plans.map(p => p.id)).size, 3);
  assert.ok(plans.every(p => p.sweep_run_name === base.run_name));
  assert.deepEqual(plans.map(p => slurmJobName(p)), plans.map((p, i) => `aero-${'r'.repeat(36)}-c0${i + 1}-${p.id.slice(0, 8)}`));
  assert.equal(generateSweepPlans({ mode: 'solve' }, parameter, { values: [-100], component: 0 })[0].run_name, undefined);
});
