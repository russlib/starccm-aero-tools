import path from 'node:path';
import { realpath, stat } from 'node:fs/promises';

export const MAX_CASE_BYTES = 2 * 1024 ** 3;
export class InputError extends Error {
  constructor(message, status = 400) { super(message); this.status = status; }
}

// Mirror templates/run_job.py's post-run hashing reserve. Package tests compare
// the admission boundary with star_wall_seconds to catch contract drift.
const HASH_BYTES_PER_SECOND = 150 * 1024 ** 2;
const MESHED_OUTPUT_FLOOR_BYTES = 32 * 1024 ** 3;
const MIN_MESH_STAR_SECONDS = 60; // Admission floor, not a predicted mesh duration.
// templates/run_job.py SOLVE_LAUNCH_MIN_SECONDS: a mesh-solve job's solve session starts only with this much STAR time
// left (about twice the measured full-car restart). Package tests compare the two.
export const SOLVE_LAUNCH_MIN_SECONDS = 300;

export class MeshWalltimeError extends InputError {
  constructor(reserve, mode) {
    super(mode === 'mesh-solve'
      ? `Mesh walltime too short: allow at least ${reserve + MIN_MESH_STAR_SECONDS + SOLVE_LAUNCH_MIN_SECONDS} seconds (${reserve} seconds reserved for post-run hashing, at least ${MIN_MESH_STAR_SECONDS} seconds for the meshing session and ${SOLVE_LAUNCH_MIN_SECONDS} seconds the solve session needs before it can start, about twice the measured full-car restart). Increase the time limit.`
      : `Mesh walltime too short: allow at least ${reserve + MIN_MESH_STAR_SECONDS} seconds (${reserve} seconds reserved for post-run hashing plus at least ${MIN_MESH_STAR_SECONDS} seconds for STAR). Increase the time limit.`);
    this.name = 'MeshWalltimeError';
    this.code = 'mesh_walltime_too_short';
  }
}

export function validateMeshWalltime({ mode, source, resources }) {
  // A saved-mesh solve's result is about its source size; it still has to start STAR and load the file.
  const outputBytes = mode === 'solve' ? source.size_bytes : Math.max(source.size_bytes, MESHED_OUTPUT_FLOOR_BYTES);
  const reserve = 120 + Math.ceil((source.size_bytes + outputBytes) / HASH_BYTES_PER_SECOND);
  // The runner truncates hours to whole seconds, even though Slurm rounds up.
  const available = Math.floor(resources.hours * 3600) - reserve;
  if (mode === 'solve') {
    if (available < SOLVE_LAUNCH_MIN_SECONDS) throw new InputError(`Solve walltime too short: allow at least ${reserve + SOLVE_LAUNCH_MIN_SECONDS} seconds (${reserve} seconds reserved for hashing and ${SOLVE_LAUNCH_MIN_SECONDS} seconds to start STAR and load the file), plus the solving time. Increase the time limit.`);
    return;
  }
  const star = MIN_MESH_STAR_SECONDS + (mode === 'mesh-solve' ? SOLVE_LAUNCH_MIN_SECONDS : 0);
  if (available < star) throw new MeshWalltimeError(reserve, mode);
}

export function validateCasePath(value) {
  if (typeof value !== 'string' || !value.length || value.length > 1024 ||
      /[\x00-\x1f\x7f"&|<>^%!]/.test(value)) {
    throw new InputError('Choose a local absolute .sim file path without shell metacharacters.');
  }
  if (/^[\\/]{2}/.test(value) || (!path.isAbsolute(value) && !/^[a-z]:[\\/]/i.test(value)) ||
      !/\.sim$/i.test(value) || value.includes(':', 2)) {
    throw new InputError('Choose an existing local absolute .sim file; network paths and backups are excluded.');
  }
  // Root-relative Windows paths depend on process state, so require a drive.
  if (process.platform === 'win32' && !/^[a-z]:[\\/]/i.test(value)) {
    throw new InputError('Choose a local drive and absolute .sim file path.');
  }
  if (process.platform === 'win32' && value.slice(0, 2).toLowerCase() !== (process.env.SystemDrive || 'C:').toLowerCase()) {
    throw new InputError('Choose a .sim file on the local system drive.');
  }
  return path.resolve(value);
}

export async function caseMetadata(value) {
  let filePath = validateCasePath(value);
  let info;
  try { filePath = validateCasePath(await realpath(filePath)); info = await stat(filePath); }
  catch (error) { if (error instanceof InputError) throw error; throw new InputError('The selected .sim file is unavailable.'); }
  if (!info.isFile()) throw new InputError('The selected path must be a regular .sim file.');
  return { path: filePath, name: path.basename(filePath), size_bytes: info.size, modified_at: info.mtime.toISOString() };
}

export function samePath(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string') return false;
  const normalize = value => path.resolve(value).replaceAll('\\', '/');
  return process.platform === 'win32' ? normalize(a).toLowerCase() === normalize(b).toLowerCase() : normalize(a) === normalize(b);
}

export function sameVersion(a, b) {
  return Boolean(a && b && samePath(a.path, b.path) && a.size_bytes === b.size_bytes &&
    Date.parse(a.modified_at) === Date.parse(b.modified_at));
}

export function guardRequest(request, port, mutating = false) {
  const expectedHost = `127.0.0.1:${port}`;
  const expectedOrigin = `http://${expectedHost}`;
  if (request.headers.host !== expectedHost || request.socket.remoteAddress !== '127.0.0.1') {
    throw new InputError('Local loopback access is required.', 403);
  }
  if (request.headers.origin && request.headers.origin !== expectedOrigin) {
    throw new InputError('Same-origin access is required.', 403);
  }
  if (mutating && (request.headers.origin !== expectedOrigin || request.headers['x-requested-with'] !== 'AeroDesktop' ||
      request.headers['content-type']?.split(';')[0].trim().toLowerCase() !== 'application/json')) {
    throw new InputError('Use the local inspector interface for this action.', 403);
  }
}

// The optional label is ASCII and bounded in both requests and saved plans.
export function validateRunName(value = '') {
  if (typeof value !== 'string' || /[^A-Za-z0-9 ._()+-]/.test(value) ||
      value.trim() && !/^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,39}$/.test(value.trim())) {
    throw new InputError('Start the run name with a letter or digit; use up to 40 letters, digits, spaces, -, _, ., (, ) or +.');
  }
  return value.trim();
}

export function slurmJobName(plan) {
  const name = validateRunName(plan.run_name);
  const id = plan.id.toLowerCase();
  if (!name) return `aero-${id}`;
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 40).replace(/^-+|-+$/g, '');
  return `aero-${slug}-${id.replaceAll('-', '').slice(0, 8)}`;
}
