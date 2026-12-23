import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { STATE_HELPER_SOURCE, STATE_HELPER_SHA256, STAR_BUILD, validateRunPlan, validateNodes, wallMinutes, slurmTimeLimit } from './run-policy.mjs';
import { normalizeParameters } from './parameter-plan.mjs';
import { validateFirUsername, validateSlurmAccount } from './accounts.mjs';
import { validateMeshWalltime, validateRunName, slurmJobName } from './validation.mjs';
import { validateSimulatedDomain } from './parser.mjs';
import { validateClaReport } from './cla-report.mjs';

const templates = new URL('../templates/', import.meta.url);
const read = name => readFileSync(new URL(name, templates), 'utf8').replaceAll('\r\n', '\n');
export const VARIABLES_HELPER_SOURCE = readFileSync(new URL('../RunVariables.java', import.meta.url), 'utf8').replaceAll('\r\n', '\n');
export const VARIABLES_HELPER_SHA256 = createHash('sha256').update(VARIABLES_HELPER_SOURCE).digest('hex');
export const OVERRIDES_HELPER_SOURCE = readFileSync(new URL('../ParameterOverrides.java', import.meta.url), 'utf8').replaceAll('\r\n', '\n');
export const OVERRIDES_HELPER_SHA256 = createHash('sha256').update(OVERRIDES_HELPER_SOURCE).digest('hex');
// A 2-node job edits the single-node template in place, so a 1-node job.sh stays the template byte for byte.
// Each line must occur exactly once in the template. Cores and RAM stay per node; STAR gets every node's ranks.
const MULTI_NODE_EDITS = [
  ['#SBATCH --nodes=1\n', '#SBATCH --nodes=@@NODES@@\n#SBATCH --exclusive\n'],
  ['test "${SLURM_JOB_NUM_NODES:?}" -eq 1\n', 'test "${SLURM_JOB_NUM_NODES:?}" -eq @@NODES@@\n'],
  ['test "$(wc -l < "$work_dir/machinefile")" -eq 1\n',
    'test "$(wc -l < "$work_dir/machinefile")" -eq "$SLURM_JOB_NUM_NODES"\n' +
    'test "$(cut -d: -f1 "$work_dir/machinefile" | sort -u | wc -l)" -eq "$SLURM_JOB_NUM_NODES"\n'],
  // OpenMPI starts the other nodes' ranks with srun, which no longer inherits --cpus-per-task; without this they
  // would share one CPU per node. Probe job 6757755 ran 2 x 192 ranks on 192 distinct CPUs per node this way.
  ['cd "$work_dir"\npython3 "$PACKAGE_DIR/run_job.py"',
    'star_ranks=$((SLURM_JOB_NUM_NODES * SLURM_CPUS_PER_TASK))\nexport SRUN_CPUS_PER_TASK="$SLURM_CPUS_PER_TASK"\n' +
    'printf \'STAR_NODES=%s ranks=%s machinefile=%s\\n\' "$SLURM_JOB_NUM_NODES" "$star_ranks" "$(tr \'\\n\' \' \' < "$work_dir/machinefile")"\n' +
    'cd "$work_dir"\npython3 "$PACKAGE_DIR/run_job.py"'],
  [' -np "$SLURM_CPUS_PER_TASK" ', ' -np "$star_ranks" '],
];
export function jobScript(template, nodes) {
  if (nodes === 1) return template;
  return MULTI_NODE_EDITS.reduce((text, [from, to]) => {
    if (text.split(from).length !== 2) throw new TypeError('The job template no longer matches its multi-node edits');
    return text.replace(from, () => to.replaceAll('@@NODES@@', String(nodes)));
  }, template);
}
const integer = (value, min, max, label) => {
  if (!Number.isSafeInteger(value) || value < min || value > max) throw new TypeError(`Invalid ${label}`);
  return value;
};

/** Pure package preparation. The caller owns source authorization and transfer. */
export function buildPackage(plan) {
  if (!plan || !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(plan.id ?? '')) throw new TypeError('Invalid plan id');
  if (!['mesh-only', 'mesh-solve', 'solve'].includes(plan.mode)) throw new TypeError('Invalid run mode');
  const account = validateSlurmAccount(plan.account ?? 'def-yourpi_cpu');
  const firAccount = plan.fir_account == null ? null : validateFirUsername(plan.fir_account);
  try { validateRunPlan(plan); } catch (error) { throw new TypeError(error.message); }
  const parameters = normalizeParameters(plan);
  const canonical = JSON.stringify(parameters.overrides.map(({name, kind, value, units}) => ({kind, name, units, value})));
  const parametersHash = createHash('sha256').update(canonical).digest('hex');
  if (parameters.parameters_sha256 !== parametersHash || plan.parameters_sha256 != null && plan.parameters_sha256 !== parametersHash) throw new TypeError('Parameter overrides hash mismatch');
  const base64 = text => Buffer.from(text, 'utf8').toString('base64');
  const parameterProperties = `study_id=${parameters.study_id ?? ''}\nparameters_sha256=${parametersHash}\nparameters.canonical.base64=${base64(canonical)}\n` +
    `coefficient.reference.velocity.correct=${parameters.correct_coefficient_reference_velocity}\nparameter.count=${parameters.overrides.length}\n` +
    parameters.overrides.map((override, index) => `parameter.${index}.name.base64=${base64(override.name)}\nparameter.${index}.kind=${override.kind}\nparameter.${index}.units.base64=${base64(override.units)}\nparameter.${index}.value=${JSON.stringify(override.value)}\n`).join('');
  const source = plan.source;
  if (!source || !/^[0-9a-f]{64}$/.test(source.sha256 ?? '') || typeof source.path !== 'string' ||
      source.path.length > 1024 || /[\x00-\x1f\x7f]/.test(source.path) ||
      !/^(?:[a-z]:[\\/]|\/)/i.test(source.path) || !/\.sim$/i.test(source.path)) throw new TypeError('Invalid source identity');
  integer(source.size_bytes, 1, Number.MAX_SAFE_INTEGER, 'source size');
  const cores = integer(plan.resources?.cores, 1, 192, 'core count');
  const ram = integer(plan.resources?.ram_gib, 1, 750, 'memory');
  let nodes;
  try { nodes = validateNodes(plan.resources?.nodes, cores); } catch (error) { throw new TypeError(error.message); }
  const hours = plan.resources?.hours;
  if (typeof hours !== 'number' || !Number.isFinite(hours) || hours <= 0 || hours > 24) throw new TypeError('Invalid walltime');
  validateMeshWalltime(plan);
  // One whole-minute limit (run-policy wallMinutes) for --time, STAR's wall budget and the review's billed core-hours.
  const wallSeconds = wallMinutes(hours) * 60;
  if (plan.time_limit !== undefined && plan.time_limit !== slurmTimeLimit(hours)) throw new TypeError('The saved time limit is inconsistent. Save a new draft.');
  const deferred = plan.preflight_location === 'fir';
  const target = deferred ? null : plan.mode === 'mesh-only' ? 0 : integer(plan.target_iterations, 1, 10000000, 'target iteration');
  const operations = plan.mesh_operations ?? [];
  if (!Array.isArray(operations) || operations.length > 20 || operations.some(name => typeof name !== 'string' ||
      name.length < 1 || name.length > 128 || name !== name.trim() || /[\x00-\x1f\x7f]/.test(name)) ||
      new Set(operations).size !== operations.length || (deferred || plan.mode === 'solve' ? operations.length !== 0 : operations.length === 0)) throw new TypeError('Invalid inspected mesh-operation allowlist');
  const runName = validateRunName(plan.run_name) || null;
  // The desktop inspection's half car / full domain decision for this exact source; the Fir monitor reads it from
  // plan.json. Absent (no local inspection, older report, or malformed): the live whole-car ClA is undetermined.
  const domain = plan.local_inspection?.source_sha256 === source.sha256 ? validateSimulatedDomain(plan.local_inspection?.simulated_domain) : null;
  // The saved Full Car CLA report read by the same inspection: its exact name and reference area (or why it is not used).
  // monitoring.py uses that report's value as the live whole-car ClA; absent (older inspection or none): today's trend.
  // Without an inspected record for this source (no local inspection, or one from an older launcher), Fir finds the report
  // itself by the same name, class and direction rule ({status:'discover'}); there is no pre-submit area to compare.
  const cla = (plan.local_inspection?.source_sha256 === source.sha256 ? validateClaReport(plan.local_inspection?.cla_report) : null) ?? { status: 'discover' };
  const normalized = {
    id: plan.id.toLowerCase(), mode: plan.mode, account, fir_account: firAccount, run_name: runName,
    source: { path: source.path, sha256: source.sha256, size_bytes: source.size_bytes },
    // Cores and RAM are per node; a 1-node plan.json is unchanged.
    resources: { cores, ram_gib: ram, hours, ...(nodes > 1 ? { nodes } : {}) }, target_iterations: target,
    saved_state: structuredClone(plan.saved_state), solution_policy: plan.solution_policy,
    ...(deferred ? { preflight_location: 'fir' } : {}),
    start_iteration: plan.start_iteration, additional_iterations: plan.additional_iterations,
    iteration_request: plan.iteration_request ? { ...plan.iteration_request } : null,
    mesh_operations: [...operations],
    ...(plan.remove_cutoff_cells === true ? { remove_cutoff_cells: true } : {}),
    ...(domain ? { simulated_domain: domain } : {}),
    cla_report: cla,
    ...parameters,
    private_solution_policy: plan.mode === 'solve' ? plan.solution_policy === 'resume' ? 'continue saved mesh and solution without clearing or reinitializing' :
      'preserve saved mesh; reset and initialize only the private solution copy' :
      'replace mesh only in the isolated copy; discard stale private solution; mesh-solve initializes the newly generated mesh once',
    engineering_accepted: false,
  };
  const clock = slurmTimeLimit(hours);
  const kind = plan.mode === 'mesh-only' ? 'mesh' : plan.mode === 'mesh-solve' ? 'mesh+solve' : plan.solution_policy === 'resume' ? 'resume' : 'solve';
  const comment = JSON.stringify({aero: 1, kind, source_job: null, run_name: runName});
  // Slurm directive quoting preserves JSON as one option value; JSON has no
  // single quotes because all descriptor fields use the restricted alphabet.
  const jobName = slurmJobName(plan);
  const replacements = { JOB_NAME: jobName, COMMENT: comment, ID: normalized.id, ACCOUNT: account, CORES: String(cores), RAM: String(ram), WALLTIME: clock };
  const job = jobScript(read('job.template.sh'), nodes).replace(/@@(JOB_NAME|COMMENT|ID|ACCOUNT|CORES|RAM|WALLTIME)@@/g, (_, key) => replacements[key]);
  const files = {
    'job.sh': job,
    'FirRun.java': read('FirRun.java').replaceAll('@@VARIABLES_HELPER_SHA256@@', VARIABLES_HELPER_SHA256).replaceAll('@@OVERRIDES_HELPER_SHA256@@', OVERRIDES_HELPER_SHA256) + '\n' + STATE_HELPER_SOURCE + '\n' + VARIABLES_HELPER_SOURCE + '\n' + OVERRIDES_HELPER_SOURCE,
    'SavedStateContract.java': STATE_HELPER_SOURCE,
    'RunVariables.java': VARIABLES_HELPER_SOURCE,
    'ParameterOverrides.java': OVERRIDES_HELPER_SOURCE,
    'guard.py': read('guard.py'),
    'run_job.py': read('run_job.py'),
    'monitoring.py': read('monitoring.py'),
    'monitoring_access.py': read('monitoring_access.py'),
    'resource_usage.py': read('resource_usage.py'),
    'README.md': read('README.md'),
    'plan.json': JSON.stringify(normalized, null, 2) + '\n',
    'run.properties': deferred ? `id=${normalized.id}\nmode=${plan.mode}\nsource.sha256=${source.sha256}\nsource.bytes=${source.size_bytes}\ncheckpoint.every=100\nwall.seconds=${wallSeconds}\n` +
      `solution.policy=${plan.solution_policy}\niteration.kind=${plan.iteration_request?.kind ?? 'none'}\niteration.value=${plan.iteration_request?.value ?? 0}\n` +
      `star.build=${STAR_BUILD}\nstate.helper.sha256=${STATE_HELPER_SHA256}\npreflight.location=fir\n` :
      `id=${normalized.id}\nmode=${plan.mode}\nsource.sha256=${source.sha256}\nsource.bytes=${source.size_bytes}\ntarget.iterations=${target}\ncheckpoint.every=100\nwall.seconds=${wallSeconds}\n` +
      `solution.policy=${plan.solution_policy}\nstart.iteration=${plan.start_iteration}\nadditional.iterations=${plan.additional_iterations}\n` +
      `iteration.kind=${plan.iteration_request?.kind ?? 'none'}\niteration.value=${plan.iteration_request?.value ?? 0}\n` +
      `star.build=${plan.saved_state.star_build}\nstate.schema=1\nstate.iteration=${plan.saved_state.saved_iteration}\nstate.cells=${plan.saved_state.cells}\n` +
      `state.initialized=${plan.saved_state.initialized}\nstate.physics.ready=${plan.saved_state.physics_ready}\nstate.representation.class=${plan.saved_state.representation_class}\n` +
      `state.representation.name=${plan.saved_state.representation_name}\nstate.compatibility.sha256=${plan.saved_state.compatibility_sha256}\nstate.helper.sha256=${plan.saved_state.helper_sha256}\n`,
    'mesh-operations.txt': operations.length ? operations.join('\n') + '\n' : '',
    'input.sha256': `${source.sha256}  input.sim\n`,
  };
  files['run.properties'] += parameterProperties;
  // Absent unless the operator opted in, so packages without the switch are unchanged.
  if (normalized.remove_cutoff_cells) files['run.properties'] += 'mesh.remove.cutoff.cells=true\n';
  const hashes = Object.fromEntries(Object.entries(files).map(([name, text]) => [name, createHash('sha256').update(text).digest('hex')]));
  files['package-manifest.json'] = JSON.stringify({ schema: 1, plan_id: normalized.id, files: hashes, input: { sha256: source.sha256, size_bytes: source.size_bytes }, prepared_only: true }, null, 2) + '\n';
  return Object.freeze(files);
}
