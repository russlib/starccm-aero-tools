// Exact allowlists: state decorations/flags must never upgrade an unknown state.
// https://slurm.schedmd.com/job_state_codes.html
const PROGRESS = ['PENDING', 'CONFIGURING', 'RUNNING', 'COMPLETING'];
const FAILURE = ['FAILED', 'CANCELLED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'BOOT_FAIL',
  'DEADLINE', 'PREEMPTED', 'LAUNCH_FAILED', 'RECONFIG_FAIL', 'SPECIAL_EXIT', 'REVOKED'];
const CANCELLATION = '^CANCELLED(?:[+*]+)?(?: by [0-9]+)?(?:[+*]+)?$';

export function classifySlurmState(raw) {
  if (typeof raw !== 'string') return 'hold';
  if (PROGRESS.includes(raw)) return 'progress';
  if (raw === 'COMPLETED') return 'success';
  if (FAILURE.includes(raw) || raw.match(new RegExp(CANCELLATION))?.[0] === raw) return 'failure';
  return 'hold';
}

// Generated from the same sets and cancellation expression as the local gate.
export const SLURM_STATE_PYTHON = `def classify_slurm_state(raw):
    if not isinstance(raw,str): return 'hold'
    if raw in ${JSON.stringify(PROGRESS)}: return 'progress'
    if raw == 'COMPLETED': return 'success'
    if raw in ${JSON.stringify(FAILURE)} or re.fullmatch(${JSON.stringify(CANCELLATION)},raw): return 'failure'
    return 'hold'`;
