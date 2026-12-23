import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { mkdir, open, readFile, readdir, rename, stat, unlink } from 'node:fs/promises';
import { setTimeout as delay } from 'node:timers/promises';
import { isDeepStrictEqual } from 'node:util';
import { InputError } from './validation.mjs';
import { classifySlurmState } from './slurm-state.mjs';
import { validateFirUsername, validateSlurmAccount } from './accounts.mjs';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const MAX_BYTES = 8 * 1024 * 1024;
const UNBOUND_CLOSED_MESSAGE = 'Sweep closed with warnings. Local sweep polling stopped. This older sweep has no bound account; background receipt recovery may continue. Check existing jobs and reconcile submission records by hand.';
const clone = value => JSON.parse(JSON.stringify(value));
const journalWrites = new Map();

function writeJson(file, record, exclusive = false) {
  file = path.resolve(file);
  // Snapshot at enqueue time so a delayed write cannot overwrite newer state.
  const contents = JSON.stringify(record, null, 2) + '\n';
  const next = (journalWrites.get(file) || Promise.resolve()).catch(() => {}).then(async () => {
    const target = exclusive ? file : `${file}.${randomUUID()}.tmp`;
    const handle = await open(target, 'wx', 0o600);
    try {
      try { await handle.writeFile(contents); await handle.sync(); }
      finally { await handle.close(); }
      if (!exclusive) for (let attempt = 1; ; attempt++) {
        try { await rename(target, file); break; }
        catch (error) {
          if (attempt >= 10 || !['EPERM', 'EBUSY', 'EACCES'].includes(error.code)) throw error;
          await delay(20 * attempt);
        }
      }
    } catch (error) {
      if (!exclusive) await unlink(target).catch(() => {});
      throw error;
    }
  });
  journalWrites.set(file, next);
  const cleanup = () => { if (journalWrites.get(file) === next) journalWrites.delete(file); };
  void next.then(cleanup, cleanup);
  return next;
}

function validatePlans(plans) {
  if (!Array.isArray(plans) || plans.length < 1 || plans.length > 100) throw new InputError('Review between 1 and 100 plans for a sweep.');
  const study = plans[0]?.study_id;
  if (typeof study !== 'string' || !UUID.test(study)) throw new InputError('The sweep requires a valid shared study identifier.');
  const ids = new Set();
  for (const plan of plans) {
    if (!plan || typeof plan !== 'object' || Array.isArray(plan) || plan.study_id !== study || !UUID.test(plan.id ?? '') || ids.has(plan.id.toLowerCase())) {
      throw new InputError('Every sweep member must be a distinct reviewed plan in the same study.');
    }
    ids.add(plan.id.toLowerCase());
  }
  if (Buffer.byteLength(JSON.stringify(plans)) > MAX_BYTES / 2) throw new InputError('The reviewed sweep is too large.');
  return study;
}

const boundAccount = record => ({ username: record.fir_account, slurm_account: record.slurm_account });
const sameAccount = (left, right) => left?.username === right?.username && left?.slurm_account === right?.slurm_account;
const closureWarnings = record => record.releases.flatMap(release => {
  if (release.status === 'pending' || release.not_submitted) return [];
  const outcome = record.cancellation_outcomes?.find(item => item.plan_id === release.plan_id);
  if (['terminal', 'not-submitted', 'requested', 'unchanged'].includes(outcome?.status)) return [];
  const progress = release.progress || release.last_status;
  if (progress?.submission_attempted === false || progress?.status === 'rejected' && progress.submission_rejected === true) return [];
  if (progress?.status !== 'ambiguous' && ['success', 'failure'].includes(classifySlurmState(progress?.scheduler_state))) return [];
  const jobId = progress?.job_id || release.job_id;
  return [{ plan_id: release.plan_id, job_id: /^[0-9]+$/.test(jobId ?? '') ? jobId : null,
    status: progress?.status === 'ambiguous' ? 'ambiguous' : outcome?.status || 'unconfirmed',
    scheduler_state: progress?.scheduler_state || null }];
});
function checkedAccount(connection, allowChecking = false) {
  // allowChecking is used only to latch Stop/End. Latching only prevents future
  // submissions, so it is also allowed while the selected account's live session is
  // being checked or re-verified; remote cancellation still needs a verified session.
  const latchable = allowChecking && !connection?.authenticating && typeof connection?.username === 'string' && connection.username &&
    (connection?.status === 'checking' || connection?.error_code === 'session_verification_pending');
  if (connection?.status !== 'connected' && !latchable) throw new InputError('Connect to the sweep\'s Fir account and check the connection before continuing.', 409);
  return { username: validateFirUsername(connection.username), slurm_account: validateSlurmAccount(connection.slurm_account) };
}

function validRecord(record, id) {
  if (![1, 2].includes(record?.schema) || record.study_id !== id || validatePlans(record.plans) !== id ||
      !isDeepStrictEqual(record.plan_ids, record.plans.map(plan => plan.id)) ||
      !Array.isArray(record.releases) || record.releases.length !== record.plans.length ||
      record.releases.some((release, index) => release.plan_id !== record.plan_ids[index] ||
        !['pending', 'attempted', 'submitted'].includes(release.status) ||
        (release.status !== 'pending' ? !Number.isFinite(release.attempted_at) : release.attempted_at !== null)) ||
      (record.schema === 2 && (!Number.isInteger(record.lanes) || record.lanes < 1 || record.lanes > 4 || typeof record.chain_complete !== 'boolean' || record.chain_complete && record.releases.some(r => r.status !== 'submitted'))) ||
      !Number.isSafeInteger(record.stagger_ms) || record.stagger_ms < 0 ||
      (record.stopped_by_user !== undefined && typeof record.stopped_by_user !== 'boolean') ||
      !['reviewed', 'running', 'paused', 'failed', 'completed', 'ending', 'ended', 'closed-with-warnings'].includes(record.status) ||
      (record.status === 'ended' && (record.ended_by_user !== true || !Number.isFinite(record.ended_at))) ||
      (record.status === 'closed-with-warnings' && (record.ended_by_user !== true || !Number.isFinite(record.ended_at) ||
        !Array.isArray(record.closure_warnings) || record.closure_warnings.some(item => !record.plan_ids.includes(item.plan_id) ||
          item.job_id !== null && !/^[0-9]+$/.test(item.job_id ?? '')))) ||
      !Number.isFinite(record.created_at) || !Number.isFinite(record.updated_at) ||
      (record.last_release_at !== null && !Number.isFinite(record.last_release_at))) throw new Error('Invalid sweep journal');
  if (record.fir_account !== undefined || record.slurm_account !== undefined) {
    validateFirUsername(record.fir_account); validateSlurmAccount(record.slurm_account);
  }
  // sbatch acknowledgements are recorded in order, even across parallel lanes.
  let pending = false;
  for (const release of record.releases) {
    if (release.status === 'pending') pending = true;
    else if (pending) throw new Error('Invalid sweep release order');
  }
  const attempted = record.releases.filter(release => release.status !== 'pending');
  if (record.last_release_at !== (attempted.at(-1)?.attempted_at ?? null) ||
      (record.status === 'completed' && record.releases.some(release => release.status !== 'submitted'))) throw new Error('Invalid sweep release history');
}

/** Slurm owns progression. Local polling only reads receipts and scheduler evidence. */
export async function createSweepManager({ dataDirectory, transport, loadPlan, loadPlans, compatible, now = () => Date.now(), onWarning = console.warn }) {
  const directory = path.join(dataDirectory, 'sweeps');
  await mkdir(directory, { recursive: true });
  const records = new Map(), unreadable = new Set(), tasks = new Map(), controls = new Map(), controlVersions = new Map(), closing = new Set();
  let closed = false, maintenance = false, generation = 0, queue = Promise.resolve();
  const fileFor = id => path.join(directory, `${id}.json`);
  const persist = record => {
    record.updated_at = now();
    return writeJson(fileFor(record.study_id), record);
  };
  const serial = operation => {
    const next = queue.then(() => {
      if (closed) throw new InputError('The sweep manager is closed.', 409);
      return operation();
    });
    queue = next.catch(() => {}); return next;
  };
  const get = id => {
    if (id != null && !UUID.test(id)) throw new InputError('Invalid sweep identifier.');
    if (unreadable.has(id)) throw new InputError('The preserved sweep journal is unreadable. Reconcile it before continuing.', 409);
    const record = id ? records.get(id) : [...records.values()].sort((a, b) => b.created_at - a.created_at).at(0);
    if (!record && id) throw new InputError('The reviewed sweep was not found.', 404);
    return record;
  };
  const validateAccount = (record, connection, expected, allowChecking = false) => {
    const selected = checkedAccount(connection, allowChecking);
    if (expected && !sameAccount(selected, expected)) throw new InputError('The Fir account changed. Review the sweep confirmation again.', 409);
    if (record.fir_account && !sameAccount(selected, boundAccount(record))) throw new InputError(`Connect to this sweep's Fir account ${record.fir_account} (${record.slurm_account}).`, 409);
    if (!record.fir_account && record.releases.some(r => r.status !== 'pending')) throw new InputError('This older sweep has no bound Fir account. End it; existing members will never be resubmitted.', 409);
    return selected;
  };
  const requireAccount = async (record, expected) => validateAccount(record, (await transport.state()).connection, expected);
  const revalidate = async record => {
    const plans = loadPlans ? await loadPlans(record.plan_ids) : await Promise.all(record.plan_ids.map(loadPlan));
    if (!isDeepStrictEqual(plans, record.plans)) throw new InputError('A sweep member changed after review. Review a new sweep.', 409);
  };
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const id = entry.name.slice(0, -5);
    if (!entry.isFile() || !entry.name.endsWith('.json') || !UUID.test(id)) continue;
    let record;
    try {
      if ((await stat(fileFor(id))).size > MAX_BYTES) throw new Error('Oversized sweep journal');
      record = JSON.parse(await readFile(fileFor(id), 'utf8'));
      validRecord(record, id);
      if (record.status === 'running' && !record.chain_complete) {
        record.status = 'paused'; record.interrupted = record.schema === 2;
        record.message = record.schema === 2 ? 'Chain submission was interrupted. Check existing receipts, then End this sweep. Unsent cases will not be retried.' :
          'This older sweep is paused. Confirm the unchanged source to submit its remaining cases as Fir dependency chains.';
        await persist(record);
      }
      records.set(id, record);
    } catch { unreadable.add(id); continue; }
    // Replay a durable close if receipt writes were interrupted after the
    // sweep journal committed. This never performs remote recovery.
    if (record.status === 'closed-with-warnings' && record.fir_account && transport.closeSweep) {
      try { await transport.closeSweep(record.plan_ids, boundAccount(record)); }
      catch { onWarning(`Sweep ${id} is closed, but its local receipt closure could not be replayed. Retry Close with warnings or restart the launcher.`); }
    }
  }
  const state = async id => {
    const record = get(id); if (!record) return null;
    const snapshot = clone(record), epoch = generation;
    if (snapshot.status === 'ending') snapshot.closure_warnings = closureWarnings(snapshot);
    snapshot.submitting = tasks.has(record.study_id);
    const selected = (await transport.state()).connection;
    const redact = () => ({ study_id: snapshot.study_id, status: snapshot.status, fir_account: snapshot.fir_account,
      slurm_account: snapshot.slurm_account, chain_complete: snapshot.chain_complete, submitting: snapshot.submitting, lanes: snapshot.lanes || 1, plans: [], releases: [], stagger_ms: snapshot.stagger_ms,
      message: 'Connect to this sweep account to view its cases or cancel pending jobs.', resumable: false });
    if (!snapshot.fir_account && snapshot.releases.some(r => r.status !== 'pending')) return { ...redact(),
      closure_warnings: snapshot.closure_warnings,
      message: snapshot.status === 'closed-with-warnings' ? UNBOUND_CLOSED_MESSAGE :
        'This older sweep has no bound account. Existing jobs cannot be viewed or cancelled here; preserve the journal for account reconciliation.' };
    if (snapshot.fir_account && !sameAccount(selected, boundAccount(snapshot))) return redact();
    for (const release of snapshot.releases) {
      const result = await transport.state(release.plan_id);
      if (result?.submission?.plan_id === release.plan_id && result.submission.fir_account === snapshot.fir_account &&
        (result.submission.slurm_account == null || result.submission.slurm_account === snapshot.slurm_account) && sameAccount(result.connection, boundAccount(snapshot)))
        release.progress = clone(result.submission);
    }
    if (epoch !== generation || snapshot.fir_account && !sameAccount((await transport.state()).connection, boundAccount(snapshot))) return redact();
    if (snapshot.status === 'ending') snapshot.closure_warnings = closureWarnings(snapshot);
    if (snapshot.status === 'closed-with-warnings') snapshot.closure_warning_resolutions = (snapshot.closure_warnings || []).flatMap(warning => {
      const current = snapshot.releases.find(release => release.plan_id === warning.plan_id)?.progress;
      if (!current || !(current.status !== 'ambiguous' && terminal(current) || current.submission_attempted === false || current.status === 'rejected' && current.submission_rejected === true ||
        warning.status === 'ambiguous' && current.status === 'submitted' && /^[0-9]+$/.test(current.job_id ?? ''))) return [];
      return [{ plan_id: warning.plan_id, job_id: current.job_id || null }];
    });
    snapshot.resumable = snapshot.status === 'reviewed' || snapshot.status === 'paused' && snapshot.schema === 1 && !snapshot.interrupted;
    if (snapshot.resumable && snapshot.schema === 1 && snapshot.releases.some(r => r.status !== 'pending' &&
      (r.status !== 'submitted' || !r.progress || !['success', 'progress'].includes(classifySlurmState(r.progress.scheduler_state)) ||
        (classifySlurmState(r.progress.scheduler_state) === 'success' ? r.progress.run_status !== 'completed' || r.progress.preflight_status !== 'passed' :
          !['pending', 'running'].includes(r.progress.run_status) || !['pending', 'passed'].includes(r.progress.preflight_status))))) {
      snapshot.resumable = false; snapshot.resume_reason = 'An earlier case failed or is unconfirmed. Check its status, or End this sweep.';
    }
    if (snapshot.resumable) {
      try { if (compatible) { if (!await compatible(snapshot.plans)) throw new Error('changed'); } else await revalidate(snapshot); }
      catch { snapshot.resumable = false; snapshot.resume_reason = 'The source or inspection changed. Choose the unchanged reviewed source, or End this sweep and review a new one.'; }
    }
    snapshot.lanes ||= 1;
    snapshot.releases.forEach((release, index) => {
      const progress = release.progress || release.last_status;
      const raw = progress?.scheduler_state;
      const previous = snapshot.releases[index - snapshot.lanes];
      const reason = progress?.scheduler_reason;
      // A scheduler reason is direct evidence. Otherwise report a cancelled dependent
      // as an inference only when its predecessor failed and no user stop was requested.
      const dependencyRemoved = (raw === 'FAILED' || /^CANCELLED(?:[+*]+)?(?: by [0-9]+)?(?:[+*]+)?$/.test(raw || '')) &&
        (reason === 'DependencyNeverSatisfied' || !progress?.cancellation_requested && !snapshot.stopped_by_user &&
          previous && ['failed', 'removed by dependency'].includes(previous.case_state));
      release.case_state = dependencyRemoved ? 'removed by dependency' : /^CANCELLED(?:[+*]+)?(?: by [0-9]+)?(?:[+*]+)?$/.test(raw || '') ? 'cancelled' : progress?.run_status === 'completed' ? 'completed' :
        classifySlurmState(raw) === 'failure' || progress?.preflight_status === 'failed' || progress?.run_status === 'failed' ? 'failed' :
          ['RUNNING', 'COMPLETING'].includes(raw) ? 'running' : ['PENDING', 'CONFIGURING'].includes(raw) ? 'pending' :
            release.status === 'pending' || release.not_submitted ? 'not submitted' : 'unconfirmed';
      release.dependency_inferred = !!dependencyRemoved && reason !== 'DependencyNeverSatisfied';
    });
    snapshot.cases_done = snapshot.releases.filter(r => ['completed', 'failed', 'cancelled', 'removed by dependency'].includes(r.case_state)).length;
    return snapshot;
  };
  const terminal = submission => ['success', 'failure'].includes(classifySlurmState(submission?.scheduler_state));
  const reconcileRecord = async (record, { refresh = true } = {}) => {
    await requireAccount(record);
    const candidates = [];
    const remember = (release, current) => {
      if (!sameAccount(current?.connection, boundAccount(record)) || current.submission?.fir_account !== record.fir_account || current.submission?.plan_id !== release.plan_id) return false;
      const submission = current.submission;
      if (submission.status === 'submitted' && /^[0-9]+$/.test(submission.job_id ?? '')) {
        release.status = 'submitted'; release.job_id = submission.job_id;
      }
      release.not_submitted = submission.submission_attempted === false || submission.status === 'rejected' && submission.submission_rejected === true;
      release.last_status = clone(submission); release.last_checked_at = now(); delete release.status_error;
      return true;
    };
    for (const release of record.releases.filter(r => r.status !== 'pending')) {
      try {
        let current = await transport.state(release.plan_id);
        if (current.submission?.status === 'ambiguous' && current.submission.submission_attempted !== false && transport.recover) current = await transport.recover(release.plan_id);
        if (remember(release, current) && release.status === 'submitted' && !terminal(release.last_status) && refresh) candidates.push(release);
      } catch { release.status_error = 'Could not refresh this case. Last recorded evidence is shown.'; }
    }
    if (candidates.length) {
      if (transport.refreshMany) {
        try {
          const results = await transport.refreshMany(candidates.map(r => r.plan_id), boundAccount(record));
          candidates.forEach((release, index) => { if (!remember(release, results[index])) throw new Error('Batch account changed'); });
        } catch { candidates.forEach(release => { release.status_error = 'Could not refresh this case. Last recorded evidence is shown.'; }); }
      } else for (const release of candidates) {
        try { remember(release, await transport.refresh(release.plan_id, boundAccount(record))); }
        catch { release.status_error = 'Could not refresh this case. Last recorded evidence is shown.'; }
      }
    }
    if (record.chain_complete && record.status === 'running') {
      const snapshot = await state(record.study_id);
      if (snapshot.releases.every(r => ['completed', 'failed', 'cancelled', 'removed by dependency'].includes(r.case_state))) {
        record.status = snapshot.releases.every(r => r.case_state === 'completed') ? 'completed' : 'failed';
        record.message = record.status === 'completed' ? 'All cases completed on Fir.' : 'Sweep finished with failed, cancelled or dependency-removed cases. Review each case below.';
      }
    }
    await persist(record);
  };
  const perform = async (record, epoch) => {
    const run = async control => {
      const acknowledged = new Set();
      const halted = () => closed || record.status !== 'running' || record.stopped_by_user || epoch !== generation;
      const checkHalted = () => { if (halted()) throw new Error('Chain submission stopped. Recover existing receipts, then End this sweep.'); };
      // No sbatch call is made until every remaining package has transferred and
      // passed verification, including its own preflight scripts and manifest.
      for (const [index, plan] of record.plans.entries()) {
        if (record.releases[index].status !== 'pending') continue;
        if (halted()) throw new Error('Submission stopped before the next transfer.');
        await requireAccount(record);
        checkHalted();
        const result = await control.prepare(plan, boundAccount(record));
        checkHalted();
        if (result.submission?.status !== 'prepared' || result.submission.plan_id !== plan.id || result.submission.fir_account !== record.fir_account)
          throw new Error('A case transfer or verification failed. No new cases were submitted. End this sweep and review a new one.');
      }
      checkHalted();
      record.message = 'All packages transferred. Submitting the Fir dependency chains.'; await persist(record);
      for (let index = 0; index < record.plans.length; index++) {
        const release = record.releases[index];
        if (release.status !== 'pending') continue;
        if (halted()) throw new Error('Chain submission stopped. Recover existing receipts, then End this sweep.');
        await requireAccount(record);
        checkHalted();
        const previous = record.releases[index - record.lanes];
        if (previous && (previous.status !== 'submitted' || !/^[0-9]+$/.test(previous.job_id ?? ''))) throw new Error('The preceding lane job is unconfirmed. No dependent was submitted.');
        const previousState = classifySlurmState(previous?.last_status?.scheduler_state);
        const completed = previousState === 'success' && previous.last_status.run_status === 'completed' && previous.last_status.preflight_status === 'passed';
        if (previous && !acknowledged.has(previous.plan_id) && !completed && previousState !== 'progress') throw new Error('The preceding lane job failed or is unconfirmed. No dependent was submitted.');
        const options = { dependency: previous && !completed ? previous.job_id : null, begin_seconds: previous ? 0 : Math.ceil((index % record.lanes) * record.stagger_ms / 1000), kill_invalid: true };
        release.status = 'attempted'; release.attempted_at = now(); release.scheduler_options = options; record.last_release_at = release.attempted_at;
        await persist(record); // No attempted member is ever submitted a second time.
        if (halted()) throw new Error('Submission intent was recorded before the sweep stopped. Check receipts before ending it.');
        const result = await control.submitPrepared(record.plans[index], boundAccount(record), options, checkHalted);
        if (result.submission?.status !== 'submitted' || result.submission.plan_id !== release.plan_id || result.submission.fir_account !== record.fir_account || !/^[0-9]+$/.test(result.submission.job_id ?? ''))
          throw new Error(result.submission?.submission_attempted === false ? result.submission.message || 'Submission did not start. End this sweep and review a new one.' : 'A chain submission is unconfirmed. Recover its receipt, then End this sweep. Unsent cases will not be retried.');
        release.status = 'submitted'; release.job_id = result.submission.job_id;
        acknowledged.add(release.plan_id);
        await persist(record);
      }
      checkHalted();
      record.chain_complete = true;
      record.message = 'All cases submitted. This sweep continues on Fir when you close the launcher.';
      await persist(record);
    };
    try {
      if (transport.withLease) await transport.withLease(boundAccount(record), run);
      else await run(transport);
    } catch (error) {
      if (['ending', 'ended'].includes(record.status)) return;
      record.status = 'paused'; record.interrupted = true;
      record.message = error.message || 'Chain submission was interrupted. Check receipts, then End this sweep.';
      await persist(record);
    }
  };
  const cancel = async record => {
    delete record.cancellation_error;
    try { await reconcileRecord(record, { refresh: false }); }
    catch { record.cancellation_error = 'Some receipts could not be checked. Per-case outcomes retain the known job IDs.'; }
    const outcomes = [];
    for (const release of record.releases) {
      let status;
      if (release.status === 'pending' || release.not_submitted) status = 'not-submitted';
      else if (terminal(release.last_status)) status = 'terminal';
      else if (release.status !== 'submitted' || !release.job_id) status = 'unconfirmed';
      else {
        try {
          await requireAccount(record);
          const result = await transport.cancelPending(release.plan_id, boundAccount(record));
          status = result?.status || 'requested';
          // A successful scancel request alone does not prove the job left PENDING.
          const current = await transport.state(release.plan_id);
          const confirmed = typeof result?.cancellation_confirmed === 'boolean' ? result.cancellation_confirmed :
            sameAccount(current?.connection, boundAccount(record)) && current.submission?.fir_account === record.fir_account &&
            current.submission?.job_id === release.job_id && (terminal(current.submission) || ['RUNNING', 'COMPLETING'].includes(current.submission.scheduler_state));
          if (!confirmed) status = 'unconfirmed';
        } catch { status = 'error'; }
      }
      outcomes.push({ plan_id: release.plan_id, job_id: release.job_id || null, status });
    }
    record.cancellation_outcomes = outcomes;
    return outcomes;
  };
  // Latch outside the manager queue: cancellation of another sweep may be
  // waiting for this sweep's lease. Its wait must never delay this latch.
  const controlSweep = async (id, confirmation, action) => {
    const ending = action === 'end';
    if (confirmation !== (ending ? 'end-sweep' : 'stop-releasing')) throw new InputError(ending ? 'Confirm end-sweep before ending this sweep.' : 'Confirm stop-releasing before cancelling pending jobs.');
    if (closed) throw new InputError('The sweep manager is closed.', 409);
    if (maintenance) throw new InputError('Installation maintenance is active.', 409);
    const record = get(id);
    if (!record) throw new InputError('The reviewed sweep was not found.', 404);
    if (closing.has(id)) throw new InputError('This sweep is being closed with warnings.', 409);
    if (ending && record.status === 'ended') return state(id);
    if (!['reviewed', 'running', 'paused', 'failed', 'ending'].includes(record.status)) throw new InputError('Choose an active sweep to stop or end.', 409);
    if (record.fir_account || !ending) {
      // The transport's synchronous snapshot permits only this bound account's
      // owned-master liveness probe, never an in-progress sign-in.
      const connection = transport.connectionState ? transport.connectionState() : (await transport.state()).connection;
      validateAccount(record, connection, undefined, !!record.fir_account);
    }
    if (maintenance) throw new InputError('Installation maintenance is active.', 409);
    if (closing.has(id) || record.status === 'closed-with-warnings') throw new InputError('This sweep is being closed with warnings.', 409);
    controlVersions.set(id, (controlVersions.get(id) || 0) + 1);
    record.stopped_by_user = true; record.interrupted = true;
    record.status = 'ending'; record.message = `${ending ? 'End' : 'Stop'} requested. Checking exact pending job IDs; running jobs continue.`;
    const prior = controls.get(id);
    const task = (async () => {
      await persist(record);
      if (prior) await prior;
      await tasks.get(id);
      if (record.fir_account) {
        if (transport.waitForIdle) await transport.waitForIdle();
        await cancel(record);
      }
      const incomplete = record.cancellation_outcomes?.some(r => ['error', 'unconfirmed'].includes(r.status)) ||
        !record.fir_account && record.releases.some(r => r.status !== 'pending');
      if (incomplete) {
        record.status = 'ending';
        record.message = 'Ending \u2014 cancellation incomplete. Some cancellations or receipts remain unconfirmed. Retry cancel, Stop or End to check and cancel again. Running jobs continue.';
      } else if (ending) {
        if (record.fir_account && transport.closeSweep) await transport.closeSweep(record.plan_ids, boundAccount(record));
        Object.assign(record, { status: 'ended', ended_by_user: true, ended_at: now(),
          message: 'Sweep ended. Unsent cases will not be submitted. Pending cancellations are confirmed; running jobs continue.' });
      } else if (record.status !== 'ended') {
        record.status = 'paused';
        record.message = 'Sweep stopped. Pending cancellations are confirmed; running jobs continue. End this sweep to close its journal.';
      }
      await persist(record); return state(id);
    })();
    controls.set(id, task);
    try { return await task; } finally { if (controls.get(id) === task) controls.delete(id); }
  };
  const api = {
    create: (supplied, { stagger_ms = 0, lanes = 1 } = {}) => serial(async () => {
      if (maintenance) throw new InputError('Installation maintenance is active.', 409);
      const plans = clone(supplied), study = validatePlans(plans);
      if (!Number.isInteger(lanes) || lanes < 1 || lanes > 4) throw new InputError('Choose 1 to 4 parallel lanes.');
      if (!Number.isSafeInteger(stagger_ms) || stagger_ms < 0 || stagger_ms > 86400000) throw new InputError('Choose a lane stagger between 0 and 1440 minutes.');
      if (unreadable.size) throw new InputError('A preserved sweep journal is unreadable. Reconcile it before continuing.', 409);
      if (records.has(study)) throw new InputError('This study already has a preserved sweep. Review its existing journal.', 409);
      if ([...records.values()].some(r => r.plan_ids.some(id => plans.some(p => p.id === id)))) throw new InputError('A reviewed plan already belongs to a sweep.', 409);
      const record = { schema: 2, study_id: study, status: 'reviewed', lanes, stagger_ms, chain_complete: false,
        created_at: now(), updated_at: now(), last_release_at: null, plans, plan_ids: plans.map(p => p.id),
        message: 'Reviewed locally. Confirm submission to transfer all packages and submit Fir dependency chains.',
        releases: plans.map(plan => ({ plan_id: plan.id, status: 'pending', attempted_at: null })) };
      await writeJson(fileFor(study), record, true); records.set(study, record);
      return state(study);
    }),
    state,
    list: async () => Promise.all([...records.keys()].map(state)),
    ownsPlan: async id => [...records.values()].some(r => r.plan_ids.includes(id)),
    anyRunning: async () => [...records.values()].some(r => r.status === 'running'),
    start: (id, confirmation, expected) => serial(async () => {
      if (maintenance) throw new InputError('Installation maintenance is active.', 409);
      if (confirmation !== 'submit-sweep') throw new InputError('Confirm submit-sweep before transfer or submission.');
      const record = get(id);
      if (!record || !['reviewed', 'paused'].includes(record.status) || record.interrupted || record.schema === 2 && record.releases.some(r => r.status !== 'pending'))
        throw new InputError('This sweep cannot be restarted. Check existing receipts, then End it and review a new sweep.', 409);
      if (tasks.has(id)) throw new InputError('This sweep is already being submitted.', 409);
      if (unreadable.size) throw new InputError('A preserved sweep journal is unreadable. Reconcile it before continuing.', 409);
      const epoch = generation;
      const controlVersion = controlVersions.get(id);
      const selected = await requireAccount(record, expected);
      await revalidate(record); await requireAccount(record, selected);
      if (epoch !== generation) throw new InputError('The Fir session changed during confirmation.', 409);
      if (controlVersion !== controlVersions.get(id)) throw new InputError('The sweep was stopped during confirmation.', 409);
      if (tasks.size || (await transport.state()).busy) throw new InputError('Wait for the current Fir transfer or connection check.', 409);
      if (record.schema === 1 && record.releases.some(r => r.status !== 'pending')) {
        const checkedSince = now();
        await reconcileRecord(record);
        if (record.releases.filter(r => r.status !== 'pending').some(r => {
          const s = r.last_status, checked = Date.parse(s?.run_checked_at), kind = classifySlurmState(s?.scheduler_state);
          return r.status !== 'submitted' || r.status_error || !Number.isFinite(r.last_checked_at) || r.last_checked_at < checkedSince || !s || !['success', 'progress'].includes(kind) ||
            (kind !== 'success' && (!Number.isFinite(checked) || checked > now() + 5000 || now() - checked > 120000)) ||
            (kind === 'success' ? s.run_status !== 'completed' || s.preflight_status !== 'passed' : !['pending', 'running'].includes(s.run_status) || !['pending', 'passed'].includes(s.preflight_status));
        })) throw new InputError('An earlier case failed or is unconfirmed. End this sweep; it will not be resubmitted.', 409);
      }
      record.schema = 2; record.lanes ||= 1; record.chain_complete = false;
      if (controlVersion !== controlVersions.get(id)) throw new InputError('The sweep was stopped during confirmation.', 409);
      record.fir_account = selected.username; record.slurm_account = selected.slurm_account;
      record.status = 'running'; record.stopped_by_user = false;
      record.message = 'Transferring all case packages before submitting any new jobs.';
      await persist(record);
      if (record.stopped_by_user) return state(id);
      const task = perform(record, epoch).finally(() => tasks.delete(id));
      tasks.set(id, task); void task.catch(() => {});
      return state(id);
    }),
    stop: (id, confirmation) => controlSweep(id, confirmation, 'stop'),
    end: (id, confirmation) => controlSweep(id, confirmation, 'end'),
    closeWithWarnings: (id, confirmation) => serial(async () => {
      if (maintenance) throw new InputError('Installation maintenance is active.', 409);
      if (confirmation !== 'close-with-warnings') throw new InputError('Explicitly confirm close-with-warnings.');
      const record = get(id);
      if (!record || !['ending', 'closed-with-warnings'].includes(record.status)) throw new InputError('Only an ending sweep can be closed with warnings.', 409);
      if (tasks.has(id) || controls.has(id)) throw new InputError('Wait for this sweep submission or cancellation to finish.', 409);
      const selected = (await transport.state()).connection;
      if (record.fir_account && !sameAccount(selected, boundAccount(record))) throw new InputError('Select this sweep\'s Fir account before closing with warnings.', 409);
      if (record.status === 'closed-with-warnings') {
        if (record.fir_account && transport.closeSweep) await transport.closeSweep(record.plan_ids, boundAccount(record));
        return state(id);
      }
      if (controls.has(id) || maintenance) throw new InputError('Wait for this sweep cancellation or maintenance to finish.', 409);
      if (record.status !== 'ending') throw new InputError('Only an ending sweep can be closed with warnings.', 409);
      // Local journals only: preserve receipt status and source duplicate guards.
      closing.add(id);
      try {
        const snapshot = await state(id);
        if (!Array.isArray(snapshot.closure_warnings)) throw new InputError('The Fir account changed. Review the sweep again.', 409);
        const next = { ...record, status: 'closed-with-warnings', stopped_by_user: true, interrupted: true,
          ended_by_user: true, ended_at: now(), closure_warnings: snapshot.closure_warnings,
          message: record.fir_account ? 'Sweep closed with warnings. Background sweep recovery stopped. Check unresolved members on Fir by hand; ambiguous sources remain blocked until reconciled.' : UNBOUND_CLOSED_MESSAGE };
        await persist(next); Object.assign(record, next);
        if (record.fir_account && transport.closeSweep) await transport.closeSweep(record.plan_ids, boundAccount(record));
      }
      finally { closing.delete(id); }
      return state(id);
    }),
    tick: () => serial(async () => {
      if (maintenance) throw new InputError('Installation maintenance is active.', 409);
      if (tasks.size || controls.size || (await transport.state()).busy) return;
      const selected = (await transport.state()).connection;
      if (selected?.status !== 'connected') return;
      for (const record of records.values()) {
        if (!sameAccount(boundAccount(record), selected) || tasks.has(record.study_id) || record.status === 'reviewed' || ['completed', 'ended', 'closed-with-warnings'].includes(record.status)) continue;
        if (Number.isFinite(record.last_poll_at) && now() - record.last_poll_at < 60000) continue;
        record.last_poll_at = now();
        try { await reconcileRecord(record); } catch { /* Retain the last evidence and its timestamp; never submit on a poll. */ }
      }
    }),
    pauseForSessionChange: async () => { generation++; }, // Submitted chains continue independently.
    beginMaintenance: async () => {
      // Only local submission/cancellation work blocks installation. Saved
      // running or ending journals resume reconciliation after the update.
      const activeError = () => Object.assign(new InputError('Wait for the current sweep transfer, submission or cancellation to finish, then retry installing. Submitted jobs continue on Fir; cancellation warnings are preserved.', 409), { code: 'install_sweep_active' });
      if (tasks.size || controls.size || closing.size) throw activeError();
      maintenance = true;
      return serial(() => {
        if (unreadable.size) { maintenance = false; throw Object.assign(new InputError('A preserved sweep journal is uncertain.', 409), { code: 'install_sweep_uncertain' }); }
        if (tasks.size || controls.size) { maintenance = false; throw activeError(); }
        return { ready: true };
      });
    },
    cancelMaintenance: () => { maintenance = false; },
    close: async () => { closed = true; generation++; await queue; await Promise.allSettled(controls.values()); },
  };
  return api;
}
