import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { validateRunName, InputError } from './validation.mjs';

export const STAR_BUILD = '20.04.007-R8';
export const MAX_ITERATION = 10_000_000;
// File.ReadAllText in the inspector strips a leading UTF-8 BOM. Match that
// canonicalisation before hashing/embedding, including future editor saves.
export const normalizeHelperSource = source => source.replace(/^\uFEFF/, '').replaceAll('\r\n', '\n');
export const STATE_HELPER_SOURCE = normalizeHelperSource(readFileSync(new URL('../SavedStateContract.java', import.meta.url), 'utf8'));
export const STATE_HELPER_SHA256 = createHash('sha256').update(STATE_HELPER_SOURCE).digest('hex');
const sha = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const label = value => typeof value === 'string' && value.length > 0 && value.length <= 256 && value === value.trim() && !/[\x00-\x1f\x7f-\x9f]/.test(value) && value.isWellFormed();
const require = (test, message) => { if (!test) throw new InputError(message, 409); };

export function validateSavedState(state, sourceSha) {
  require(state?.schema === 1 && state.star_build === STAR_BUILD && state.helper_sha256 === STATE_HELPER_SHA256,
    'A current versioned saved-state inspection for STAR 20.04.007-R8 is required. Read the source again.');
  require(sha(sourceSha) && state.source_sha256 === sourceSha && Number.isSafeInteger(state.saved_iteration) && state.saved_iteration >= 0 &&
    Number.isSafeInteger(state.cells) && state.cells >= 0 && typeof state.initialized === 'boolean' &&
    typeof state.physics_ready === 'boolean' && sha(state.compatibility_sha256) && Number.isSafeInteger(state.compatibility_entries) && state.compatibility_entries >= 3 && state.compatibility_entries <= 2000,
  'The saved-state source, iteration, mesh or compatibility metadata is missing or invalid.');
  require(state.cells > 0 ? label(state.representation_class) && state.representation_name === 'Volume Mesh' :
    (state.representation_name === '' && state.representation_class === '') || label(state.representation_class) && state.representation_name === 'Volume Mesh',
  'The saved volume representation is missing or ambiguous.');
  return state;
}

export function normalizeRunRequest(request, state, sourceSha) {
  validateSavedState(state, sourceSha);
  require(['mesh-only', 'mesh-solve', 'solve'].includes(request.mode), 'Choose a supported run mode.');
  require(request.mode === 'mesh-only' || state.physics_ready, 'This file is missing assigned physics, model or solver settings. Nothing was uploaded or submitted. Complete the physics setup and inspect again, or choose Mesh only.');
  const policy = request.mode === 'mesh-only' ? 'none' : request.mode === 'mesh-solve' ? 'fresh' : request.solution_policy;
  require(['none', 'fresh', 'resume'].includes(policy) && (request.mode === 'solve' ? ['fresh', 'resume'].includes(policy) :
    request.solution_policy == null || request.solution_policy === policy), 'Choose explicitly between Fresh solution and Resume saved solution.');
  if (request.mode === 'solve') {
    require(state.cells > 0, 'This file has no saved mesh. Nothing was uploaded or submitted. Choose Mesh then solve, or save a volume mesh and inspect again.');
    require(policy !== 'resume' || state.saved_iteration > 0 || state.initialized,
      'This iteration-zero uninitialized mesh has no confirmed saved solution to resume. Nothing was uploaded or submitted. Choose Fresh solution.');
  }
  if (request.mode === 'mesh-only') {
    require(request.target_iterations == null && request.iteration_value == null && request.iteration_kind == null,
      'Mesh-only plans do not have a solve target.');
    return { solution_policy: policy, start_iteration: 0, target_iterations: 0, additional_iterations: 0, iteration_request: null };
  }
  const legacy = request.target_iterations != null;
  require(!legacy || request.iteration_value == null && request.iteration_kind == null, 'Choose either absolute final iteration or additional steps, not both.');
  const kind = legacy ? 'absolute' : request.iteration_kind;
  const value = legacy ? request.target_iterations : request.iteration_value;
  require(['absolute', 'additional'].includes(kind) && Number.isSafeInteger(value) && value >= 1 && value <= MAX_ITERATION,
    'Solve targets require an integer from 1 to 10000000 and an explicit absolute or additional interpretation.');
  const start = policy === 'resume' ? state.saved_iteration : 0;
  const target = kind === 'absolute' ? value : start + value;
  require(Number.isSafeInteger(target) && target <= MAX_ITERATION && target > start,
    `The final target must be above saved iteration ${start} and at most 10000000. Nothing was uploaded or submitted. Choose a higher absolute final iteration or fewer additional steps.`);
  return { solution_policy: policy, start_iteration: start, target_iterations: target,
    additional_iterations: target - start, iteration_request: { kind, value } };
}

/** Opt-in, single-run cut-off cell removal; absent means off, and only mesh-solve meshes before initializing. */
export function validateCutoffCells(value, mode) {
  if (value === undefined) return false;
  require(value === true || value === false, 'remove_cutoff_cells must be true or false.');
  require(value === false || mode === 'mesh-solve', 'remove_cutoff_cells applies only to Mesh then solve (mode mesh-solve): the cells are removed after meshed.sim is saved and before the solution is initialized. Nothing was saved.');
  return value;
}

export function validateRunPlan(plan) {
  validateNodes(plan.resources?.nodes, plan.resources?.cores);
  require(plan.remove_cutoff_cells === undefined || plan.remove_cutoff_cells === true && validateCutoffCells(true, plan.mode),
    'The saved cut-off cell removal setting is invalid. Save a new draft.');
  require(plan.sweep_run_name === undefined || validateRunName(plan.sweep_run_name) === plan.sweep_run_name, 'The saved sweep run name is invalid. Save a new draft.');
  require(plan.run_name === undefined || validateRunName(plan.run_name) === plan.run_name, 'The saved run name is invalid. Save a new draft.');
  if (plan.preflight_location === 'fir') {
    require(sha(plan.source?.sha256) && plan.saved_state === null &&
      ['start_iteration', 'target_iterations', 'additional_iterations'].every(key => plan[key] === null) &&
      Array.isArray(plan.mesh_operations) && plan.mesh_operations.length === 0,
    'Fir preflight drafts must leave saved state, mesh operations and resolved iterations pending.');
    const expected = normalizeDeferredRequest({ mode: plan.mode, solution_policy: plan.solution_policy,
      ...(plan.iteration_request ? { iteration_kind: plan.iteration_request.kind, iteration_value: plan.iteration_request.value } : {}) });
    require(plan.solution_policy === expected.solution_policy && JSON.stringify(plan.iteration_request) === JSON.stringify(expected.iteration_request),
      'The pending run request is inconsistent. Save a new draft.');
    if (plan.local_inspection) {
      require(plan.local_inspection.source_sha256 === plan.source.sha256,
        'The local inspection belongs to a different file. Inspect and review this file again before uploading.');
      const checked = localInspectionPolicy({ mode: plan.mode, solution_policy: plan.solution_policy,
        ...(plan.iteration_request ? { iteration_kind: plan.iteration_request.kind, iteration_value: plan.iteration_request.value } : {}) },
      plan.local_inspection, plan.source.sha256);
      require(JSON.stringify(checked) === JSON.stringify(plan.local_inspection.run_policy),
        'The local iteration check changed. Review the plan again before uploading.');
    }
    return expected;
  }
  require(plan.preflight_location == null, 'Unknown preflight location.');
  const request = { mode: plan.mode, solution_policy: plan.solution_policy,
    ...(plan.iteration_request ? { iteration_kind: plan.iteration_request.kind, iteration_value: plan.iteration_request.value } : {}) };
  const expected = normalizeRunRequest(request, plan.saved_state, plan.source?.sha256);
  for (const key of ['solution_policy', 'start_iteration', 'target_iterations', 'additional_iterations'])
    require(plan[key] === expected[key], 'The run policy or iteration arithmetic is inconsistent. Save a new draft.');
  require(JSON.stringify(plan.iteration_request) === JSON.stringify(expected.iteration_request), 'The iteration request is inconsistent.');
  return expected;
}

/** Check only facts actually read from this source; Fir still resolves its native copy. */
export function localInspectionPolicy(request, inspection, sourceSha) {
  const deferred = normalizeDeferredRequest(request);
  let state = null;
  try { state = validateSavedState(inspection.saved_state, sourceSha); } catch { /* Older reports can still supply individual summary facts. */ }
  if (state) return normalizeRunRequest(request, state, sourceSha);
  const knownInteger = value => Number.isSafeInteger(value) && value >= 0;
  const saved = inspection.summary?.iteration;
  const cells = inspection.summary?.cells;
  if (request.mode === 'solve') {
    require(!knownInteger(cells) || cells > 0,
      'This file has no saved volume mesh. Nothing was uploaded or submitted. Choose Mesh then solve, or save a mesh and inspect the file again.');
    require(deferred.solution_policy !== 'resume' || saved !== 0 || inspection.summary?.initialized !== false,
      'This file is at iteration 0 and has no initialized solution to resume. Nothing was uploaded or submitted. Choose Fresh solution.');
  }
  if (request.mode === 'mesh-only') return null;
  const start = deferred.solution_policy === 'resume' ? knownInteger(saved) ? saved : null : 0;
  if (start === null) return null;
  const { kind, value } = deferred.iteration_request;
  const target = kind === 'absolute' ? value : start + value;
  require(Number.isSafeInteger(target) && target <= MAX_ITERATION && target > start,
    `This file is saved at iteration ${start}. Choose an absolute final iteration above ${start}, or additional steps that end at or below 10000000. Nothing was uploaded or submitted.`);
  return { solution_policy: deferred.solution_policy, start_iteration: start, target_iterations: target,
    additional_iterations: target - start, iteration_request: deferred.iteration_request };
}

/** Validate operator intent without inventing a native saved state or resume target. */
export function normalizeDeferredRequest(request) {
  require(['mesh-only', 'mesh-solve', 'solve'].includes(request.mode), 'Choose a supported run mode.');
  const policy = request.mode === 'mesh-only' ? 'none' : request.mode === 'mesh-solve' ? 'fresh' : request.solution_policy;
  require(request.mode === 'solve' ? ['fresh', 'resume'].includes(policy) : request.solution_policy == null || request.solution_policy === policy,
    'Choose explicitly between Fresh solution and Resume saved solution.');
  let iterationRequest = null;
  if (request.mode === 'mesh-only') {
    require(request.target_iterations == null && request.iteration_value == null && request.iteration_kind == null,
      'Mesh-only plans do not have a solve target.');
  } else {
    const legacy = request.target_iterations != null;
    require(!legacy || request.iteration_kind == null && request.iteration_value == null, 'Choose one target interpretation.');
    const kind = legacy ? 'absolute' : request.iteration_kind;
    const value = legacy ? request.target_iterations : request.iteration_value;
    require(['absolute', 'additional'].includes(kind) && Number.isSafeInteger(value) && value >= 1 && value <= MAX_ITERATION,
      'Solve targets require an integer from 1 to 10000000 and an explicit absolute or additional interpretation.');
    iterationRequest = { kind, value };
  }
  return { preflight_location: 'fir', saved_state: null, solution_policy: policy, start_iteration: null,
    target_iterations: null, additional_iterations: null, iteration_request: iterationRequest };
}

// Fir CPU nodes have 192 cores. A multi-node job takes whole exclusive nodes, so it always bills every core.
export const CORES_PER_NODE = 192;
export const MAX_NODES = 2;
// Above about 0.9 M cells per core one node runs out of memory bandwidth (Nov 27 restarts of a 200 M cell full domain:
// 1 node 9.96 s/iteration, 2 nodes x 192 3.85 s/iteration, the same core-hours per cell as a half car on one node).
export const MULTI_NODE_CELLS = 150_000_000;
// The operator charter's single-job limit; a multi-node plan whose time limit could bill more carries a warning
// (never a block). One node at the default 192 cores x 12 h already bills up to 2,304, so 1-node plans do not warn.
export const SINGLE_JOB_CORE_HOURS = 1500;
const GIB_PER_CORE = 4;

/** Node count of a plan or request: absent means one node. Only 1 or 2 nodes, and 2 only as whole 192-core nodes. */
export function validateNodes(nodes, cores) {
  if (nodes === undefined || nodes === null) return 1;
  require(nodes === 1 || nodes === 2, 'Choose 1 or 2 Fir nodes. Nothing was saved.');
  require(nodes === 1 || cores === CORES_PER_NODE,
    `A 2-node run uses two whole ${CORES_PER_NODE}-core nodes. Set CPU cores to ${CORES_PER_NODE} (cores are per node), or choose 1 node. Nothing was saved.`);
  return nodes;
}

/** Default node count for every mesh-solve and solve run: its one job holds this many whole 192-core nodes from the start.
 * the team, 2026-12-06: "use two for every solve going forward" (a 93.5 M cell coupled half car ran 1.95 times faster on
 * 2 x 192 cores than on 1 x 192, for about 3% more core-hours). Set to 1 to return to the full-domain rule alone.
 * Mesh-only runs always default to 1 node, and an explicit node choice in the request always wins. */
export const SOLVE_DEFAULT_NODES = 2;
const SOLVE_MODES = ['mesh-solve', 'solve'];

/** Automatic node count: SOLVE_DEFAULT_NODES for mesh-solve and solve runs at 192 cores, otherwise the full-domain rule
 * (2 only to solve a saved full-domain mesh above 150 M cells). The inspected flow solver is information only. */
export function defaultNodes(inspection, cores, mode, solveDefault = SOLVE_DEFAULT_NODES) {
  if (solveDefault !== 2 || !SOLVE_MODES.includes(mode)) return domainNodes(inspection, cores, mode);
  if (cores !== CORES_PER_NODE) return { nodes: 1, reason: `Solves default to 2 nodes, but 2 nodes need ${CORES_PER_NODE} cores per node.` };
  return { nodes: 2, reason: `2 nodes: default for solves. Both ${CORES_PER_NODE}-core nodes are held for the whole job${mode === 'mesh-solve' ? ' (mesh and solve)' : ''}.` };
}

/** The full-domain rule, used for mesh-only runs and when SOLVE_DEFAULT_NODES is 1: 2 only to solve a saved full-domain mesh above 150 M cells.
 * Meshing on 2 nodes is untested for this rule, so mesh-only and mesh-solve stay on 1 node unless the operator chooses 2. */
function domainNodes(inspection, cores, mode) {
  const kind = inspection?.simulated_domain?.kind;
  const cells = inspection?.saved_state?.cells ?? inspection?.summary?.cells;
  const known = Number.isSafeInteger(cells) && cells > 0;
  const big = kind === 'full' && known && cells > MULTI_NODE_CELLS;
  if (big && mode !== 'solve') return { nodes: 1, reason: `Full domain with ${cells.toLocaleString('en-US')} saved cells, but 2-node meshing not yet verified. Choose 2 nodes to override.` };
  if (big && cores === CORES_PER_NODE) return { nodes: 2, reason: `Full domain with ${cells.toLocaleString('en-US')} saved cells (above 150,000,000): 2 nodes ran about 2.6 times faster per iteration, for fewer core-hours, in the Nov 27 tests.` };
  if (big) return { nodes: 1, reason: `Full domain with ${cells.toLocaleString('en-US')} saved cells would default to 2 nodes, but 2 nodes need ${CORES_PER_NODE} cores per node.` };
  if (kind === 'full' && !known) return { nodes: 1, reason: 'Full domain, but this file has no saved cell count to size from. Choose 2 nodes for a mesh of about 200 M cells.' };
  // The read-only inspection proves half cars but not full domains, so a large undetermined mesh stays on 1 node by
  // default (never a guessed full domain) with a hint to choose 2 nodes when the operator knows it is a full domain.
  if (kind !== 'full' && kind !== 'half' && known && cells > MULTI_NODE_CELLS && mode === 'solve') return { nodes: 1, reason: `Domain not determined by the local inspection. If this ${cells.toLocaleString('en-US')}-cell mesh is a full domain, choose 2 nodes (${CORES_PER_NODE} cores per node): they ran about 2.6 times faster per iteration in the Nov 27 tests.` };
  return { nodes: 1, reason: kind === 'full' ? 'Full domain at or below 150,000,000 saved cells.' : kind === 'half' ? 'Half car.' : 'Domain not determined by the local inspection.' };
}

/** Most core-hours Fir can bill: every node bills max(cores, RAM GiB / 4) for the whole time limit. */
export function billedCoreHours(resources) {
  const nodes = resources?.nodes ?? 1;
  return nodes * Math.max(resources.cores, resources.ram_gib / GIB_PER_CORE) * wallMinutes(resources.hours) / 60;
}

/** The one Slurm time limit for a plan, in whole minutes: its hours rounded up to the next minute. Slurm rounds a time
 * limit up to a whole minute, so the review's billed core-hours and the package's --time both use this value. The
 * toFixed absorbs binary rounding (4.4 h x 60 = 264.00000000000006 is 264 minutes, not 265). */
export function wallMinutes(hours) {
  return Math.ceil(Number((hours * 60).toFixed(6)));
}

/** #SBATCH --time for wallMinutes(hours), as HH:MM:SS with no seconds left over (HH:MM alone means minutes:seconds to Slurm). */
export function slurmTimeLimit(hours) {
  const minutes = wallMinutes(hours);
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}:00`;
}

export function billingWarnings(resources) {
  const hours = billedCoreHours(resources);
  return (resources?.nodes ?? 1) > 1 && hours > SINGLE_JOB_CORE_HOURS ? [`Up to ${Math.round(hours).toLocaleString('en-US')} core-hours at the time limit, above the ${SINGLE_JOB_CORE_HOURS.toLocaleString('en-US')} core-hour single-job limit. Agree the time limit or iteration target with the owner before submitting.`] : [];
}
