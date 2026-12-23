import { STAR_BUILD, STATE_HELPER_SHA256, normalizeRunRequest } from '../lib/run-policy.mjs';

export function savedState(overrides = {}) {
  const cells = overrides.cells ?? 0;
  return { schema: 1, star_build: STAR_BUILD, helper_sha256: STATE_HELPER_SHA256,
    source_sha256: 'a'.repeat(64), saved_iteration: 0, initialized: false, cells, physics_ready: true,
    representation_class: cells > 0 ? 'star.common.FvRepresentation' : '', representation_name: cells > 0 ? 'Volume Mesh' : '',
    compatibility_sha256: 'b'.repeat(64), compatibility_entries: 6, ...overrides };
}

export function runFields(mode, source, overrides = {}) {
  const state = savedState({ source_sha256: source.sha256, ...(mode === 'solve' ? { cells: 10, saved_iteration: 10 } : {}), ...overrides });
  return { saved_state: state, ...normalizeRunRequest({ mode, ...(mode === 'solve' ? { solution_policy: 'resume' } : {}),
    ...(mode !== 'mesh-only' ? { target_iterations: 1000 } : {}) }, state, source.sha256) };
}
