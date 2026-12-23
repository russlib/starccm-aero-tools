import test from 'node:test';
import assert from 'node:assert/strict';
import { validateRunName, slurmJobName } from '../lib/validation.mjs';
import { validateRunPlan } from '../lib/run-policy.mjs';

test('optional run names accept bounded ASCII labels and trim requests', () => {
  assert.equal(validateRunName(), '');
  assert.equal(validateRunName('  RW V10_test.2-3  '), 'RW V10_test.2-3');
  assert.equal(validateRunName('  Speed sweep (20)+  '), 'Speed sweep (20)+');
  assert.equal(validateRunName('   '), '');
  assert.equal(validateRunName('a'.repeat(40)), 'a'.repeat(40));
  for (const name of [null, 42, 'a'.repeat(41), 'x!', 'x/y', '?', 'x\n', 'x\t', '-x', '.test', '._', '---', '(20)', '+20', '  _ .-Speed test  ']) assert.throws(() => validateRunName(name));
  assert.throws(() => validateRunPlan({ run_name: 'bad!' }), /run name/);
  assert.throws(() => validateRunPlan({ run_name: ' padded ' }), /run name/);
});
test('Slurm names have a bounded slug and UUID prefix, preserving unnamed legacy names', () => {
  const id = '12345678-1234-4234-8234-123456789abc';
  assert.equal(slurmJobName({ id }), `aero-${id}`);
  for (const [run_name, slug] of [['RW V10_test.2-3', 'rw-v10-test-2-3'], ['V10.2_final', 'v10-2-final'],
    ['a_b', 'a-b'], ['my  run', 'my-run'], ['Speed sweep (20)', 'speed-sweep-20'], ['R+20', 'r-20'], ['x-._()+', 'x']]) {
    const jobName = slurmJobName({ id: id.toUpperCase(), run_name });
    assert.equal(jobName, `aero-${slug}-12345678`);
    assert.match(jobName, /^aero-([a-z0-9][a-z0-9-]{0,39})-[0-9a-f]{8}$/);
  }
  assert.equal(slurmJobName({ id, run_name: 'A'.repeat(40) }).length, 54);
});
