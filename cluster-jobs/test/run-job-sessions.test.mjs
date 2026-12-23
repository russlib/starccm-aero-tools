import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

test('mesh-solve runs a setup and a fresh solve STAR session; every other mode runs one', () => {
  const result = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3.11'] : []), fileURLToPath(new URL('./test_run_job_sessions.py', import.meta.url))],
    { encoding: 'utf8', windowsHide: true, timeout: 120000 });
  assert.equal(result.status, 0, result.stdout + result.stderr);
});
