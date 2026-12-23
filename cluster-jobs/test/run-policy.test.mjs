import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeHelperSource, normalizeRunRequest, normalizeDeferredRequest, validateRunPlan, validateSavedState } from '../lib/run-policy.mjs';
import { savedState, runFields } from './fixtures.mjs';

const sourceSha = 'a'.repeat(64);
const restart = () => savedState({ saved_iteration: 1000, cells: 123, initialized: false });

test('shared helper hashing/embedding normalizes a leading BOM and CRLF like the inspector reader', () => {
  assert.equal(normalizeHelperSource('\uFEFFclass Example {\r\n}\r\n'), 'class Example {\n}\n');
});

test('resume accepts initialized=false at positive saved iteration and resolves absolute versus additional targets', () => {
  const request = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 2000 };
  const actual = normalizeRunRequest(request, restart(), sourceSha);
  assert.deepEqual(actual, { solution_policy: 'resume', start_iteration: 1000, target_iterations: 3000, additional_iterations: 2000,
    iteration_request: { kind: 'additional', value: 2000 } });
  assert.deepEqual(normalizeRunRequest({ ...request, iteration_kind: 'absolute', iteration_value: 3000 }, restart(), sourceSha),
    { ...actual, iteration_request: { kind: 'absolute', value: 3000 } });
});

test('fresh saved-mesh solve starts at zero even when the inspected source is a solved result', () => {
  const actual = normalizeRunRequest({ mode: 'solve', solution_policy: 'fresh', iteration_kind: 'additional', iteration_value: 2000 }, restart(), sourceSha);
  assert.equal(actual.start_iteration, 0);
  assert.equal(actual.target_iterations, 2000);
  assert.equal(actual.additional_iterations, 2000);
  assert.equal(restart().saved_iteration, 1000);
});

test('explicitly absent physics is valid for mesh-only but both solve modes fail closed', () => {
  const state = savedState({ cells: 123, physics_ready: false, compatibility_entries: 3 });
  assert.equal(normalizeRunRequest({ mode: 'mesh-only' }, state, sourceSha).solution_policy, 'none');
  for (const mode of ['solve', 'mesh-solve']) assert.throws(() => normalizeRunRequest({ mode, solution_policy: 'fresh',
    iteration_kind: 'absolute', iteration_value: 1000 }, state, sourceSha), /assigned physics/);
  assert.throws(() => validateSavedState({ ...state, physics_ready: undefined }, sourceSha));
});

test('solution policy and target arithmetic fail closed for missing choices, ambiguity, overflow and unknown saved fields', () => {
  const base = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 2000 };
  for (const request of [{ ...base, solution_policy: undefined }, { ...base, iteration_value: 10000000 },
    { ...base, iteration_value: Number.MAX_SAFE_INTEGER }, { ...base, iteration_value: 0 }, { ...base, iteration_value: 1.2 },
    { ...base, target_iterations: 3000 }, { ...base, iteration_kind: 'unknown' },
    { ...base, iteration_kind: 'absolute', iteration_value: 1000 }]) assert.throws(() => normalizeRunRequest(request, restart(), sourceSha));
  assert.throws(() => normalizeRunRequest(base, savedState({ cells: 123 }), sourceSha), /no confirmed saved solution/);
  assert.throws(() => normalizeRunRequest(base, savedState(), sourceSha), /saved mesh/);
  assert.throws(() => normalizeRunRequest({ mode: 'mesh-solve', solution_policy: 'resume', target_iterations: 100 }, restart(), sourceSha), /Choose explicitly/);
});

test('version, source hash, helper hash, representation and fingerprint metadata are mandatory', () => {
  for (const state of [undefined, { ...restart(), schema: 2 }, { ...restart(), star_build: 'other-build' },
    { ...restart(), helper_sha256: 'f'.repeat(64) }, { ...restart(), source_sha256: 'f'.repeat(64) },
    { ...restart(), saved_iteration: '1000' }, { ...restart(), cells: -1 }, { ...restart(), cells: '123' },
    { ...restart(), compatibility_sha256: null }, { ...restart(), compatibility_entries: 0 },
    { ...restart(), representation_name: 'Unknown Mesh' }, { ...restart(), representation_class: 'bad\nclass' }])
    assert.throws(() => validateSavedState(state, sourceSha));
});

test('a saved draft cannot change policy or target arithmetic without a new review', () => {
  const source = { sha256: sourceSha };
  const plan = { mode: 'solve', source, ...runFields('solve', source) };
  assert.throws(() => validateRunPlan({ ...plan, target_iterations: 3000 }));
  assert.throws(() => validateRunPlan({ ...plan, solution_policy: 'fresh' }));
  assert.throws(() => validateRunPlan({ ...plan, additional_iterations: 100 }));
});

test('deferred requests preserve explicit policy and interpretation without native state or arithmetic', () => {
  const pending = { preflight_location: 'fir', saved_state: null, start_iteration: null, target_iterations: null, additional_iterations: null };
  assert.deepEqual(normalizeDeferredRequest({ mode: 'mesh-only' }), { ...pending, solution_policy: 'none', iteration_request: null });
  for (const policy of ['fresh', 'resume']) for (const kind of ['absolute', 'additional']) {
    const actual = normalizeDeferredRequest({ mode: 'solve', solution_policy: policy, iteration_kind: kind, iteration_value: 10_000_000 });
    assert.deepEqual(actual, { ...pending, solution_policy: policy, iteration_request: { kind, value: 10_000_000 } });
  }
  assert.equal(normalizeDeferredRequest({ mode: 'mesh-solve', target_iterations: 1 }).solution_policy, 'fresh');
  // The native resume state may make either request impossible; only Fir can resolve that.
  assert.doesNotThrow(() => normalizeDeferredRequest({ mode: 'solve', solution_policy: 'resume', target_iterations: 1 }));
});

test('deferred requests reject missing policy, mixed interpretations and malformed bounds', () => {
  const base = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 2000 };
  for (const request of [{ ...base, solution_policy: undefined }, { ...base, solution_policy: 'none' },
    { ...base, target_iterations: 3000 }, { ...base, iteration_kind: 'unknown' },
    ...[0, -1, 1.2, '2000', 10_000_001, Number.MAX_SAFE_INTEGER, Infinity, NaN, null].map(iteration_value => ({ ...base, iteration_value })),
    { mode: 'mesh-only', target_iterations: 1 }, { mode: 'mesh-only', iteration_kind: 'additional' },
    { mode: 'mesh-only', solution_policy: 'resume' }, { mode: 'mesh-solve', solution_policy: 'resume', target_iterations: 10 }]) {
    assert.throws(() => normalizeDeferredRequest(request));
  }
});

test('pending Fir plans reject injected resolved state and inconsistent operator intent', () => {
  const plan = { mode: 'solve', source: { sha256: sourceSha }, mesh_operations: [],
    ...normalizeDeferredRequest({ mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 2000 }) };
  assert.deepEqual(validateRunPlan(plan), normalizeDeferredRequest({ mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 2000 }));
  for (const change of [{ saved_state: restart() }, { saved_state: undefined }, { start_iteration: 0 },
    { target_iterations: 3000 }, { additional_iterations: 2000 }, { mesh_operations: ['Automated Mesh'] },
    { mesh_operations: null }, { iteration_request: null }, { iteration_request: { kind: 'absolute', value: 0 } },
    { solution_policy: 'none' }, { preflight_location: 'browser' }, { source: { sha256: 'bad' } }]) {
    assert.throws(() => validateRunPlan({ ...plan, ...change }));
  }
  const mesh = { ...plan, mode: 'mesh-only', ...normalizeDeferredRequest({ mode: 'mesh-only' }) };
  assert.doesNotThrow(() => validateRunPlan(mesh));
  assert.throws(() => validateRunPlan({ ...mesh, iteration_request: { kind: 'absolute', value: 1 } }));
});
