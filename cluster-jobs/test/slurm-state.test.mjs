import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { classifySlurmState, SLURM_STATE_PYTHON } from '../lib/slurm-state.mjs';

const cases = [
  ...['PENDING', 'CONFIGURING', 'RUNNING', 'COMPLETING'].map(raw => [raw, 'progress']),
  ['COMPLETED', 'success'],
  ...['FAILED', 'CANCELLED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'BOOT_FAIL', 'DEADLINE',
    'PREEMPTED', 'LAUNCH_FAILED', 'RECONFIG_FAIL', 'SPECIAL_EXIT', 'REVOKED',
    'CANCELLED by 1234', 'CANCELLED+', 'CANCELLED*', 'CANCELLED by 1234+', 'CANCELLED+ by 1234'].map(raw => [raw, 'failure']),
  ...[null, undefined, 1, {}, '', 'UNKNOWN', 'REQUEUED', 'RESIZING', 'SUSPENDED', 'REQUEUE_FED',
    'RUNNING+', 'PENDING*', 'COMPLETED+', 'COMPLETED other', 'RUNNING REQUEUED', ' RUNNING',
    'running', 'FAILED+', 'LAUNCH_FAILED+', 'RECONFIG_FAIL+', 'CANCELLEDISH', 'CANCELLED by unknown', 'CANCELLED\n'].map(raw => [raw, 'hold']),
];

test('Slurm exact allowlists preserve unknown and decorated state holds', () => {
  for (const [raw, expected] of cases) assert.equal(classifySlurmState(raw), expected, JSON.stringify(raw));
});

test('generated Python classifier agrees with the local classifier for every state class', () => {
  const ran = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3'] : []), '-c',
      `import json,re,sys\n${SLURM_STATE_PYTHON}\nprint(json.dumps([classify_slurm_state(raw) for raw in json.load(sys.stdin)]))`],
    { input: JSON.stringify(cases.map(([raw]) => raw)), encoding: 'utf8', windowsHide: true, timeout: 30_000 });
  assert.equal(ran.status, 0, ran.stderr);
  assert.deepEqual(JSON.parse(ran.stdout), cases.map(([, expected]) => expected));
});
