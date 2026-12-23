import path from 'node:path';
import os from 'node:os';
import { mkdir, readFile, writeFile, rename, readdir, stat, unlink, rmdir } from 'node:fs/promises';
import { spawnLauncherProcess } from './child-process.mjs';
import { createReadStream } from 'node:fs';
import { createHash, randomUUID } from 'node:crypto';
import { isDeepStrictEqual } from 'node:util';
import { InputError, validateRunName, MAX_CASE_BYTES, caseMetadata, sameVersion, samePath, validateCasePath, validateMeshWalltime } from './validation.mjs';
import { parseInspectionLog, validateSimulatedDomain, validateFlowSolver } from './parser.mjs';
import { validateClaReport } from './cla-report.mjs';
import { generateSweepPlans, normalizeParameters } from './parameter-plan.mjs';
import { localInspectionPolicy, normalizeDeferredRequest, validateRunPlan, validateCutoffCells, validateNodes, defaultNodes, billedCoreHours, billingWarnings, slurmTimeLimit } from './run-policy.mjs';

export const DEFAULT_CANONICAL_PATH = 'C:\\Users\\CFDUSER\\Documents\\Fir-Aero\\Cases\\UC27 Full Car - Fresh Start.sim';
const MAX_PLAN_BYTES = 32 * 1024;

export const UNCONFIRMED_PREVIEW_STOP = "Couldn't confirm the preview stopped. Sign out of Windows or restart the computer before previewing again.";

// This promise settles only after host exit (or failure to spawn). The host owns
// a non-inherited KILL_ON_JOB_CLOSE handle and watches this stdin pipe on a thread.
export function runInspection({ appDirectory, casePath, outputDirectory, signal, onStopping = () => {} }, {
  timeoutMs = 30 * 60 * 1000, stopGraceMs = 60_000, spawnProcess, clock = globalThis,
} = {}) {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted();
    const child = spawnLauncherProcess('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', path.join(appDirectory, 'inspect.ps1'),
      '-CasePath', casePath, '-OutputDirectory', outputDirectory], { shell: false, windowsHide: true, stdio: ['pipe', 'ignore', 'ignore'] }, spawnProcess);
    let reason = null, settled = false, grace;
    const cleanup = () => {
      clock.clearTimeout(timeout); clock.clearTimeout(grace);
      signal?.removeEventListener('abort', cancel);
      child.stdin?.end();
    };
    const finish = (error, code) => {
      if (settled) return;
      settled = true; cleanup();
      if (error) reject(error); else resolve(code);
    };
    const stop = requested => {
      if (settled || reason) return;
      reason = requested;
      onStopping(false, requested);
      // EOF is the stop request. The watcher exits even while PowerShell's main
      // thread is blocked. No PID signalling, lifetime files or stop receipts.
      child.stdin.end();
      grace = clock.setTimeout(() => onStopping(true, requested), stopGraceMs);
      grace.unref?.();
    };
    const cancel = () => stop('cancelled');
    const timeout = clock.setTimeout(() => stop('timeout'), timeoutMs);
    timeout.unref?.();
    signal?.addEventListener('abort', cancel, { once: true });
    if (signal?.aborted) cancel();
    child.stdin.on('error', () => {}); // EPIPE races with normal host exit.
    child.once('error', error => { if (!child.pid) finish(error); else stop('cancelled'); });
    const exited = code => queueMicrotask(() => {
      if (reason === 'cancelled') finish(Object.assign(new Error('Preview cancelled.'), { name: 'AbortError' }));
      else if (reason === 'timeout') finish(new Error('The inspection timed out; its owned job was stopped.'));
      else finish(null, code);
    });
    // A close event also covers a failed spawn; neither a timer nor a request
    // releases the block while a successfully spawned host is still alive.
    child.once('exit', exited);
    child.once('close', exited);
  });
}

async function boundedRead(file, limit) {
  const info = await stat(file);
  if (!info.isFile() || info.size > limit) throw new Error('Invalid report size');
  return readFile(file, 'utf8');
}

async function sourceHash(filePath) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(filePath)) hash.update(chunk);
  return hash.digest('hex');
}

// A draft reviewed by an older launcher holds its domain record as read then (a failed read recorded as "half"). Compare
// it in today's form, so such a draft still submits and its plan.json carries the record as undetermined (fir-package
// validates it again); every other field must still match exactly.
export function normalizedLocalInspection(local) {
  if (!local || typeof local !== 'object' || !Object.hasOwn(local, 'simulated_domain')) return local;
  const domain = validateSimulatedDomain(local.simulated_domain);
  return Object.fromEntries(Object.entries(local).flatMap(([key, value]) => key !== 'simulated_domain' ? [[key, value]] : domain ? [[key, domain]] : []));
}

// A draft (or sweep member) reviewed by a launcher without the flow solver read has no flow_solver record; it submits as
// reviewed, with the node count it recorded, so today's flow solver read is left out of that one comparison.
function comparableInspection(current, local) {
  if (!current || !local || typeof local !== 'object' || Object.hasOwn(local, 'flow_solver')) return current;
  const { flow_solver: _flowSolver, ...rest } = current;
  return rest;
}

function reviewInspection(inspection, request, sourceSha) {
  if (inspection?.status !== 'complete' || inspection.source_sha256 !== sourceSha) return null;
  const rows = inspection.sections?.find(section => section.name === 'Mesh')?.rows || [];
  const operations = rows.filter(row => row.label === 'Operation').map(row => row.value);
  // Carried to the job's plan.json for the live whole-car ClA factor; absent for older reports. Re-validated so a report
  // saved by an older launcher (a failed read recorded as "half") is read as undetermined here and in node sizing.
  const domain = validateSimulatedDomain(inspection.simulated_domain);
  // The saved Full Car CLA report and its reference area (absent from older reports): the live whole-car ClA source.
  const cla = validateClaReport(inspection.cla_report);
  // Coupled or segregated flow solver (absent from older reports): information shown in the review only.
  const flow = validateFlowSolver(inspection.flow_solver);
  const evidence = { report_id: inspection.report_id, source_sha256: sourceSha, inspected_at: inspection.inspected_at,
    saved_state: inspection.saved_state, summary: inspection.summary,
    ...(domain ? { simulated_domain: domain } : {}),
    ...(cla ? { cla_report: cla } : {}),
    ...(flow ? { flow_solver: flow } : {}),
    mesh_operations: [], retained_geometry_operations: [], skipped_empty_operations: [], unresolved_operations: [] };
  // Ambiguous/oversize inventories remain visible as a limitation; they never become a remote allowlist.
  evidence.operations_complete = operations.length <= 100 && new Set(operations).size === operations.length &&
    operations.every(name => typeof name === 'string' && name.length > 0 && name.length <= 128 && !/[\x00-\x1f\x7f]/.test(name));
  if (evidence.operations_complete) for (const name of operations) {
    const flag = suffix => {
      const found = rows.filter(row => row.label === name + suffix);
      return found.length === 1 && ['true', 'false'].includes(found[0].value) ? found[0].value === 'true' : null;
    };
    const empty = flag('.empty input'), dirty = flag('.dirty'), volume = flag('.volume mesher');
    if (request.mode === 'solve') evidence.retained_geometry_operations.push(name);
    else if (empty === true) evidence.skipped_empty_operations.push(name);
    else if (empty !== false) evidence.unresolved_operations.push(name);
    else if (dirty === true || volume === true) evidence.mesh_operations.push(name);
    else if (dirty === false && volume === false) evidence.retained_geometry_operations.push(name);
    else evidence.unresolved_operations.push(name);
  }
  evidence.run_policy = localInspectionPolicy(request, evidence, sourceSha);
  return evidence;
}

export async function createInspector(options = {}) {
  const appDirectory = options.appDirectory;
  const dataDirectory = options.dataDirectory || process.env.AERO_DESKTOP_DATA ||
    path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'FirAeroInspector');
  const configFile = path.join(dataDirectory, 'config.json');
  const runner = options.runner || runInspection;
  const hashSource = options.sourceHasher ?? sourceHash;
  if (typeof hashSource !== 'function') throw new TypeError('The source hasher must be a function.');
  const machine = options.machine || os.hostname();
  await mkdir(dataDirectory, { recursive: true });
  let config = { canonical_path: options.canonicalPath || DEFAULT_CANONICAL_PATH, selected_path: null };
  try {
    const saved = JSON.parse(await boundedRead(configFile, 8192));
    if (typeof saved.canonical_path === 'string') config.canonical_path = validateCasePath(saved.canonical_path);
    if (typeof saved.selected_path === 'string') config.selected_path = validateCasePath(saved.selected_path);
    if (Array.isArray(saved.recent_reports)) config.recent_reports = saved.recent_reports.filter(r => /^[a-f0-9-]{36}$/.test(r?.report_id)).slice(-32);
    if (/^[a-f0-9-]{36}$/.test(saved.report_id ?? '')) config.report_id = saved.report_id;
    if (typeof saved.inspected_at === 'string' && Number.isFinite(Date.parse(saved.inspected_at))) config.inspected_at = saved.inspected_at;
  } catch { /* A missing or invalid config starts with safe defaults. */ }
  let selected = null;
  let inspection = null;
  let running = false;
  let activeInspection = null;
  let closing = false;
  let confirmationProof = null;
  const newSweepPlans = new Map();
  let queue = Promise.resolve();
  const serial = operation => {
    const result = queue.then(operation);
    queue = result.catch(() => {});
    return result;
  };
  const stopping = (run, delayed = false, reason = 'cancelled') => {
    if (activeInspection !== run) return;
    run.cancelled = true;
    run.stopReason ||= reason;
    inspection = { ...inspection, status: 'stopping',
      message: `Stopping preview…${delayed ? ' ' + UNCONFIRMED_PREVIEW_STOP : ''}` };
    delete inspection.source_version; // File changes must not overwrite the stopping state.
  };
  const cancelled = run => {
    if (activeInspection !== run) return;
    running = false; activeInspection = null;
    const timedOut = run.stopReason === 'timeout';
    inspection = { status: timedOut ? 'timed_out' : 'cancelled', message: `${timedOut ? 'Preview timed out' : 'Preview cancelled'}. You can review and submit without it; Fir checks the file before meshing.`,
      sections: [], summary: { iteration: 'unknown', initialized: 'unknown', cells: 'unknown' },
      source_sha256: null, inspected_at: null, source_path: selected?.path };
  };
  const save = async () => {
    const temporary = path.join(dataDirectory, `config-${randomUUID()}.tmp`);
    await writeFile(temporary, JSON.stringify(config, null, 2), { encoding: 'utf8', flag: 'wx' });
    await rename(temporary, configFile);
  };
  const loadReport = async (source, outputDirectory) => {
    const result = JSON.parse(await boundedRead(path.join(outputDirectory, 'result.json'), 1024 ** 2));
    // PowerShell preserves 100 ns timestamp precision; Node's Date rounds to ms.
    // This tolerance applies only to the report, never to selection staleness.
    const storedSourceMatches = samePath(source.path, result.source?.path) && source.size_bytes === result.source?.size_bytes &&
      Math.abs(Date.parse(source.modified_at) - Date.parse(result.source?.modified_at)) <= 1;
    if (result.ok !== true || result.log_file !== 'inspection.log' || !storedSourceMatches ||
        !/^[a-f0-9]{64}$/i.test(result.source?.sha256 ?? '')) throw new Error('Invalid source report');
    const sha256 = await hashSource(source.path);
    const afterHash = await caseMetadata(source.path);
    if (sha256 !== result.source.sha256.toLowerCase() || !sameVersion(source, afterHash)) throw new Error('Source report is stale');
    const parsed = parseInspectionLog(await boundedRead(path.join(outputDirectory, 'inspection.log'), 8 * 1024 ** 2));
    return { ...parsed, source_sha256: result.source.sha256.toLowerCase(), star_build: result.star_build,
      saved_state: parsed.saved_state ? { ...parsed.saved_state, source_sha256: result.source.sha256.toLowerCase(),
        star_build: result.star_build, helper_sha256: result.state_helper_sha256 } : null,
      ...(typeof result.inspected_at === 'string' && Number.isFinite(Date.parse(result.inspected_at)) ? { inspected_at: result.inspected_at } : {}),
      ...(/^[a-f0-9]{64}$/i.test(result.inspector_sha256 ?? '') ? { inspector_sha256: result.inspector_sha256.toLowerCase() } : {}) };
  };
  const rememberInspection = () => {
    if (inspection?.status !== 'complete') return;
    config.recent_reports = [...(config.recent_reports || []).filter(r => r.report_id !== inspection.report_id),
      { report_id: inspection.report_id, inspected_at: inspection.inspected_at }].slice(-32);
  };
  const restoreInspection = async source => {
    const preserved = [];
    // A paused legacy sweep may outlive the recent-source list. Keep its exact
    // report available without weakening the report-ID or source-hash contract.
    try {
      for (const file of await readdir(path.join(dataDirectory, 'sweeps'))) {
        if (!/^[a-f0-9-]{36}\.json$/i.test(file)) continue;
        try {
          const sweep = JSON.parse(await boundedRead(path.join(dataDirectory, 'sweeps', file), 8 * 1024 ** 2));
          if (sweep.schema !== 1 || !['paused', 'running'].includes(sweep.status)) continue;
          const plan = sweep.plans?.find(p => sameVersion(p.source, source) && /^[a-f0-9-]{36}$/.test(p.report_id));
          if (plan) preserved.push({ report_id: plan.report_id, inspected_at: plan.local_inspection?.inspected_at });
        } catch { /* Invalid journals cannot authorize an inspection. */ }
      }
    } catch { /* No legacy sweep directory. */ }
    for (const saved of [...preserved, ...(config.recent_reports || []).toReversed()]) {
      try {
        const result = await loadReport(source, path.join(dataDirectory, 'reports', saved.report_id));
        inspection = { status: 'complete', message: 'Saved simulation state read.', ...result,
          inspected_at: result.inspected_at || saved.inspected_at, report_id: saved.report_id,
          source_path: source.path, source_version: source };
        config.report_id = saved.report_id; config.inspected_at = inspection.inspected_at;
        return;
      } catch { /* A changed hash or version cannot restore an old inspection. */ }
    }
  };
  const refresh = async () => {
    if (!config.selected_path) { selected = null; return; }
    let latest = null;
    try { latest = await caseMetadata(config.selected_path); } catch { /* Unavailable is an explicit stale state. */ }
    if (confirmationProof && !sameVersion(confirmationProof.source, latest)) confirmationProof = null;
    const hasRead = Boolean(inspection?.source_version) || inspection?.status === 'stale';
    if (hasRead && ((selected && !sameVersion(selected, latest)) || (inspection?.source_version &&
        (!latest || !sameVersion(inspection.source_version, latest))))) {
      inspection = { status: 'stale', message: 'The selected file changed or became unavailable. Inspect it again to read its saved state.',
        sections: [], summary: { iteration: 'unknown', initialized: 'unknown', cells: 'unknown' },
        source_sha256: null, inspected_at: null, source_path: config.selected_path };
    }
    selected = latest;
  };
  const candidates = async () => {
    const roots = options.candidateRoots || [path.dirname(config.canonical_path), path.join(os.homedir(), 'Desktop')];
    const files = [];
    for (const root of roots) {
      let entries;
      try { entries = await readdir(root, { withFileTypes: true }); } catch { continue; }
      for (const entry of entries.slice(0, 1000)) {
        if (!entry.isFile() || !/\.sim$/i.test(entry.name)) continue;
        try {
          const metadata = await caseMetadata(path.join(root, entry.name));
          if (!files.some(file => samePath(file.path, metadata.path))) files.push(metadata);
        } catch { /* Discovery excludes unsupported and unavailable paths. */ }
      }
    }
    if (selected && !files.some(file => samePath(file.path, selected.path))) files.push(selected);
    return files.sort((a, b) => b.modified_at.localeCompare(a.modified_at));
  };
  const snapshot = async ({ summary = false } = {}) => {
    await refresh();
    const publicInspection = inspection ? { ...inspection } : null;
    if (publicInspection) delete publicInspection.source_version;
    if (summary && publicInspection) { delete publicInspection.sections; publicInspection.sections_omitted = true; }
    return { app: 'aero-desktop-inspector', machine, canonical_path: config.canonical_path,
      files: await candidates(), selected, running, inspection: publicInspection };
  };
  try { selected = await caseMetadata(config.selected_path || config.canonical_path); config.selected_path = selected.path; }
  catch { config.selected_path = null; }
  if (selected && config.report_id) {
    try {
      const result = await loadReport(selected, path.join(dataDirectory, 'reports', config.report_id));
      inspection = { status: 'complete', message: 'Saved simulation state read.',
        ...result, inspected_at: result.inspected_at || config.inspected_at || new Date().toISOString(),
        report_id: config.report_id, source_path: selected.path, source_version: selected };
    } catch { delete config.report_id; delete config.inspected_at; }
  }

  rememberInspection();
  if (selected && !inspection) await restoreInspection(selected);

  const preparePlan = async (request, { persist = true } = {}) => {
      const allowed = ['run_name', 'mode', 'cores', 'ram_gib', 'hours', 'target_iterations', 'solution_policy', 'iteration_kind', 'iteration_value', 'remove_cutoff_cells', 'nodes'];
      if (!request || Object.keys(request).some(key => !allowed.includes(key)) ||
          !['mesh-only', 'mesh-solve', 'solve'].includes(request.mode) || !Number.isInteger(request.cores) || request.cores < 1 || request.cores > 192 ||
          !Number.isInteger(request.ram_gib) || request.ram_gib < 1 || request.ram_gib > 750 ||
          typeof request.hours !== 'number' || !Number.isFinite(request.hours) || request.hours <= 0 || request.hours > 24) {
        throw new InputError('Choose a run mode, 1–192 cores, 1–750 GiB RAM, and a duration above 0 and at most 24 hours.');
      }
      // Absent: sized from this file's inspection below. Cores and RAM are per node.
      const requestedNodes = request.nodes === undefined ? null : validateNodes(request.nodes, request.cores);
      if (running) throw new InputError('Wait for the current inspection before saving a plan.', 409);
      await refresh();
      if (!selected || selected.size_bytes < 1) throw new InputError('Choose a nonempty .sim file first.', 409);
      const runPolicy = normalizeDeferredRequest(request);
      const removeCutoffCells = validateCutoffCells(request.remove_cutoff_cells, request.mode);
      const run_name = validateRunName(request.run_name);
      const source = { ...selected };
      validateMeshWalltime({ mode: request.mode, source, resources: request });
      let sha256;
      try { sha256 = await hashSource(source.path); } catch { /* Unavailable sources fail the freshness check below. */ }
      await refresh();
      if (!sameVersion(source, selected) || !/^[a-f0-9]{64}$/.test(sha256 ?? '')) {
        inspection = { status: 'stale', message: 'The source file changed. Save a new draft after the file is stable.', sections: [],
          summary: { iteration: 'unknown', initialized: 'unknown', cells: 'unknown' }, source_sha256: null,
          inspected_at: null, source_path: source.path };
        delete config.report_id; delete config.inspected_at;
        await save();
        throw new InputError('The source file changed. Save a new draft after the file is stable.', 409);
      }
      const localInspection = reviewInspection(inspection, request, sha256);
      const sizing = defaultNodes(localInspection, request.cores, request.mode);
      const nodes = requestedNodes ?? sizing.nodes;
      const resources = { cores: request.cores, ram_gib: request.ram_gib, hours: request.hours, nodes };
      const stages = request.mode === 'mesh-only' ? ['Mesh', 'Save meshed.sim'] : request.mode === 'mesh-solve' ?
        ['Mesh', 'Save meshed.sim', ...(removeCutoffCells ? ['Remove cut-off fluid cell groups from the private copy'] : []), 'Initialize fresh solution', 'Save checkpoint-0.sim and load it in a new STAR session', 'Solve', 'Save result.sim'] : runPolicy.solution_policy === 'fresh' ?
        ['Reset private solution; preserve saved mesh', 'Initialize fresh solution', 'Solve', 'Save result.sim'] : ['Continue saved mesh and solution', 'Solve', 'Save result.sim'];
      const plan = { run_name, id: randomUUID(), status: 'local-draft', created_at: new Date().toISOString(), mode: request.mode,
        account: 'def-yourpi_cpu', stages: ['Fir preflight on the verified private copy', ...stages],
        stage_intent: request.mode === 'mesh-solve' ? 'Rebuild the mesh and start a fresh solution on the uploaded copy. Save the mesh before solving.' :
          request.mode === 'mesh-only' ? 'Rebuild and save the mesh on the uploaded copy. Do not solve.' : runPolicy.solution_policy === 'fresh' ?
          'Keep the saved mesh. Reset and initialize only the private uploaded solution copy.' : 'Use the saved mesh and continue its solution without clearing it.',
        mesh_operations: [],
        skipped_empty_operations: [],
        retained_geometry_operations: [],
        local_inspection: localInspection,
        source: { ...source, sha256 }, ...runPolicy,
        resources,
        node_choice: { nodes, source: requestedNodes === null ? 'default' : 'operator', default_nodes: sizing.nodes, reason: sizing.reason },
        // The whole-minute Slurm time limit the package requests; billed_core_hours uses the same minutes.
        time_limit: slurmTimeLimit(resources.hours),
        billed_core_hours: billedCoreHours(resources),
        billing_warnings: billingWarnings(resources),
        ...(removeCutoffCells ? { remove_cutoff_cells: true } : {}),
        warning: `${localInspection ? 'Local inspection checks passed for the facts available in this file. ' : 'No current local inspection is available. '}` +
          'Fir must still check the uploaded private copy before meshing or solving. Local operation lists are a preview; Fir resolves the executed operations and final target. Resource fit remains unverified. No case has been copied or submitted.' };
      const serialized = JSON.stringify(plan, null, 2);
      if (Buffer.byteLength(serialized, 'utf8') > MAX_PLAN_BYTES) {
        throw new InputError('This review contains too much inspection detail to save safely. Nothing was uploaded or submitted. Reduce the review details, then review the plan again.', 409);
      }
      const directory = path.join(dataDirectory, 'plans', plan.id);
      if (!persist) return { plan, path: null };
      await mkdir(directory, { recursive: true });
      const planPath = path.join(directory, 'plan.json');
      await writeFile(planPath, serialized, { encoding: 'utf8', flag: 'wx' });
      return { plan, path: planPath };
  };

  const validatePlanIds = ids => {
    if (!Array.isArray(ids) || ids.length < 1 || ids.length > 100 || new Set(ids).size !== ids.length ||
        ids.some(id => typeof id !== 'string' || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(id))) {
      throw new InputError('Review between 1 and 100 distinct valid plans before sending them.');
    }
  };
  const readSubmissionPlans = async (ids, { useConfirmation = false } = {}) => {
    validatePlanIds(ids);
    if (running) throw new InputError('Wait for the inspection to finish.', 409);
    await refresh();
    const plans = [];
    for (const id of ids) {
      let plan;
      try { plan = JSON.parse(await boundedRead(path.join(dataDirectory, 'plans', id, 'plan.json'), MAX_PLAN_BYTES)); }
      catch { throw new InputError('The reviewed plan is unavailable. Review it again.', 409); }
      if (plan.id !== id || plan.status !== 'local-draft' || !sameVersion(plan.source, selected)) {
        throw new InputError('The source changed. Review a new plan before sending.', 409);
      }
      // Retained older drafts still require their original inspected-source contract.
      if (plan.preflight_location !== 'fir' && (inspection?.status !== 'complete' ||
          plan.report_id !== inspection.report_id || plan.source.sha256 !== inspection.source_sha256 ||
          JSON.stringify(plan.saved_state) !== JSON.stringify(inspection.saved_state))) {
        throw new InputError('The source or inspection changed. Review a new plan before sending.', 409);
      }
      validateRunPlan(plan);
      validateMeshWalltime(plan);
      try { normalizeParameters(plan); } catch (error) { throw new InputError(error.message); }
      if (plan.overrides?.length && (inspection?.status !== 'complete' || plan.report_id !== inspection.report_id || plan.source.sha256 !== inspection.source_sha256)) {
        throw new InputError('Sweep inspection changed. Review a new sweep.', 409);
      }
      plans.push(plan);
    }
    const before = { ...selected };
    if (useConfirmation) {
      // Only this inspector's successful confirmation can authorize the metadata-only
      // release check. The transport independently hashes the real source again.
      if (!confirmationProof || !sameVersion(before, confirmationProof.source) || plans.some(plan =>
        !plan.study_id || plan.source.sha256 !== confirmationProof.sha256 || !isDeepStrictEqual(plan, confirmationProof.plans.get(plan.id)))) {
        throw new InputError('Confirm the unchanged reviewed sweep before releasing a member.', 409);
      }
      await refresh();
      if (!sameVersion(before, selected) || !confirmationProof) throw new InputError('The source changed after sweep confirmation.', 409);
    } else {
      let digest;
      try { digest = await hashSource(before.path); }
      catch { confirmationProof = null; throw new InputError('The source could not be verified. Review a new plan.', 409); }
      await refresh();
      if (!sameVersion(before, selected) || plans.some(plan => digest !== plan.source.sha256)) {
        confirmationProof = null;
        throw new InputError('The source changed after review. Review a new plan.', 409);
      }
    }
    for (const plan of plans) {
      if (plan.preflight_location !== 'fir') continue;
      const request = { mode: plan.mode, solution_policy: plan.solution_policy,
        ...(plan.iteration_request ? { iteration_kind: plan.iteration_request.kind, iteration_value: plan.iteration_request.value } : {}) };
      const current = comparableInspection(reviewInspection(inspection, request, plan.source.sha256), plan.local_inspection);
      if (plan.local_inspection && JSON.stringify(current) !== JSON.stringify(normalizedLocalInspection(plan.local_inspection))) {
        throw new InputError('The local inspection changed after review. Review the plan again before uploading. Nothing was uploaded or submitted.', 409);
      }
      // A report obtained after review must not silently add local iteration or geometry facts.
      // This also applies to later sweep releases authorized by the common-source confirmation.
      if (!plan.local_inspection && current) {
        throw new InputError('A local inspection is now available. Review the plan again before uploading. Nothing was uploaded or submitted.', 409);
      }
    }
    return plans;
  };
  const cleanupSweepPlans = async plans => {
    if (!Array.isArray(plans)) throw new InputError('Choose the newly prepared sweep plans to clean up.');
    const removed_plan_ids = [], preserved_plan_ids = [];
    for (const supplied of plans) {
      const tracked = newSweepPlans.get(supplied?.id);
      if (!tracked || !isDeepStrictEqual(supplied, tracked.plan)) { if (supplied?.id) preserved_plan_ids.push(supplied.id); continue; }
      // Even a partial sweep journal is evidence to preserve, not permission to delete.
      try { await stat(path.join(dataDirectory, 'sweeps', `${tracked.plan.study_id}.json`)); preserved_plan_ids.push(supplied.id); continue; }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      const folder = path.join(dataDirectory, 'plans', supplied.id), file = path.join(folder, 'plan.json');
      let contents;
      try { contents = await boundedRead(file, 32768); }
      catch { preserved_plan_ids.push(supplied.id); continue; }
      if (contents !== tracked.contents) { preserved_plan_ids.push(supplied.id); continue; }
      await unlink(file);
      try { await rmdir(folder); } catch (error) { if (!['ENOTEMPTY', 'EEXIST', 'ENOENT'].includes(error.code)) throw error; }
      newSweepPlans.delete(supplied.id); confirmationProof = null; removed_plan_ids.push(supplied.id);
    }
    return { removed_plan_ids, preserved_plan_ids };
  };

  return {
    dataDirectory,
    state: options => serial(() => snapshot(options)),
    select: filePath => serial(async () => {
      if (running) throw new InputError('Wait for the current inspection before choosing another file.', 409);
      const next = await caseMetadata(filePath);
      rememberInspection();
      // Even a same-path reselect rechecks the hash through loadReport.
      inspection = null; confirmationProof = null; delete config.report_id; delete config.inspected_at;
      await restoreInspection(next);
      selected = next; config.selected_path = next.path;
      await save(); return snapshot();
    }),
    canonical: filePath => serial(async () => {
      const next = await caseMetadata(filePath || options.canonicalPath || DEFAULT_CANONICAL_PATH);
      config.canonical_path = next.path;
      await save(); return snapshot();
    }),
    plan: request => serial(() => preparePlan(request)),
    sweep: request => serial(async () => {
      if (!request || Object.keys(request).some(k => !['run', 'parameter', 'values', 'correct_coefficient_reference_velocity', 'acknowledge_sign_change'].includes(k)) ||
          (request.acknowledge_sign_change !== undefined && typeof request.acknowledge_sign_change !== 'boolean')) throw new InputError('Invalid sweep request.');
      await refresh();
      if (request.run?.remove_cutoff_cells !== undefined) throw new InputError('remove_cutoff_cells is a single-run switch and is not available for sweeps.');
      if (running || inspection?.status !== 'complete' || !sameVersion(selected, inspection.source_version)) throw new InputError('Inspect the unchanged setup before preparing a sweep.', 409);
      const parameter = inspection.global_parameters?.find(p => p.name === request.parameter);
      if (!parameter) throw new InputError('Choose a captured global parameter.');
      const base = (await preparePlan(request.run, { persist: false })).plan;
      if (base.source.sha256 !== inspection.source_sha256) throw new InputError('Inspection source changed. Inspect again.', 409);
      let plans;
      try { plans = generateSweepPlans(base, parameter, request.values, { correct_coefficient_reference_velocity: request.correct_coefficient_reference_velocity ?? false,
        acknowledge_sign_change: request.acknowledge_sign_change ?? false }); }
      catch (error) { throw new InputError(error.message); }
      try {
        for (const plan of plans) {
          plan.report_id = inspection.report_id;
          plan.stages.splice(1, 0, 'Apply reviewed parameter overrides and verify raw/SI readback');
          const contents = JSON.stringify(plan, null, 2);
          if (Buffer.byteLength(contents, 'utf8') > MAX_PLAN_BYTES) {
            throw new InputError('This sweep review contains too much inspection detail to save safely. Nothing was uploaded or submitted. Reduce the review details, then review the sweep again.', 409);
          }
          const folder = path.join(dataDirectory, 'plans', plan.id);
          await mkdir(folder, { recursive: true });
          await writeFile(path.join(folder, 'plan.json'), contents, { encoding: 'utf8', flag: 'wx' });
          newSweepPlans.set(plan.id, { plan: structuredClone(plan), contents });
        }
      } catch (error) { await cleanupSweepPlans(plans); throw error; }
      return plans;
    }),
    sweepCompatible: plans => serial(async () => {
      await refresh();
      return !running && plans.length > 0 && plans.every(plan => sameVersion(plan.source, selected) &&
        inspection?.status === 'complete' && plan.report_id === inspection.report_id && plan.source.sha256 === inspection.source_sha256);
    }),
    submissionPlan: id => serial(async () => (await readSubmissionPlans([id]))[0]),
    submissionPlans: ids => serial(async () => {
      const plans = await readSubmissionPlans(ids);
      confirmationProof = { source: { ...selected }, sha256: plans[0].source.sha256,
        plans: new Map(plans.map(plan => [plan.id, structuredClone(plan)])) };
      return plans;
    }),
    sweepSubmissionPlan: id => serial(async () => (await readSubmissionPlans([id], { useConfirmation: true }))[0]),
    cleanupSweepPlans: plans => serial(() => cleanupSweepPlans(plans)),
    close: () => {
      closing = true;
      // Wait outside the serial queue: completion itself must enter that queue.
      return serial(() => {
        const run = activeInspection;
        if (!run) return null;
        stopping(run);
        run.controller.abort();
        return { completion: run.completion };
      }).then(run => run?.completion);
    },
    cancelInspection: () => serial(async () => {
      if (!running || !activeInspection) throw new InputError('No preview is running.', 409);
      const run = activeInspection;
      if (run.cancelled) return snapshot();
      stopping(run);
      run.controller.abort();
      return snapshot();
    }),
    inspect: () => serial(async () => {
      if (closing) throw new InputError('The launcher is shutting down.', 503);
      if (running) throw new InputError('An inspection is already running.', 409);
      await refresh();
      if (!selected) throw new InputError('Choose an available .sim file first.');
      if (selected.size_bytes > MAX_CASE_BYTES) {
        inspection = { status: 'error', message: 'This file exceeds the 2 GiB inspection limit. Local inspection is optional. You can still prepare a draft for mandatory Fir preflight.',
          sections: [], summary: { iteration: 'unknown', initialized: 'unknown', cells: 'unknown' },
          source_sha256: null, inspected_at: null, source_path: selected.path };
        return snapshot();
      }
      const source = { ...selected };
      delete config.report_id; delete config.inspected_at;
      await save();
      const reportId = randomUUID();
      const outputDirectory = path.join(dataDirectory, 'reports', reportId);
      await mkdir(outputDirectory, { recursive: true });
      running = true;
      inspection = { status: 'running', message: 'Reading the saved simulation state. The source file is preserved.',
        sections: [], summary: { iteration: 'unknown', initialized: 'unknown', cells: 'unknown' },
        source_sha256: null, inspected_at: null, report_id: reportId, source_path: source.path, source_version: source };
      const run = { controller: new AbortController(), cancelled: false };
      activeInspection = run;
      // Completion is queued separately so polling and cancellation remain available.
      const execution = Promise.resolve().then(() => runner({ appDirectory, casePath: source.path, outputDirectory,
        signal: run.controller.signal, onStopping: (delayed, reason) => { void serial(() => stopping(run, delayed, reason)); } }));
      run.completion = execution
        .then(async exitCode => {
          if (run.cancelled || activeInspection !== run) return;
          if (exitCode !== 0) throw new Error('Runner failed');
          return loadReport(source, outputDirectory);
        })
        .then(result => serial(async () => {
          if (activeInspection !== run) return;
          if (run.cancelled) return cancelled(run);
          running = false;
          await refresh();
          if (!sameVersion(source, selected)) { activeInspection = null; return; }
          inspection = { status: 'complete', message: 'Saved simulation state read.',
            ...result, inspected_at: result.inspected_at || new Date().toISOString(), report_id: reportId, source_path: source.path, source_version: source };
          config.report_id = reportId; config.inspected_at = inspection.inspected_at; rememberInspection();
          await save();
          activeInspection = null;
        }))
        .catch(() => serial(async () => {
          if (activeInspection !== run) return;
          if (run.cancelled) return cancelled(run);
          activeInspection = null;
          running = false;
          await refresh();
          if (!sameVersion(source, selected)) return;
          inspection = { status: 'error', message: 'Inspection failed or did not produce a complete, unchanged-source report. Review the local inspection log.',
            sections: [], summary: { iteration: 'unknown', initialized: 'unknown', cells: 'unknown' },
            source_sha256: null, inspected_at: null, source_path: source.path, source_version: source };
        })).catch(() => {});
      return snapshot();
    }),
  };
}
