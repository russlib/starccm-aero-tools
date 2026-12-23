import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import os from 'node:os';
import { randomUUID } from 'node:crypto';
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { createSweepManager } from '../lib/sweep.mjs';

const account = { username: 'aeroalice', slurm_account: 'def-yourpi_cpu' };
const plansFor = (count = 6) => {
  const study_id = randomUUID();
  return Array.from({ length: count }, () => ({ id: randomUUID(), study_id,
    source: { path: 'C:\\cases\\source.sim', sha256: 'a'.repeat(64) }, mode: 'mesh-solve' }));
};
async function fixture(t, overrides = {}) {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'aero-slurm-sweep-'));
  const plans = new Map(), journals = new Map(), events = [], cancelled = [];
  let selected = { status: 'connected', ...account }, changed = false, time = Date.now();
  const current = id => ({ connection: { ...selected }, busy: false, submission: journals.get(`${selected.username}:${id}`) || null });
  const transport = {
    state: async id => current(id),
    prepare: async (plan, bound) => {
      assert.deepEqual(bound, account); events.push(['prepare', plan.id]);
      const submission = { plan_id: plan.id, fir_account: bound.username, status: 'prepared', submission_attempted: false };
      journals.set(`${bound.username}:${plan.id}`, submission);
      return current(plan.id);
    },
    submitPrepared: async (plan, bound, options) => {
      assert.deepEqual(bound, account);
      const disk = JSON.parse(await readFile(path.join(directory, 'sweeps', `${plan.study_id}.json`), 'utf8'));
      assert.equal(disk.releases.find(r => r.plan_id === plan.id).status, 'attempted');
      events.push(['submit', plan.id, structuredClone(options)]);
      const submission = { plan_id: plan.id, fir_account: bound.username, status: 'submitted', job_id: String(100 + events.filter(e => e[0] === 'submit').length),
        preflight_status: 'pending', run_status: 'pending', scheduler_state: 'PENDING' };
      journals.set(`${bound.username}:${plan.id}`, submission);
      if (overrides.crashAt === events.filter(e => e[0] === 'submit').length) throw new Error('simulated lost acknowledgement');
      return current(plan.id);
    },
    refresh: async (id, bound) => { assert.deepEqual(bound, account); events.push(['refresh', id]); return current(id); },
    recover: async id => { events.push(['recover', id]); return current(id); },
    cancelPending: async (id, bound) => {
      assert.deepEqual(bound, account);
      const submission = current(id).submission;
      if (submission.scheduler_state === 'PENDING') { cancelled.push(submission.job_id); submission.scheduler_state = 'CANCELLED'; submission.cancellation_requested = true; }
      return { status: 'requested' };
    },
  };
  if (overrides.prepare) transport.prepare = plan => overrides.prepare(plan, transport, events);
  const options = { dataDirectory: directory, transport, now: () => time, loadPlan: async id => structuredClone(plans.get(id)),
    compatible: async () => !changed, onWarning: overrides.onWarning };
  if (overrides.loadPlans) options.loadPlans = async ids => { await overrides.loadPlans(); return ids.map(id => structuredClone(plans.get(id))); };
  let manager = await createSweepManager(options);
  const settle = async () => {
    for (let i = 0; i < 500; i++) {
      const values = await manager.list();
      if (values.every(s => !s.submitting && (s.status !== 'running' || s.chain_complete))) return;
      await new Promise(r => setTimeout(r, 5));
    }
    assert.fail('Sweep did not settle');
  };
  t.after(async () => { await settle(); await manager.close(); await rm(directory, { recursive: true, force: true }); });
  return { get manager() { return manager; }, directory, transport, journals, events, cancelled, settle,
    async create(count, settings) { const supplied = plansFor(count); supplied.forEach(p => plans.set(p.id, p)); return manager.create(supplied, settings); },
    async restart() { await settle(); await manager.close(); manager = await createSweepManager(options); },
    setAccount(username) { selected.username = username; }, setConnected(value) { selected.status = value ? 'connected' : 'not_connected'; },
    setConnection(fields) { Object.assign(selected, fields); },
    advance(ms = 60000) { time += ms; }, changeSource() { changed = true; }, record(id) { return journals.get(`aeroalice:${id}`); } };
}

test('multiple active sweeps keep independent journals, account bindings and exact-plan duplicate guards', async t => {
  const f = await fixture(t);
  const a = await f.create(3), b = await f.create(2);
  await f.manager.start(a.study_id, 'submit-sweep', account); await f.settle();
  await f.manager.start(b.study_id, 'submit-sweep', account); await f.settle();
  const sweeps = await f.manager.list();
  assert.equal(sweeps.length, 2);
  assert.ok(sweeps.every(s => s.status === 'running' && s.chain_complete && s.fir_account === account.username));
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 5);
  await assert.rejects(f.manager.create(a.plans), /preserved sweep/);
  await assert.rejects(f.manager.start(a.study_id, 'submit-sweep', account), /cannot be restarted/);
  assert.equal(await f.manager.ownsPlan(a.plans[0].id), true);
  await f.restart(); await f.manager.tick();
  assert.ok((await f.manager.list()).every(s => s.status === 'running'));
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 5);
});

const deferred = () => {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
};

function trackSweepControl(f) {
  const cancellationCalls = [], closeCalls = [], cancel = f.transport.cancelPending;
  f.transport.cancelPending = async (...args) => { cancellationCalls.push(args); return cancel(...args); };
  f.transport.closeSweep = async (ids, bound) => {
    assert.deepEqual(bound, account);
    closeCalls.push(ids);
    for (const id of ids) f.record(id).closed_locally = true;
  };
  return { cancellationCalls, closeCalls };
}

for (const action of ['end', 'stop']) test(`${action} latches while Submit is still validating an unbound sweep`, async t => {
  const validating = deferred(), validated = deferred();
  const f = await fixture(t, { loadPlans: async () => { validating.resolve(); await validated.promise; } });
  const sweep = await f.create(2);
  const start = f.manager.start(sweep.study_id, 'submit-sweep', account);
  await validating.promise;
  assert.equal((await f.manager.state()).fir_account, undefined);
  const rejected = assert.rejects(start, /stopped during confirmation/);
  const control = f.manager[action](sweep.study_id, action === 'end' ? 'end-sweep' : 'stop-releasing');
  const result = await control;
  assert.equal(result.stopped_by_user, true);
  validated.resolve();
  await rejected;
  assert.equal(result.status, action === 'end' ? 'ended' : 'paused');
  await f.settle();
  assert.deepEqual(f.events.filter(e => e[0] === 'submit'), []);
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
  await f.restart();
  assert.equal((await f.manager.state()).status, result.status);
  assert.deepEqual(f.events.filter(e => e[0] === 'submit'), []);
});

for (const action of ['end', 'stop']) test(`${action} latches while the bound session is being re-verified and no later member is submitted`, async t => {
  const f = await fixture(t), sweep = await f.create(4), dispatched = deferred(), receipt = deferred();
  const { cancellationCalls, closeCalls } = trackSweepControl(f);
  const submit = f.transport.submitPrepared;
  f.transport.submitPrepared = async (...args) => {
    const result = await submit(...args);
    if (args[0].id === sweep.plans[0].id) { dispatched.resolve(); await receipt.promise; }
    return result;
  };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await dispatched.promise;
  // #143: a transient check failure leaves the bound member pending re-verification, not connected.
  f.setConnection({ status: 'not_connected', error_code: 'session_verification_pending', authenticating: false });
  const control = f.manager[action](sweep.study_id, action === 'end' ? 'end-sweep' : 'stop-releasing');
  try {
    for (let i = 0; i < 100 && !(await f.manager.state()).stopped_by_user; i++) await new Promise(r => setTimeout(r, 5));
    assert.equal((await f.manager.state()).stopped_by_user, true, 'Latch is set during re-verification');
  } finally { f.setConnection({ status: 'connected', error_code: undefined }); receipt.resolve(); }
  const result = await control;
  assert.equal(result.status, action === 'end' ? 'ended' : 'paused');
  assert.deepEqual(f.cancelled, ['101'], 'Reconnection permits the pending cancellation to settle');
  assert.deepEqual(cancellationCalls.map(([id]) => id), [sweep.plan_ids[0]]);
  assert.deepEqual(closeCalls, action === 'end' ? [sweep.plan_ids] : []);
  assert.equal(f.record(sweep.plan_ids[0]).closed_locally === true, action === 'end');
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 1, 'No member after the latch is submitted');
});

for (const action of ['end', 'stop']) test(`${action} stays ending without cancellation or local close while re-verification remains disconnected`, { timeout: 10_000 }, async t => {
  const f = await fixture(t), sweep = await f.create(4), dispatched = deferred(), receipt = deferred();
  const { cancellationCalls, closeCalls } = trackSweepControl(f), submit = f.transport.submitPrepared;
  f.transport.submitPrepared = async (...args) => {
    const result = await submit(...args);
    if (args[0].id === sweep.plan_ids[0]) { dispatched.resolve(); await receipt.promise; }
    return result;
  };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await dispatched.promise;
  f.setConnection({ status: 'not_connected', error_code: 'session_verification_pending', authenticating: false });
  const confirmation = action === 'end' ? 'end-sweep' : 'stop-releasing';
  const control = f.manager[action](sweep.study_id, confirmation);
  try {
    for (let i = 0; i < 100 && !(await f.manager.state()).stopped_by_user; i++) await new Promise(r => setTimeout(r, 5));
    assert.equal((await f.manager.state()).stopped_by_user, true, 'Latch must precede the in-flight receipt');
  } finally { receipt.resolve(); }
  const result = await control;
  assert.equal(result.status, 'ending');
  assert.deepEqual(result.cancellation_outcomes.map(r => r.status), ['error', 'not-submitted', 'not-submitted', 'not-submitted']);
  const assertPreserved = async () => {
    const state = await f.manager.state(sweep.study_id);
    const disk = JSON.parse(await readFile(path.join(f.directory, 'sweeps', `${sweep.study_id}.json`), 'utf8'));
    for (const snapshot of [state, disk]) {
      assert.equal(snapshot.status, 'ending');
      assert.equal(snapshot.stopped_by_user, true);
      assert.equal(snapshot.ended_by_user, undefined);
      assert.equal(snapshot.ended_at, undefined);
      assert.deepEqual(snapshot.releases.map(r => r.status), ['submitted', 'pending', 'pending', 'pending']);
      assert.ok(snapshot.releases.every(r => r.progress?.closed_locally !== true && r.last_status?.closed_locally !== true));
    }
    assert.deepEqual(cancellationCalls, [], 'No cancellation request may be sent without verification');
    assert.deepEqual(f.cancelled, [], 'No cancellation may be confirmed');
    assert.deepEqual(closeCalls, [], 'Unconfirmed members must never reach closeSweep');
    assert.ok(sweep.plan_ids.every(id => f.record(id).closed_locally !== true));
    assert.equal(f.record(sweep.plan_ids[0]).scheduler_state, 'PENDING');
    assert.equal(f.events.filter(e => e[0] === 'submit').length, 1);
  };
  await assertPreserved();
  f.advance(); await f.manager.tick();
  await f.manager[action](sweep.study_id, confirmation);
  await assertPreserved();
  await f.restart(); f.advance(); await f.manager.tick();
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
  await assert.rejects(f.manager.create(sweep.plans), /preserved sweep/);
  await assertPreserved();
  f.setConnection({ status: 'connected', error_code: undefined, authenticating: false });
  const reconciled = await f.manager[action](sweep.study_id, confirmation);
  assert.equal(reconciled.status, action === 'end' ? 'ended' : 'paused');
  assert.deepEqual(f.cancelled, ['101']);
  assert.deepEqual(cancellationCalls.map(([id]) => id), [sweep.plan_ids[0]]);
  assert.deepEqual(closeCalls, action === 'end' ? [sweep.plan_ids] : []);
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 1, 'Reconciliation must not submit any new members');
});

for (const connection of [
  { status: 'checking', error_code: 'session_verification_pending', authenticating: true },
  { status: 'not_connected', error_code: 'session_verification_pending', authenticating: true },
  { status: 'not_connected', error_code: 'session_slot_conflict', authenticating: false },
  { status: 'expired', authenticating: false },
]) for (const action of ['end', 'stop']) test(`${action} refuses ${connection.status}${connection.error_code ? ` + ${connection.error_code}` : ''}${connection.authenticating ? ' during authentication' : ''} without cancellation, duplicate submission or local close`, { timeout: 10_000 }, async t => {
  const f = await fixture(t), sweep = await f.create(3), dispatched = deferred(), receipt = deferred();
  const { cancellationCalls, closeCalls } = trackSweepControl(f), submit = f.transport.submitPrepared;
  f.transport.submitPrepared = async (...args) => {
    const result = await submit(...args);
    if (args[0].id === sweep.plan_ids[0]) { dispatched.resolve(); await receipt.promise; }
    return result;
  };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await dispatched.promise;
  f.setConnection(connection);
  const refused = f.manager[action](sweep.study_id, action === 'end' ? 'end-sweep' : 'stop-releasing').then(() => null, error => error);
  try {
    const state = await f.manager.state(sweep.study_id);
    assert.equal(state.status, 'running');
    assert.equal(state.stopped_by_user, false, 'An unverified sign-in must not acquire the latch');
  } finally { receipt.resolve(); }
  const error = await refused;
  assert.equal(error?.status, 409);
  assert.match(error.message, /Connect/);
  await f.settle();
  const assertPreserved = async () => {
    const state = await f.manager.state(sweep.study_id);
    const disk = JSON.parse(await readFile(path.join(f.directory, 'sweeps', `${sweep.study_id}.json`), 'utf8'));
    for (const snapshot of [state, disk]) {
      assert.equal(snapshot.status, 'paused', 'The interrupted chain is preserved, never silently ended');
      assert.equal(snapshot.stopped_by_user, false);
      assert.equal(snapshot.ended_by_user, undefined);
      assert.equal(snapshot.ended_at, undefined);
      assert.deepEqual(snapshot.releases.map(r => r.status), ['submitted', 'pending', 'pending']);
    }
    assert.deepEqual(cancellationCalls, []);
    assert.deepEqual(f.cancelled, []);
    assert.deepEqual(closeCalls, []);
    assert.ok(sweep.plan_ids.every(id => f.record(id).closed_locally !== true));
    assert.deepEqual(f.events.filter(e => e[0] === 'submit').map(e => e[1]), [sweep.plan_ids[0]]);
  };
  f.advance(); await f.manager.tick(); await assertPreserved();
  await f.restart(); await assertPreserved();
  assert.equal(f.events.some(e => e[0] === 'refresh' && e[1] === sweep.plan_ids[0]), false, 'No refresh may occur before reconnection');
  f.setConnection({ status: 'connected', error_code: undefined, authenticating: false });
  f.advance(); await f.manager.tick();
  assert.ok(f.events.some(e => e[0] === 'refresh' && e[1] === sweep.plan_ids[0]), 'Reconnection resumes read-only reconciliation');
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
  await assertPreserved();
});

test('stop and end stay refused when the bound account is genuinely signed out', async t => {
  const f = await fixture(t), sweep = await f.create(2);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  f.setConnection({ status: 'not_connected', error_code: undefined });
  await assert.rejects(f.manager.stop(sweep.study_id, 'stop-releasing'), error => error.status === 409);
});

for (const action of ['end', 'stop']) test(`${action} mid-chain waits for the dispatched job and cancels only known pending IDs`, async t => {
  const f = await fixture(t), sweep = await f.create(4), dispatched = deferred(), receipt = deferred();
  const submit = f.transport.submitPrepared;
  f.transport.submitPrepared = async (...args) => {
    const result = await submit(...args);
    if (args[0].id === sweep.plans[1].id) { dispatched.resolve(); await receipt.promise; }
    return result;
  };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await dispatched.promise;
  f.record(sweep.plans[0].id).scheduler_state = 'RUNNING';
  let returned = false;
  const control = f.manager[action](sweep.study_id, action === 'end' ? 'end-sweep' : 'stop-releasing').then(result => { returned = true; return result; });
  try {
    for (let i = 0; i < 100 && !(await f.manager.state()).stopped_by_user; i++) await new Promise(r => setTimeout(r, 5));
    assert.equal((await f.manager.state()).stopped_by_user, true);
    assert.equal(returned, false);
  } finally { receipt.resolve(); }
  const result = await control;
  assert.equal(result.status, action === 'end' ? 'ended' : 'paused');
  assert.deepEqual(result.releases.map(r => r.job_id), ['101', '102', undefined, undefined]);
  assert.deepEqual(f.cancelled, ['102']);
  await f.settle(); await f.manager.tick();
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 2);
  const disk = JSON.parse(await readFile(path.join(f.directory, 'sweeps', `${sweep.study_id}.json`), 'utf8'));
  assert.equal(disk.status, result.status);
  assert.deepEqual(disk.releases.map(r => r.status), ['submitted', 'submitted', 'pending', 'pending']);
});

test('session revocation after an awaited account check prevents the next sbatch', async t => {
  const f = await fixture(t), sweep = await f.create(2), state = f.transport.state;
  let revoked = false;
  f.transport.state = async id => {
    const result = await state(id);
    if (!id && !revoked && f.events.filter(e => e[0] === 'prepare').length === 2) {
      revoked = true; await f.manager.pauseForSessionChange();
    }
    return result;
  };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  assert.equal(revoked, true);
  assert.equal((await f.manager.state()).status, 'paused');
  assert.deepEqual(f.events.filter(e => e[0] === 'submit'), []);
  assert.deepEqual((await f.manager.state()).releases.map(r => r.status), ['pending', 'pending']);
});

test('session change during the initial Submit account check invalidates the confirmation', async t => {
  const f = await fixture(t), sweep = await f.create(2), state = f.transport.state;
  let revoked = false;
  f.transport.state = async id => {
    const result = await state(id);
    if (!id && !revoked) { revoked = true; await f.manager.pauseForSessionChange(); }
    return result;
  };
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /session changed during confirmation/);
  assert.deepEqual(f.events, []);
  assert.equal((await f.manager.state()).status, 'reviewed');
});

test('all packages transfer before submission; round-robin lanes have afterok predecessors and only heads stagger', async t => {
  const f = await fixture(t), sweep = await f.create(7, { lanes: 3, stagger_ms: 90000 });
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  assert.deepEqual(f.events.slice(0, 7).map(e => e[0]), Array(7).fill('prepare'));
  const calls = f.events.filter(e => e[0] === 'submit');
  assert.deepEqual(calls.map(c => c[2]), [
    { dependency: null, begin_seconds: 0, kill_invalid: true },
    { dependency: null, begin_seconds: 90, kill_invalid: true },
    { dependency: null, begin_seconds: 180, kill_invalid: true },
    { dependency: '101', begin_seconds: 0, kill_invalid: true },
    { dependency: '102', begin_seconds: 0, kill_invalid: true },
    { dependency: '103', begin_seconds: 0, kill_invalid: true },
    { dependency: '104', begin_seconds: 0, kill_invalid: true },
  ]);
  await f.manager.tick();
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 7, 'Polling is read-only');
});

test('any failed transfer prevents every sbatch call', async t => {
  const f = await fixture(t, { prepare: async (plan, transport, events) => { events.push(['prepare', plan.id]); return { submission: { status: 'error' } }; } });
  const sweep = await f.create(3);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 0);
  assert.equal((await f.manager.state()).status, 'paused');
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
});

test('partial chain lost acknowledgement and restart recover submitted IDs without double submission', async t => {
  const f = await fixture(t, { crashAt: 2 }), sweep = await f.create(5, { lanes: 2 });
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  f.record(sweep.plans[1].id).status = 'ambiguous';
  const recover = f.transport.recover;
  f.transport.recover = async id => { f.record(id).status = 'submitted'; return recover(id); };
  await f.restart(); await f.manager.tick();
  const state = await f.manager.state();
  assert.equal(state.status, 'paused'); assert.equal(state.resumable, false);
  assert.deepEqual(state.releases.map(r => r.job_id), ['101', '102', undefined, undefined, undefined]);
  assert.deepEqual(state.releases.map(r => r.status), ['submitted', 'submitted', 'pending', 'pending', 'pending']);
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
  await f.manager.tick();
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 2);
  await f.manager.end(sweep.study_id, 'end-sweep');
  assert.deepEqual(f.cancelled, ['101', '102']);
});

test('reconciliation shows completion, raw failures, dependency removal, running, pending and unknown honestly', async t => {
  const f = await fixture(t), sweep = await f.create(6, { lanes: 2 });
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  const states = ['FAILED', 'COMPLETED', 'CANCELLED', 'RUNNING', 'CANCELLED', 'PENDING'];
  sweep.plans.forEach((plan, i) => Object.assign(f.record(plan.id), { scheduler_state: states[i], run_status: i === 1 ? 'completed' : 'pending',
    scheduler_reason: i === 2 ? 'DependencyNeverSatisfied' : null }));
  await f.manager.tick();
  const state = await f.manager.state();
  assert.deepEqual(state.releases.map(r => r.case_state), ['failed', 'completed', 'removed by dependency', 'running', 'removed by dependency', 'pending']);
  assert.equal(state.releases[4].dependency_inferred, true);
  assert.equal(state.cases_done, 4);
  Object.assign(f.record(sweep.plans[3].id), { scheduler_state: 'LAUNCH_FAILED' });
  Object.assign(f.record(sweep.plans[5].id), { scheduler_state: 'CANCELLED', scheduler_reason: 'DependencyNeverSatisfied' });
  f.advance(); await f.manager.tick(); assert.equal((await f.manager.state()).status, 'failed');
});

test('guarded stop cancels only this sweep pending IDs and never running or other sweep jobs', async t => {
  const f = await fixture(t), a = await f.create(3), b = await f.create(2);
  await f.manager.start(a.study_id, 'submit-sweep', account); await f.settle();
  await f.manager.start(b.study_id, 'submit-sweep', account); await f.settle();
  f.record(a.plans[0].id).scheduler_state = 'RUNNING';
  await assert.rejects(f.manager.stop(a.study_id, 'yes'), /Confirm/);
  await assert.rejects(f.manager.end(a.study_id, 'yes'), /Confirm/);
  assert.deepEqual(f.cancelled, []);
  await f.manager.stop(a.study_id, 'stop-releasing');
  assert.deepEqual(f.cancelled, ['102', '103']);
  assert.equal((await f.manager.state(b.study_id)).status, 'running');
  await f.manager.end(a.study_id, 'end-sweep');
  assert.equal((await f.manager.state(a.study_id)).status, 'ended');
  assert.equal(f.record(a.plans[0].id).scheduler_state, 'RUNNING');
});

test('account changes redact every other account case and never refresh or cancel it', async t => {
  const f = await fixture(t), sweep = await f.create(2);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  f.events.length = 0; f.setAccount('aerobob');
  await f.manager.pauseForSessionChange(); await f.manager.tick();
  assert.deepEqual(f.events, []);
  assert.deepEqual((await f.manager.state(sweep.study_id)).plans, []);
  assert.deepEqual((await f.manager.list())[0].releases, []);
  await assert.rejects(f.manager.stop(sweep.study_id, 'stop-releasing'), /Connect/);
  await assert.rejects(f.manager.end(sweep.study_id, 'end-sweep'), /Connect/);
  assert.deepEqual(f.cancelled, []);
  f.setAccount(account.username); await f.manager.tick();
  assert.equal((await f.manager.state()).status, 'running');
});

test('validation, changed-source resume availability and unreadable journals fail closed', async t => {
  const f = await fixture(t);
  for (const lanes of [0, 5, 1.5, '2']) await assert.rejects(f.create(1, { lanes }), /1 to 4/);
  for (const stagger_ms of [-1, Infinity, 86400001]) await assert.rejects(f.create(1, { stagger_ms }), /stagger/);
  const sweep = await f.create(1);
  await assert.rejects(f.manager.start(sweep.study_id, 'yes', account), /Confirm/);
  f.changeSource(); const changed = await f.manager.state();
  assert.equal(changed.resumable, false); assert.match(changed.resume_reason, /source or inspection changed/);
  await f.manager.end(sweep.study_id, 'end-sweep');
  await writeFile(path.join(f.directory, 'sweeps', `${sweep.study_id}.json`), '{broken');
  await f.restart();
  await assert.rejects(f.create(1), /unreadable/);
});


test('legacy paused sweep can explicitly migrate unchanged remaining cases without resubmitting its existing job', async t => {
  const f = await fixture(t), sweep = await f.create(3);
  const at = Date.now();
  Object.assign(sweep, { schema: 1, status: 'paused', fir_account: account.username, slurm_account: account.slurm_account, stopped_by_user: true, last_release_at: at });
  delete sweep.lanes; delete sweep.chain_complete;
  Object.assign(sweep.releases[0], { status: 'submitted', attempted_at: at });
  f.journals.set(`aeroalice:${sweep.plans[0].id}`, { plan_id: sweep.plans[0].id, fir_account: account.username,
    status: 'submitted', job_id: '99', scheduler_state: 'COMPLETED', run_status: 'completed', preflight_status: 'passed', run_checked_at: '2020-01-01T00:00:00Z' });
  await writeFile(path.join(f.directory, 'sweeps', `${sweep.study_id}.json`), JSON.stringify(sweep));
  await f.restart();
  assert.equal((await f.manager.state()).resumable, true);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  const calls = f.events.filter(e => e[0] === 'submit');
  assert.equal(calls.length, 2); assert.equal(calls[0][2].dependency, null, 'Completed predecessors can already be purged');
  assert.ok(!calls.some(c => c[1] === sweep.plans[0].id));
  assert.equal((await f.manager.state()).chain_complete, true);
});

for (const raw of ['FAILED', 'LAUNCH_FAILED', 'UNKNOWN', 'RUNNING+']) test(`legacy migration preserves fresh known-success guards for ${raw}`, async t => {
  const f = await fixture(t), sweep = await f.create(2), at = Date.now();
  Object.assign(sweep, { schema: 1, status: 'paused', fir_account: account.username, slurm_account: account.slurm_account, last_release_at: at });
  delete sweep.lanes; delete sweep.chain_complete;
  Object.assign(sweep.releases[0], { status: 'submitted', attempted_at: at });
  f.journals.set(`aeroalice:${sweep.plans[0].id}`, { plan_id: sweep.plans[0].id, fir_account: account.username, status: 'submitted', job_id: '99',
    scheduler_state: raw, run_status: 'pending', preflight_status: 'pending', run_checked_at: new Date().toISOString() });
  await writeFile(path.join(f.directory, 'sweeps', `${sweep.study_id}.json`), JSON.stringify(sweep)); await f.restart();
  assert.equal((await f.manager.state()).resumable, false, 'UI must not offer a certainly rejected resume');
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /failed or is unconfirmed/);
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 0);
});

test('fresh acknowledged predecessors do not wait for accounting visibility', async t => {
  const f = await fixture(t), sweep = await f.create(8, { lanes: 2 });
  const submit = f.transport.submitPrepared;
  f.transport.submitPrepared = async (...args) => {
    const result = await submit(...args);
    delete result.submission.scheduler_state;
    return result;
  };
  f.transport.refresh = async () => { throw new Error('slurmdbd has not recorded this job'); };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  assert.equal((await f.manager.state()).chain_complete, true);
  assert.equal(f.events.filter(e => e[0] === 'submit').length, 8);
});

for (const action of ['stop', 'end']) test(`${action} reports scheduler cancellation errors per case`, async t => {
  const f = await fixture(t), sweep = await f.create(2);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  f.transport.cancelPending = async () => { throw new Error('Unable to contact slurm controller'); };
  const result = await f.manager[action](sweep.study_id, action === 'end' ? 'end-sweep' : 'stop-releasing');
  assert.equal(result.status, 'ending');
  assert.deepEqual(result.cancellation_outcomes.map(r => r.status), ['error', 'error']);
  assert.match(result.message, /Some cancellations or receipts remain unconfirmed/);
  assert.deepEqual(f.cancelled, []);
});


test('an intent interrupted before sbatch remains unsent and can be ended after read-only reconciliation', async t => {
  const f = await fixture(t), sweep = await f.create(2);
  f.transport.submitPrepared = async () => { throw new Error('simulated crash before dispatch'); };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle(); await f.restart(); await f.manager.tick();
  const state = await f.manager.state();
  assert.equal(state.releases[0].not_submitted, true); assert.equal(state.releases[0].case_state, 'not submitted');
  assert.equal((await f.manager.end(sweep.study_id, 'end-sweep')).status, 'ended');
  assert.deepEqual(f.cancelled, []);
});

test('an unavailable accounting query does not prevent exact pending-ID cancellation or hide other cases', async t => {
  const f = await fixture(t), sweep = await f.create(3);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  const refresh = f.transport.refresh;
  f.transport.refresh = async (id, account) => { if (id === sweep.plans[0].id) throw new Error('accounting unavailable'); return refresh(id, account); };
  await f.manager.tick();
  const state = await f.manager.state(); assert.match(state.releases[0].status_error, /Last recorded/);
  assert.ok(state.releases[1].last_checked_at);
  await f.manager.stop(sweep.study_id, 'stop-releasing');
  assert.deepEqual(f.cancelled, ['101', '102', '103']);
});


test('explicit dependency-removal evidence survives Stop and decorated cancelled states', async t => {
  const f = await fixture(t), sweep = await f.create(3);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  Object.assign(f.record(sweep.plans[0].id), { scheduler_state: 'FAILED', run_status: 'failed' });
  Object.assign(f.record(sweep.plans[1].id), { scheduler_state: 'CANCELLED+', scheduler_reason: 'DependencyNeverSatisfied' });
  await f.manager.tick();
  assert.equal((await f.manager.state()).releases[1].case_state, 'removed by dependency');
  await f.manager.stop(sweep.study_id, 'stop-releasing');
  const state = await f.manager.state();
  assert.equal(state.releases[1].case_state, 'removed by dependency');
  assert.equal(state.releases[1].dependency_inferred, false);
  assert.equal(state.releases[2].case_state, 'cancelled', 'User cancellation must not be inferred as dependency removal');
});

test('purged and terminal jobs do not prevent Stop checking every remaining pending ID, including after one error', async t => {
  const f = await fixture(t), sweep = await f.create(5), checked = [];
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  Object.assign(f.record(sweep.plans[0].id), { scheduler_state: 'COMPLETED', run_status: 'completed', preflight_status: 'passed' });
  const cancel = f.transport.cancelPending;
  f.transport.cancelPending = async (id, bound) => {
    checked.push(id);
    if (id === sweep.plans[1].id) return { status: 'unchanged', cancellation_confirmed: true }; // Purged squeue rc=1.
    if (id === sweep.plans[2].id) throw new Error('temporary cancellation failure');
    return cancel(id, bound);
  };
  const result = await f.manager.stop(sweep.study_id, 'stop-releasing');
  assert.deepEqual(checked, sweep.plan_ids.slice(1));
  assert.deepEqual(f.cancelled, ['104', '105']);
  assert.deepEqual(result.cancellation_outcomes.map(r => r.status), ['terminal', 'unchanged', 'error', 'requested', 'requested']);
  assert.match(result.message, /Retry cancel, Stop or End/);
  f.transport.cancelPending = cancel;
  await f.manager.stop(sweep.study_id, 'stop-releasing');
  assert.ok(f.cancelled.includes('103'), 'Stop can retry failures without resubmitting');
});

test('End preserves an ambiguous sweep as ending through maintenance and restart', async t => {
  const f = await fixture(t), sweep = await f.create(2);
  f.transport.submitPrepared = async plan => {
    Object.assign(f.record(plan.id), { status: 'ambiguous', submission_attempted: true });
    throw new Error('unconfirmed sbatch');
  };
  let closed;
  f.transport.closeSweep = async (ids, bound) => { closed = { ids, bound }; };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  const ended = await f.manager.end(sweep.study_id, 'end-sweep');
  assert.equal(ended.status, 'ending');
  assert.equal(ended.cancellation_outcomes[0].status, 'unconfirmed');
  assert.equal(closed, undefined);
  assert.equal(f.record(sweep.plans[0].id).status, 'ambiguous');
  assert.deepEqual(await f.manager.beginMaintenance(), { ready: true });
  await f.restart();
  assert.equal((await f.manager.state()).status, 'ending');
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
});

test('false dispatch markers and definitive rejections are not-submitted and End never waits for a nonexistent ID', async t => {
  for (const submission of [{ status: 'ambiguous', submission_attempted: false }, { status: 'rejected', submission_rejected: true, submission_attempted: true }]) {
    const f = await fixture(t), sweep = await f.create(1);
    f.transport.submitPrepared = async plan => { Object.assign(f.record(plan.id), submission); throw new Error('not submitted'); };
    f.transport.recover = async () => { assert.fail('No job ID lookup needed for a known unsent case'); };
    await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
    const ended = await f.manager.end(sweep.study_id, 'end-sweep');
    assert.equal(ended.status, 'ended'); assert.equal(ended.releases[0].not_submitted, true);
    assert.deepEqual(ended.cancellation_outcomes.map(r => r.status), ['not-submitted']);
  }
});

test('sweep polling batches nonterminal members once per minute and leaves terminal jobs alone', async t => {
  const f = await fixture(t), sweep = await f.create(100, { lanes: 4 }), batches = [];
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  for (const plan of sweep.plans.slice(0, 90)) Object.assign(f.record(plan.id), { scheduler_state: 'COMPLETED', run_status: 'completed', preflight_status: 'passed' });
  f.events.length = 0;
  f.transport.refreshMany = async (ids, bound) => { assert.deepEqual(bound, account); batches.push(ids); return Promise.all(ids.map(f.transport.state)); };
  await f.manager.tick(); await f.manager.tick();
  assert.deepEqual(batches, [sweep.plan_ids.slice(90)]);
  assert.deepEqual(f.events, [], 'No per-job SSH refresh calls');
  f.advance(59999); await f.manager.tick(); assert.equal(batches.length, 1);
  f.advance(1); await f.manager.tick(); assert.equal(batches.length, 2);
  for (const plan of sweep.plans.slice(90)) Object.assign(f.record(plan.id), { scheduler_state: 'COMPLETED', run_status: 'completed', preflight_status: 'passed' });
  f.advance(); await f.manager.tick(); assert.equal(batches.length, 2);
  assert.equal((await f.manager.state()).status, 'completed');
});

test('FAILED dependency kills with Reason=None are inferred from lane failure, while user cancellations are cancelled', async t => {
  const f = await fixture(t), sweep = await f.create(3);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  Object.assign(f.record(sweep.plans[0].id), { scheduler_state: 'FAILED', scheduler_reason: 'None' });
  Object.assign(f.record(sweep.plans[1].id), { scheduler_state: 'FAILED', scheduler_reason: 'None' });
  Object.assign(f.record(sweep.plans[2].id), { scheduler_state: 'CANCELLED', scheduler_reason: 'None', cancellation_requested: true });
  const state = await f.manager.state();
  assert.equal(state.releases[1].case_state, 'removed by dependency'); assert.equal(state.releases[1].dependency_inferred, true);
  assert.equal(state.releases[2].case_state, 'cancelled'); assert.equal(state.releases[2].dependency_inferred, false);
});

for (const firstAction of ['stop', 'end']) for (const retryAction of ['stop', 'end']) test(`${firstAction} cancellation failure stays visible through restart and ${retryAction} retries every pending job`, async t => {
  const f = await fixture(t), sweep = await f.create(3), checked = [];
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  const cancel = f.transport.cancelPending;
  f.transport.cancelPending = async (id, bound) => { checked.push(id); if (id === sweep.plan_ids[0]) throw new Error('temporary failure'); return cancel(id, bound); };
  let closed = 0;
  f.transport.closeSweep = async () => { closed++; };
  const confirmation = action => action === 'end' ? 'end-sweep' : 'stop-releasing';
  const first = await f.manager[firstAction](sweep.study_id, confirmation(firstAction));
  assert.equal(first.status, 'ending'); assert.equal(closed, 0);
  assert.deepEqual(checked, sweep.plan_ids, 'a failure must not skip later pending jobs');
  assert.deepEqual(await f.manager.beginMaintenance(), { ready: true });
  await f.restart(); f.advance();
  f.events.length = 0; await f.manager.tick();
  assert.equal((await f.manager.state()).status, 'ending');
  assert.ok(f.events.some(event => event[0] === 'refresh' && event[1] === sweep.plan_ids[0]), 'ending jobs keep polling');
  f.transport.cancelPending = cancel;
  const retried = await f.manager[retryAction](sweep.study_id, confirmation(retryAction));
  assert.equal(retried.status, retryAction === 'end' ? 'ended' : 'paused');
  assert.ok(f.cancelled.includes('101'));
  assert.equal(closed, retryAction === 'end' ? 1 : 0);
  assert.equal(f.events.some(event => event[0] === 'submit'), false, 'retry only cancels');
});

test('a successful cancellation request without readback proof stays ending and End retries it', async t => {
  const f = await fixture(t), sweep = await f.create(1);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  const cancel = f.transport.cancelPending;
  f.transport.cancelPending = async () => ({ status: 'requested' });
  assert.equal((await f.manager.end(sweep.study_id, 'end-sweep')).status, 'ending');
  f.transport.cancelPending = cancel;
  assert.equal((await f.manager.end(sweep.study_id, 'end-sweep')).status, 'ended');
});

test('a negative cancellation readback overrides stale running evidence', async t => {
  const f = await fixture(t), sweep = await f.create(1);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  f.record(sweep.plan_ids[0]).scheduler_state = 'RUNNING';
  f.transport.cancelPending = async () => ({ status: 'requested', cancellation_confirmed: false });
  const result = await f.manager.end(sweep.study_id, 'end-sweep');
  assert.equal(result.status, 'ending');
  assert.equal(result.cancellation_outcomes[0].status, 'unconfirmed');
});

async function ambiguousEnding(f) {
  const sweep = await f.create(2);
  f.transport.submitPrepared = async plan => {
    Object.assign(f.record(plan.id), { status: 'ambiguous', submission_attempted: true });
    throw new Error('unconfirmed sbatch');
  };
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  return f.manager.end(sweep.study_id, 'end-sweep');
}

test('Close with warnings lists exact held and ambiguous members and persists the warning closure', async t => {
  const f = await fixture(t), sweep = await f.create(3);
  await f.manager.start(sweep.study_id, 'submit-sweep', account); await f.settle();
  Object.assign(f.record(sweep.plan_ids[0]), { scheduler_state: 'REQUEUE_HOLD', run_status: 'held' });
  Object.assign(f.record(sweep.plan_ids[1]), { status: 'ambiguous', job_id: null, submission_attempted: true, scheduler_state: null });
  await f.manager.end(sweep.study_id, 'end-sweep');
  const before = await f.manager.state(sweep.study_id);
  assert.deepEqual(before.closure_warnings, [
    { plan_id: sweep.plan_ids[0], job_id: '101', status: 'unconfirmed', scheduler_state: 'REQUEUE_HOLD' },
    { plan_id: sweep.plan_ids[1], job_id: '102', status: 'ambiguous', scheduler_state: null },
  ]);
  const result = await f.manager.closeWithWarnings(sweep.study_id, 'close-with-warnings');
  assert.equal(result.status, 'closed-with-warnings');
  assert.equal(result.ended_by_user, true); assert.ok(Number.isFinite(result.ended_at));
  assert.deepEqual(result.closure_warnings, before.closure_warnings);
  await f.restart();
  assert.equal((await f.manager.state(sweep.study_id)).status, result.status);
  assert.deepEqual((await f.manager.state(sweep.study_id)).closure_warnings, result.closure_warnings);
  await assert.rejects(f.manager.start(sweep.study_id, 'submit-sweep', account), /cannot be restarted/);
});

test('Close with warnings never recovers, refreshes, submits or cancels jobs and stops polling after restart', async t => {
  const f = await fixture(t), ending = await ambiguousEnding(f);
  assert.equal(ending.closure_warnings[0].job_id, null);
  const calls = [];
  for (const method of ['recover', 'refresh', 'refreshMany', 'prepare', 'submitPrepared', 'cancelPending'])
    f.transport[method] = async () => { calls.push(method); throw new Error(`Unexpected ${method}`); };
  const closed = await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  assert.equal(closed.status, 'closed-with-warnings');
  f.advance(); await f.manager.tick(); await f.restart(); f.advance(); await f.manager.tick();
  assert.deepEqual(calls, []);
  assert.equal(f.record(ending.plan_ids[0]).status, 'ambiguous');
  assert.equal(await f.manager.ownsPlan(ending.plan_ids[0]), true);
  await assert.rejects(f.manager.end(ending.study_id, 'end-sweep'), /active sweep/);
});

test('Close with warnings requires confirmation, ending status, the selected account and an idle control', async t => {
  const f = await fixture(t), reviewed = await f.create(1);
  await assert.rejects(f.manager.closeWithWarnings(reviewed.study_id, 'close-with-warnings'), /Only an ending/);
  const ending = await ambiguousEnding(f);
  await assert.rejects(f.manager.closeWithWarnings(ending.study_id, 'end-sweep'), /Explicitly confirm/);
  f.setAccount('aerobob');
  await assert.rejects(f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings'), /Select this sweep/);
  assert.equal((await f.manager.state(ending.study_id)).closure_warnings, undefined);
  f.setAccount('aeroalice');
  const held = deferred(), entered = deferred();
  f.transport.recover = async id => { entered.resolve(); await held.promise; return f.transport.state(id); };
  const control = f.manager.end(ending.study_id, 'end-sweep'); await entered.promise;
  try { await assert.rejects(f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings'), /Wait for this sweep/); }
  finally { held.resolve(); await control; }
  f.setConnected(false);
  assert.equal((await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings')).status, 'closed-with-warnings');
});

test('an older unbound ending sweep can be closed locally with its known member IDs', async t => {
  const f = await fixture(t), ending = await ambiguousEnding(f);
  await f.manager.close();
  const file = path.join(f.directory, 'sweeps', `${ending.study_id}.json`);
  const record = JSON.parse(await readFile(file, 'utf8'));
  delete record.fir_account; delete record.slurm_account;
  await writeFile(file, JSON.stringify(record)); await f.restart();
  const snapshot = await f.manager.state(ending.study_id);
  assert.deepEqual(snapshot.plans, []);
  assert.equal(snapshot.closure_warnings[0].plan_id, ending.plan_ids[0]);
  const closed = await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  assert.equal(closed.status, 'closed-with-warnings');
  assert.match(closed.message, /background receipt recovery may continue/);
  assert.doesNotMatch(JSON.parse(await readFile(file, 'utf8')).message, /Background sweep recovery stopped/);
  await f.restart();
  assert.equal((await f.manager.state(ending.study_id)).message, closed.message);
});

test('warning closure uses current account-matched local receipts and preserves its original warnings after resolution', async t => {
  const f = await fixture(t), ending = await ambiguousEnding(f), id = ending.plan_ids[0];
  Object.assign(f.record(id), { status: 'submitted', job_id: '987654321', scheduler_state: 'REQUEUE_HOLD' });
  for (const method of ['recover', 'refresh', 'refreshMany']) f.transport[method] = async () => assert.fail('Local receipts only');
  assert.equal((await f.manager.state(ending.study_id)).closure_warnings[0].job_id, '987654321');
  const closed = await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  assert.equal(closed.closure_warnings[0].job_id, '987654321');
  assert.deepEqual(closed.closure_warning_resolutions, []);
  Object.assign(f.record(id), { scheduler_state: 'COMPLETED', run_status: 'completed' });
  const resolved = await f.manager.state(ending.study_id);
  assert.deepEqual(resolved.closure_warnings, closed.closure_warnings);
  assert.deepEqual(resolved.closure_warning_resolutions, [{ plan_id: id, job_id: '987654321' }]);
  f.setAccount('aerobob');
  assert.equal((await f.manager.state(ending.study_id)).closure_warning_resolutions, undefined);
});

test('repeated and concurrent warning closure preserve the first timestamp and warnings across restart', async t => {
  const f = await fixture(t), ending = await ambiguousEnding(f);
  const [first, concurrent] = await Promise.all([f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings'),
    f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings')]);
  f.advance();
  Object.assign(f.record(ending.plan_ids[0]), { status: 'submitted', job_id: '987654321' });
  const repeated = await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  await f.restart();
  const restored = await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  for (const result of [concurrent, repeated, restored]) {
    assert.equal(result.ended_at, first.ended_at);
    assert.equal(result.updated_at, first.updated_at);
    assert.deepEqual(result.closure_warnings, first.closure_warnings);
  }
});

test('a failed sweep journal save leaves receipts eligible for recovery', async t => {
  const f = await fixture(t), ending = await ambiguousEnding(f), calls = [];
  f.transport.closeSweep = async () => { calls.push('closed'); };
  const file = path.join(f.directory, 'sweeps', `${ending.study_id}.json`), backup = `${file}.backup`;
  await rename(file, backup); await mkdir(file);
  try {
    await assert.rejects(f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings'));
    assert.deepEqual(calls, []);
    assert.equal((await f.manager.state(ending.study_id)).status, 'ending');
    assert.notEqual(f.record(ending.plan_ids[0]).closed_locally, true);
  } finally { await rm(file, { recursive: true }); await rename(backup, file); }
  f.advance(); await f.manager.tick();
  assert.ok(f.events.some(event => event[0] === 'recover'));
});

test('receipt closure follows the durable sweep decision and is replayed after interruption', async t => {
  const f = await fixture(t), ending = await ambiguousEnding(f);
  let calls = 0;
  f.transport.closeSweep = async () => {
    const disk = JSON.parse(await readFile(path.join(f.directory, 'sweeps', `${ending.study_id}.json`), 'utf8'));
    assert.equal(disk.status, 'closed-with-warnings');
    if (++calls === 1) throw new Error('interrupted receipt write');
    f.record(ending.plan_ids[0]).closed_locally = true;
  };
  await assert.rejects(f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings'), /interrupted receipt write/);
  const before = await f.manager.state(ending.study_id);
  await f.restart();
  assert.equal(calls, 2);
  assert.equal(f.record(ending.plan_ids[0]).closed_locally, true);
  assert.equal((await f.manager.state(ending.study_id)).ended_at, before.ended_at);
});

test('a startup receipt replay failure warns without making its valid sweep journal unreadable', async t => {
  const warnings = [], f = await fixture(t, { onWarning: message => warnings.push(message) }), ending = await ambiguousEnding(f);
  await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  const file = path.join(f.directory, 'sweeps', `${ending.study_id}.json`), before = await readFile(file, 'utf8');
  f.transport.closeSweep = async () => { throw new Error('receipt is temporarily unwritable'); };
  await f.restart();
  assert.equal(warnings.length, 1); assert.match(warnings[0], /receipt closure could not be replayed/);
  assert.equal((await f.manager.state(ending.study_id)).status, 'closed-with-warnings');
  assert.equal(await readFile(file, 'utf8'), before);
  assert.equal((await f.create(1)).status, 'reviewed', 'Valid journals must not block new sweeps');
  f.transport.closeSweep = async ids => { for (const id of ids) f.record(id).closed_locally = true; };
  await f.manager.closeWithWarnings(ending.study_id, 'close-with-warnings');
  assert.equal(f.record(ending.plan_ids[0]).closed_locally, true);
});
