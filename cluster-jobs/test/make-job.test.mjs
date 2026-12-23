import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { copyFile, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(new URL('../make-job.mjs', import.meta.url));
const run = (...args) => spawnSync(process.execPath, [script, ...args], { encoding: 'utf8', windowsHide: true });

test('writes a one-node solve that passes its own package guard, and never overwrites', async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'make-job-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const sim = path.join(root, 'copy.sim'), out = path.join(root, 'job');
  await writeFile(sim, 'synthetic');
  const options = ['--policy', 'resume', '--iterations', '5', '--cores', '32', '--ram', '120', '--hours', '1'];
  const made = run(sim, out, ...options);
  assert.equal(made.status, 0, made.stderr);
  assert.match(made.stdout, /Time limit 01:00:00\. Largest possible charge: 32\.0 core-hours/);
  const plan = JSON.parse(await readFile(path.join(out, 'plan.json'), 'utf8'));
  assert.deepEqual(plan.iteration_request, { kind: 'additional', value: 5 });
  assert.deepEqual(plan.resources, { cores: 32, ram_gib: 120, hours: 1 });
  assert.match(await readFile(path.join(out, 'job.sh'), 'utf8'), /#SBATCH --nodes=1\n/);
  await copyFile(sim, path.join(out, 'input.sim'));
  const guard = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3'] : []), path.join(out, 'guard.py'), 'package'], { encoding: 'utf8', windowsHide: true });
  assert.equal(guard.status, 0, guard.stderr);
  // The charge uses the whole minutes Slurm gets, and memory when that costs more.
  const billed = run(sim, path.join(root, 'billed'), '--policy', 'fresh', '--iterations', '5', '--cores', '32', '--ram', '256', '--hours', '0.121');
  assert.match(billed.stdout, /Time limit 00:08:00\. Largest possible charge: 8\.5 core-hours/);
  const before = await readdir(out);
  assert.equal(run(sim, out, ...options).status, 1);
  assert.deepEqual(await readdir(out), before);
});

test('refuses missing options and a time limit with no room to solve', async t => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'make-job-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const sim = path.join(root, 'copy.sim');
  await writeFile(sim, 'synthetic');
  assert.match(run(sim, path.join(root, 'a')).stderr, /Usage/);
  const short = run(sim, path.join(root, 'b'), '--policy', 'fresh', '--iterations', '5', '--cores', '4', '--ram', '16', '--hours', '0.05');
  assert.equal(short.status, 1);
  assert.match(short.stderr, /walltime too short/);
  assert.deepEqual(await readdir(root), ['copy.sim']);
});

test('live reports accept part names with underscores, hyphens and leading digits', () => {
  const templates = fileURLToPath(new URL('../templates/', import.meta.url));
  const code = `import sys
source = open(sys.argv[1] + 'monitoring.py', encoding='utf-8').read()
marker = "CAR_BOUNDARIES = frozenset(("
assert source.count(marker) == 1
sys.path.insert(0, sys.argv[1])
scope = {'__name__': 'monitoring_copy', '__file__': sys.argv[1] + 'monitoring.py'}
exec(source.replace(marker, marker + "'Front_Wing', 'side-pod', '2D', "), scope)
for part, listed in (('Front_Wing', True), ('side-pod', True), ('2D', True), ('Front Wing', True), ('Unlisted Part', False)):
    name = 'Aero_Region_Downforce__' + part
    assert scope['REPORT'].fullmatch('FIR_REPORT: iteration=5 name=' + name + ' value=1.0'), part
    assert scope['region_report'](name) is listed, part`;
  const result = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3'] : []), '-B', '-c', code, templates], { encoding: 'utf8', windowsHide: true });
  assert.equal(result.status, 0, result.stderr);
});
