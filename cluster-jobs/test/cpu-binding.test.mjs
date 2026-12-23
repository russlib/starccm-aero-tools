import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

test('STAR rank CPU-binding self-check parses fixture /proc trees and never stops a solve', () => {
  const result = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3.11'] : []), fileURLToPath(new URL('./test_cpu_binding.py', import.meta.url))],
    { encoding: 'utf8', windowsHide: true, timeout: 60000 });
  assert.equal(result.status, 0, result.stdout + result.stderr);
});
