import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { mkdtemp, writeFile, mkdir, rm, readFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { buildPackage } from '../lib/fir-package.mjs';
import { runFields, savedState } from './fixtures.mjs';
import { normalizeRunRequest } from '../lib/run-policy.mjs';
import { validateRunName, SOLVE_LAUNCH_MIN_SECONDS } from '../lib/validation.mjs';

const runPython = (args, options) => spawnSync(process.platform === 'win32' ? 'py' : 'python3',
  [...(process.platform === 'win32' ? ['-3'] : []), ...args], { windowsHide: true, ...options });

function plan(mode = 'mesh-solve') {
  const source = { path: 'C:\\Cases\\original.sim', sha256: 'a'.repeat(64), size_bytes: 100 };
  return { id: randomUUID(), mode, source,
    resources: { cores: 48, ram_gib: 256, hours: 2 }, target_iterations: 1000,
    mesh_operations: mode === 'solve' ? [] : ['Automated Mesh'], ...runFields(mode, source) };
}

for (const mode of ['mesh-only', 'mesh-solve', 'solve']) {
  test(`builds immutable ${mode} package without changing the plan`, () => {
    const input = plan(mode);
    const before = structuredClone(input);
    Object.freeze(input.source); Object.freeze(input.resources); Object.freeze(input.mesh_operations); Object.freeze(input);
    const files = buildPackage(input);
    assert.deepEqual(input, before);
    assert.ok(Object.isFrozen(files));
    assert.ok(!('input.sim' in files));
    assert.equal(files['input.sha256'], 'a'.repeat(64)+'  input.sim\n');
    assert.match(files['job.sh'], /--cpus-per-task=48/);
    assert.match(files['job.sh'], /--mem=256G/);
    assert.match(files['job.sh'], /--time=02:00:00/);
    assert.match(files['job.sh'], /-mpi openmpi40/);
    assert.doesNotMatch(files['job.sh'], /flexiblaslib|C:\\Cases/);
    assert.match(files['run.properties'], new RegExp(`mode=${mode}\\n`));
    const metadata = JSON.parse(files['plan.json']);
    assert.equal(metadata.target_iterations, mode === 'mesh-only' ? 0 : 1000);
    assert.equal(metadata.engineering_accepted, false);
    assert.equal(files['mesh-operations.txt'], mode === 'solve' ? '' : 'Automated Mesh\n');
    const manifest = JSON.parse(files['package-manifest.json']);
    for (const [name, hash] of Object.entries(manifest.files)) {
      assert.equal(createHash('sha256').update(files[name]).digest('hex'), hash, name);
    }
  });
}

test('rejects unbounded or injectable execution parameters', () => {
  for (const change of [
    p => p.id = '../../escape', p => p.mode = 'solve; rm -rf /',
    p => p.resources.cores = '48; touch bad', p => p.resources.cores = 193,
    p => p.resources.ram_gib = 751, p => p.resources.ram_gib = 1.5,
    p => p.resources.hours = Infinity, p => p.resources.hours = 24.01,
    p => p.target_iterations = 0, p => p.target_iterations = '1000\nother=bad',
    p => p.source.sha256 = 'x'.repeat(64), p => p.source.size_bytes = -1,
    p => p.source.path = 'relative.sim', p => p.source.path = 'C:\\a\n.sim',
    p => p.mesh_operations = [], p => p.mesh_operations = ['Automated Mesh', 'Automated Mesh'],
    p => p.mesh_operations = ['Automated Mesh\nInjected'], p => p.mesh_operations = Array(21).fill('x'),
  ]) {
    const input = plan(); change(input);
    assert.throws(() => buildPackage(input), TypeError);
  }
  assert.throws(() => buildPackage({ ...plan('solve'), mesh_operations: ['Automated Mesh'] }), TypeError);
});

test('mesh walltime admission matches the Python hashing reserve and leaves at least 60 STAR seconds (360 for mesh-solve)', () => {
  const rate = 150 * 1024 ** 2, floor = 32 * 1024 ** 3;
  const cases = [];
  for (const mode of ['mesh-only', 'mesh-solve']) {
    for (const bytes of [100, rate - 1, rate, rate + 1, floor, 40 * 1024 ** 3]) {
      const reserve = 120 + Math.ceil((bytes + Math.max(bytes, floor)) / rate);
      // A mesh-solve job also needs the runner's 300 s solve-launch threshold after a 60 s meshing floor.
      const need = mode === 'mesh-solve' ? 360 : 60;
      for (const starSeconds of [0, 1, 59, 59.75, 60, 60.25, 359, 359.75, 360, 360.25].filter(value => value <= need + 0.25)) {
        const input = plan(mode);
        input.source.size_bytes = bytes;
        input.resources.hours = (reserve + starSeconds) / 3600;
        cases.push(input);
        if (starSeconds < need) {
          assert.throws(() => buildPackage(input), { name: 'MeshWalltimeError', code: 'mesh_walltime_too_short',
            message: mode === 'mesh-solve'
              ? `Mesh walltime too short: allow at least ${reserve + 360} seconds (${reserve} seconds reserved for post-run hashing, at least 60 seconds for the meshing session and 300 seconds the solve session needs before it can start, about twice the measured full-car restart). Increase the time limit.`
              : `Mesh walltime too short: allow at least ${reserve + 60} seconds (${reserve} seconds reserved for post-run hashing plus at least 60 seconds for STAR). Increase the time limit.` });
        } else {
          assert.equal(JSON.parse(buildPackage(input)['plan.json']).resources.hours, input.resources.hours);
        }
      }
    }
  }
  const runner = runPython(['-c', `import json,sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import run_job
plans = json.load(sys.stdin)
print(json.dumps(dict(rate=run_job.HASH_BYTES_PER_SECOND, floor=run_job.MESHED_OUTPUT_FLOOR_BYTES, launch=run_job.SOLVE_LAUNCH_MIN_SECONDS,
    walls=[run_job.star_wall_seconds(p, None, 0) for p in plans])))`,
  fileURLToPath(new URL('../templates/', import.meta.url))], { input: JSON.stringify(cases), encoding: 'utf8', timeout: 10000 });
  assert.equal(runner.status, 0, runner.stderr);
  const actual = JSON.parse(runner.stdout);
  assert.equal(actual.rate, rate);
  assert.equal(actual.floor, floor);
  assert.equal(actual.launch, SOLVE_LAUNCH_MIN_SECONDS, 'admission and runner solve-launch thresholds agree');
  for (const [index, input] of cases.entries()) {
    const reserve = 120 + Math.ceil((input.source.size_bytes + Math.max(input.source.size_bytes, floor)) / rate);
    const expected = Math.floor(input.resources.hours * 3600) - reserve;
    assert.equal(actual.walls[index], Math.max(1, expected), `runner reserve drift for ${JSON.stringify(input.resources)}`);
  }
  // A saved-mesh solve needs time to hash, start STAR and load the file before it can iterate.
  const solve = plan('solve'); solve.resources.hours = 0.01;
  assert.throws(() => buildPackage(solve), /Solve walltime too short: allow at least 421 seconds/);
  solve.resources.hours = 421 / 3600;
  assert.doesNotThrow(() => buildPackage(solve));
  const huge = plan(); huge.source.size_bytes = Number.MAX_SAFE_INTEGER; huge.resources.hours = 24;
  assert.throws(() => buildPackage(huge), /Mesh walltime too short/);
});

test('selected CPU or GPU allocation and normalized Fir identity bind the generated package', () => {
  for (const account of ['def-yourpi_cpu', 'def-yourpi_gpu']) {
    const input = { ...plan(), account, fir_account: 'alice' };
    const files = buildPackage(input);
    assert.match(files['job.sh'], new RegExp(`#SBATCH --account=${account}\\n`));
    const normalized = JSON.parse(files['plan.json']);
    assert.equal(normalized.account, account);
    assert.equal(normalized.fir_account, 'alice');
    assert.doesNotMatch(files['job.sh'], /cfdreader/);
    assert.equal(input.account, account);
  }
  for (const account of ['other-account', 'def-yourpi_gpu\n#SBATCH --exclusive', 'def-yourpi_cpu;id', '']) {
    assert.throws(() => buildPackage({ ...plan(), account }));
  }
  for (const fir_account of ['alice@other', 'Alice', 'alice;id', 'alice\n']) assert.throws(() => buildPackage({ ...plan(), fir_account }));
});

test('operation labels and original paths remain data, never Java/shell source', () => {
  const input = plan();
  input.source.path = 'C:\\Cases\\a $(touch DO_NOT_EXECUTE).sim';
  input.mesh_operations = ['Offset "quoted" $(DO_NOT_EXECUTE)'];
  const files = buildPackage(input);
  assert.match(files['mesh-operations.txt'], /DO_NOT_EXECUTE/);
  assert.match(files['plan.json'], /DO_NOT_EXECUTE/);
  assert.doesNotMatch(files['job.sh']+files['FirRun.java'], /DO_NOT_EXECUTE/);
});

test('macro retains safe mesh dependency checks and checkpoints before fresh solve', () => {
  const macro = buildPackage(plan())['FirRun.java'];
  assert.match(macro, /star\.surfacetools\.OffsetPartsOperation/);
  assert.match(macro, /op\.hasEmptyInput\(\)/);
  assert.match(macro, /volumeOperations != 1/);
  assert.match(macro, /producer\.isDirty\(\).*part\.needsUpdate\(\).*part\.isPartEmpty\(\)/);
  assert.ok(macro.indexOf('save("meshed.sim")') < macro.indexOf('if(mode.equals("mesh-solve")){sim.getSolution().initializeSolution()'));
  assert.ok(macro.indexOf('SavedStateContract.requireReviewed(') < macro.indexOf('sim.getSolution().clearSolution()'));
  assert.ok(macro.indexOf('!reviewed.physicsReady') < macro.indexOf('sim.getSolution().clearSolution()'));
  const solve = macro.slice(macro.indexOf('if(mode.equals("solve")) {'), macro.indexOf('} else {\n      if(names.isEmpty()'));
  const fresh = solve.indexOf('if(solutionPolicy.equals("fresh")) {');
  assert.ok(fresh >= 0);
  assert.doesNotMatch(solve.slice(0, fresh), /clearSolution\(|initializeSolution\(|clearGeneratedMeshes\(|\.execute\(/);
  assert.ok(solve.indexOf('clearSolution()') > fresh);
  assert.ok(solve.indexOf('initializeSolution()') > fresh);
  assert.match(macro, /after!=before\+1/);
  assert.match(macro, /Non-positive or non-finite cell volume/);
  assert.match(macro, /quality_accepted\\":false/);
  assert.match(macro, /a\.setAutoSaveBatch\(false\)/);
  assert.match(macro, /Files\.isSameFile\(staged,original\)/);
});

test('generated Java properties and reviewed plan agree for every mode, saved-mesh policy and target interpretation', () => {
  const choices = [{ mode: 'mesh-only' }, ...['absolute', 'additional'].flatMap(kind => [
    { mode: 'mesh-solve', policy: 'fresh', kind }, { mode: 'solve', policy: 'fresh', kind }, { mode: 'solve', policy: 'resume', kind }])];
  for (const choice of choices) {
    const input = plan(choice.mode);
    const state = savedState({ source_sha256: input.source.sha256, cells: 123, saved_iteration: 1000, initialized: false });
    const request = { mode: choice.mode, ...(choice.policy ? { solution_policy: choice.policy, iteration_kind: choice.kind,
      iteration_value: choice.kind === 'absolute' ? 3000 : 2000 } : {}) };
    Object.assign(input, { saved_state: state }, normalizeRunRequest(request, state, input.source.sha256));
    const files = buildPackage(input);
    const reviewed = JSON.parse(files['plan.json']);
    const properties = Object.fromEntries(files['run.properties'].trim().split('\n').map(line => {
      const index = line.indexOf('='); return [line.slice(0, index), line.slice(index + 1)];
    }));
    assert.equal(properties['solution.policy'], reviewed.solution_policy);
    assert.equal(Number(properties['target.iterations']), reviewed.target_iterations);
    assert.equal(Number(properties['start.iteration']), reviewed.start_iteration);
    assert.equal(Number(properties['additional.iterations']), reviewed.additional_iterations);
    assert.equal(properties['iteration.kind'], reviewed.iteration_request?.kind ?? 'none');
    assert.equal(Number(properties['iteration.value']), reviewed.iteration_request?.value ?? 0);
    assert.equal(properties['source.sha256'], reviewed.saved_state.source_sha256);
    assert.equal(Number(properties['state.iteration']), reviewed.saved_state.saved_iteration);
    assert.equal(Number(properties['state.cells']), reviewed.saved_state.cells);
    assert.equal(properties['state.representation.class'], reviewed.saved_state.representation_class);
    assert.equal(properties['state.representation.name'], reviewed.saved_state.representation_name);
    assert.equal(properties['state.compatibility.sha256'], reviewed.saved_state.compatibility_sha256);
    assert.equal(properties['state.helper.sha256'], reviewed.saved_state.helper_sha256);
    assert.equal(properties['star.build'], reviewed.saved_state.star_build);
    assert.equal(properties['state.physics.ready'], String(reviewed.saved_state.physics_ready));
  }
});

test('generated shell and Python helpers compile without running STAR', t => {
  const files = buildPackage(plan());
  const bash = process.platform === 'win32' ? path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Git', 'bin', 'bash.exe') : 'bash';
  const shell = spawnSync(bash, ['-n'], { input: files['job.sh'], encoding: 'utf8', windowsHide: true });
  if (shell.error?.code === 'ENOENT') t.skip('Bash unavailable');
  else assert.equal(shell.status, 0, shell.stderr);
  for (const name of ['guard.py', 'run_job.py', 'monitoring.py', 'monitoring_access.py', 'resource_usage.py']) {
    const result = runPython(['-c', 'import sys; compile(sys.stdin.read(), "template", "exec")'], { input: files[name], encoding: 'utf8' });
    assert.equal(result.status, 0, `${name}: ${result.stderr}`);
  }
});

test('STAR keeps its own core binding only on a whole node and turns it off in a partial-node cpuset', async t => {
  // Job 1816638: STAR's default binding stacked 160 ranks on 16 cores of a shared node.
  const shell = buildPackage(plan())['job.sh'];
  const launch = shell.indexOf('run_job.py" starccm+');
  assert.match(shell.slice(launch), /^run_job\.py" starccm\+ -power -noretry -licpath "\$CDLMD_LICENSE_FILE" \\\n -np "\$SLURM_CPUS_PER_TASK" -mpi openmpi40 -cpubind "\$star_cpubind" -machinefile "\$work_dir\/machinefile" \\\n/);
  assert.equal(shell.match(/-cpubind/g).length, 1);
  const first = shell.indexOf('cpus_allowed="$(');
  const last = shell.indexOf('\n', shell.indexOf("printf 'STAR_CPUBIND="));
  assert.ok(shell.indexOf('export OMP_NUM_THREADS=1') < first && first < last && last < launch);
  const select = shell.slice(first, last + 1);
  assert.equal(select, [
    'cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"',
    'cpus_online="$(getconf _NPROCESSORS_ONLN)"',
    'star_cpubind=bandwidth',
    'if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi',
    `printf 'STAR_CPUBIND=%s cpus_allowed=%s cpus_online=%s\\n' "$star_cpubind" "$cpus_allowed" "$cpus_online"`, ''].join('\n'));
  const bash = process.platform === 'win32' ? path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Git', 'bin', 'bash.exe') : 'bash';
  const directory = await mkdtemp(path.join(os.tmpdir(), 'fir-cpubind-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  // Fake nproc mimics coreutils: OMP_NUM_THREADS would cap it at 1 if not unset.
  await writeFile(path.join(directory, 'nproc'), '#!/bin/sh\nif [ -n "${OMP_NUM_THREADS:-}" ]; then echo "$OMP_NUM_THREADS"; else echo "$FAKE_ALLOWED"; fi\n', { mode: 0o755 });
  await writeFile(path.join(directory, 'getconf'), '#!/bin/sh\necho "$FAKE_ONLINE"\n', { mode: 0o755 });
  await writeFile(path.join(directory, 'select.sh'), `set -euo pipefail\nexport PATH="$PWD:$PATH" OMP_NUM_THREADS=1\n${select}`);
  for (const [allowed, online, expected] of [[160, 192, 'off'], [128, 192, 'off'], [192, 192, 'bandwidth']]) {
    const result = spawnSync(bash, ['select.sh'], { cwd: directory, encoding: 'utf8', windowsHide: true, timeout: 30000,
      env: { ...process.env, FAKE_ALLOWED: String(allowed), FAKE_ONLINE: String(online) } });
    if (result.error?.code === 'ENOENT') { t.skip('Bash unavailable'); return; }
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stdout, `STAR_CPUBIND=${expected} cpus_allowed=${allowed} cpus_online=${online}\n`);
  }
});

test('packaged solver history creates and shares the log before compute without new release paths', async () => {
  const files = buildPackage(plan());
  const shell = files['job.sh'];
  const create = shell.indexOf('"star.log"), "x").close()');
  const share = shell.indexOf('python3 "$PACKAGE_DIR/monitoring_access.py" --results');
  assert.match(shell, /\nshare_monitoring=no\nif test "\$share_monitoring" = yes; then\n  python3 /);
  assert.ok(create > shell.indexOf('trap finish EXIT'));
  assert.ok(share > create);
  assert.ok(shell.indexOf('module load') > share);
  assert.match(files['run_job.py'], /job\['log'\] = open_solver_log\(out\)/);
  assert.match(files['monitoring_access.py'], /solver_log_acl/);
});

async function fixture(t, mode, stateOverrides = {}) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'fir-package-synthetic-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const bytes = Buffer.from('synthetic fixture, not CFD');
  const input = plan(mode);
  input.source.sha256 = createHash('sha256').update(bytes).digest('hex');
  input.saved_state.source_sha256 = input.source.sha256;
  Object.assign(input.saved_state, stateOverrides);
  input.source.size_bytes = bytes.length;
  const files = buildPackage(input);
  await Promise.all(Object.entries(files).map(([name, text]) => writeFile(path.join(root, name), text)));
  await writeFile(path.join(root, 'input.sim'), bytes);
  const guard = (command, extra = {}, args = []) => runPython([path.join(root, 'guard.py'), command, ...args], { cwd: root, env: { ...process.env, ...extra }, encoding: 'utf8' });
  return { root, input, guard };
}

test('input before and after evidence is byte-identical while hash timing is recorded separately', async t => {
  const f = await fixture(t, 'solve');
  const out = path.join(f.root, 'results'); await mkdir(out);
  const before = f.guard('input', { FIR_RESULTS: out });
  assert.equal(before.status, 0, before.stderr);
  const timingPath = path.join(out, 'input-hash-timing.json');
  const beforeTiming = await readFile(timingPath, 'utf8');
  const after = f.guard('input', { FIR_RESULTS: out });
  assert.equal(after.status, 0, after.stderr);
  assert.equal(after.stdout, before.stdout, 'job.template.sh compares these exact bytes with cmp -s');
  assert.equal(Object.hasOwn(JSON.parse(before.stdout), 'sha256_seconds'), false);
  assert.equal(await readFile(timingPath, 'utf8'), beforeTiming, 'the uncached before-job timing survives');
  const afterTiming = await readFile(path.join(out, 'input-hash-timing.after.json'), 'utf8');
  for (const timing of [JSON.parse(beforeTiming), JSON.parse(afterTiming)]) {
    assert.ok(timing.sha256_seconds >= 0);
    assert.equal(timing.sha256_bytes, f.input.source.size_bytes);
  }
});

test('runtime guards reject changed source and changed package bytes', async t => {
  const f = await fixture(t, 'solve');
  assert.equal(f.guard('input').status, 0);
  assert.equal(f.guard('package').status, 0);
  await writeFile(path.join(f.root, 'input.sim'), 'changed source');
  assert.notEqual(f.guard('input').status, 0);
  await writeFile(path.join(f.root, 'FirRun.java'), 'changed macro');
  assert.notEqual(f.guard('package').status, 0);
});

test('package preflight rejects semantic state/build/arithmetic tampering even when its file hashes are resealed', async t => {
  const f = await fixture(t, 'solve');
  for (const change of [p => delete p.saved_state, p => p.saved_state.star_build = 'wrong-build',
    p => p.saved_state.source_sha256 = 'e'.repeat(64), p => p.saved_state.helper_sha256 = 'e'.repeat(64),
    p => p.solution_policy = 'fresh', p => p.target_iterations = 10000001, p => p.additional_iterations += 1,
    p => p.saved_state.physics_ready = false]) {
    const changed = structuredClone(f.input); change(changed);
    await writeFile(path.join(f.root, 'plan.json'), JSON.stringify(changed));
    const manifest = JSON.parse(await readFile(path.join(f.root, 'package-manifest.json'), 'utf8'));
    manifest.files['plan.json'] = createHash('sha256').update(await readFile(path.join(f.root, 'plan.json'))).digest('hex');
    await writeFile(path.join(f.root, 'package-manifest.json'), JSON.stringify(manifest));
    assert.notEqual(f.guard('package').status, 0);
  }
});

test('mesh-only package with explicit absent physics passes preflight without permitting a solve', async t => {
  const f = await fixture(t, 'mesh-only', { physics_ready: false, compatibility_entries: 3 });
  assert.equal(f.guard('package').status, 0);
  const value = JSON.parse(await readFile(path.join(f.root, 'plan.json'), 'utf8'));
  assert.equal(value.saved_state.physics_ready, false);
  for (const mode of ['solve', 'mesh-solve']) {
    const input = plan(mode);
    assert.throws(() => buildPackage({ ...input, saved_state: { ...value.saved_state, source_sha256: input.source.sha256 } }), /assigned physics/);
  }
});

test('properties divergence and duplicate keys are rejected before STAR even with resealed package hashes', async t => {
  const f = await fixture(t, 'solve');
  const original = await readFile(path.join(f.root, 'run.properties'), 'utf8');
  for (const changed of [original.replace('solution.policy=resume', 'solution.policy=fresh'),
    original.replace('target.iterations=1000', 'target.iterations=2000'), original + 'solution.policy=resume\n']) {
    await writeFile(path.join(f.root, 'run.properties'), changed);
    const manifest = JSON.parse(await readFile(path.join(f.root, 'package-manifest.json'), 'utf8'));
    manifest.files['run.properties'] = createHash('sha256').update(changed).digest('hex');
    await writeFile(path.join(f.root, 'package-manifest.json'), JSON.stringify(manifest));
    const result = f.guard('package');
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /Run properties differ|Ambiguous run properties/);
  }
});

for (const mode of ['mesh-only', 'mesh-solve', 'solve']) {
  test(`${mode} completion needs exact final iteration and preserved input evidence`, async t => {
    const f = await fixture(t, mode);
    const out = path.join(f.root, 'results'); await mkdir(out);
    const before = f.guard('input').stdout;
    await writeFile(path.join(out, 'input.before.json'), before);
    const observed=JSON.parse(before);
    assert.equal(Object.hasOwn(observed, 'sha256_seconds'), false);
    assert.equal(observed.size_bytes,f.input.source.size_bytes);
    // Keep Python's nanosecond integer exact; JS JSON round-tripping can round it.
    const after=f.guard('input').stdout;
    assert.equal(after, before);
    await writeFile(path.join(out, 'input.after.json'), after);
    const file = mode === 'mesh-only' ? 'meshed.sim' : 'result.sim';
    const evidence = { state: 'completed', plan_id: f.input.id, mode, iteration: mode === 'mesh-only' ? 0 : 1000,
      cells: 10, file, input_sha256: f.input.source.sha256, quality_accepted: false, solution_policy: f.input.solution_policy,
      start_iteration: f.input.start_iteration, saved_iteration: f.input.saved_state.saved_iteration,
      compatibility_sha256: f.input.saved_state.compatibility_sha256, star_build: f.input.saved_state.star_build };
    await writeFile(path.join(out, file), 'synthetic saved checkpoint');
    if (mode !== 'solve') await writeFile(path.join(out, 'mesh-summary.json'), JSON.stringify({ operations: f.input.mesh_operations, quality_accepted: false, input_sha256: f.input.source.sha256, iteration: 0 }));
    await writeFile(path.join(out, 'complete.json'), JSON.stringify({ ...evidence, iteration: evidence.iteration + 1 }));
    assert.notEqual(f.guard('complete', { FIR_RESULTS: out }).status, 0);
    await writeFile(path.join(out, 'complete.json'), JSON.stringify(evidence));
    const completion=f.guard('complete', { FIR_RESULTS: out });
    assert.equal(completion.status, 0, completion.stderr);
    const completed = JSON.parse(await readFile(path.join(out, 'job-complete'), 'utf8'));
    assert.equal(completed.source_guard_passed, true);
    assert.equal(completed.input_sha256, f.input.source.sha256);
    assert.equal(completed.output_sha256, createHash('sha256').update('synthetic saved checkpoint').digest('hex'));
    assert.equal(completed.output_name, file);
    // complete.json mirrors lineage only; guard assertions stay in job-complete.
    const { result_bytes: ignoredBytes, source_guard_passed: ignoredGuard, ...mirrored } = completed;
    assert.deepEqual(JSON.parse(await readFile(path.join(out, 'complete.json'), 'utf8')), mirrored);
    if (mode === 'mesh-only') {
      const summary = JSON.parse(await readFile(path.join(out, 'mesh-summary.json'), 'utf8'));
      assert.equal(summary.output_sha256, completed.output_sha256);
      assert.equal(summary.output_name, file);
    }
    // Inject an output-only read failure through the actual completion guard.
    // All input, numerical and package guards still run. No checkpoints hashed.
    const failure = runPython(['-c', `import sys,json
from pathlib import Path
from unittest.mock import patch
import guard
original=guard.digest
seen=[]
def unavailable(path):
    seen.append(path.name)
    if path.name==${JSON.stringify(file)}: raise OSError('PRIVATE output path')
    return original(path)
sys.argv=['guard.py','complete']
with patch.object(guard,'digest',side_effect=unavailable): guard.main()
assert [name for name in seen if name.endswith('.sim')]==[${JSON.stringify(file)}], seen
`], { cwd: f.root, env: { ...process.env, FIR_RESULTS: out }, encoding: 'utf8' });
    assert.equal(failure.status, 0, failure.stderr);
    const failedHash = JSON.parse(await readFile(path.join(out, 'complete.json'), 'utf8'));
    assert.equal(failedHash.state, 'completed');
    assert.equal(failedHash.output_sha256, null);
    assert.equal(failedHash.output_name, file);
    assert.equal(failedHash.output_sha256_reason, 'hash-unavailable');
    assert.doesNotMatch(JSON.stringify(failedHash), /PRIVATE/);
    const failedComplete = JSON.parse(await readFile(path.join(out, 'job-complete'), 'utf8'));
    assert.equal(failedComplete.source_guard_passed, true);
    for (const key of ['output_name', 'output_sha256', 'output_sha256_reason']) assert.equal(failedComplete[key], failedHash[key]);
    // A failure mirroring lineage into complete.json/mesh-summary.json (for
    // example a full quota) must not suppress the authoritative job-complete.
    await writeFile(path.join(out, 'complete.json'), JSON.stringify(evidence));
    await rm(path.join(out, 'job-complete'), { force: true });
    const mirrorFailure = runPython(['-c', `import sys
import guard
original=guard.atomic_json
def unavailable(path,payload):
    if path.name!='job-complete': raise OSError('PRIVATE quota')
    return original(path,payload)
guard.atomic_json=unavailable
sys.argv=['guard.py','complete']
guard.main()
`], { cwd: f.root, env: { ...process.env, FIR_RESULTS: out }, encoding: 'utf8' });
    assert.equal(mirrorFailure.status, 0, mirrorFailure.stderr);
    const authority = JSON.parse(await readFile(path.join(out, 'job-complete'), 'utf8'));
    assert.equal(authority.source_guard_passed, true);
    assert.equal(authority.output_sha256, completed.output_sha256);
    assert.equal(JSON.parse(await readFile(path.join(out, 'complete.json'), 'utf8')).output_sha256, undefined);
    assert.equal(f.guard('status', { FIR_RESULTS: out }, ['0']).status, 0);
    assert.equal(JSON.parse(await readFile(path.join(out, 'monitoring/status.json'), 'utf8')).state, 'finished');
    for (const change of [v => v.solution_policy = 'unknown', v => v.saved_iteration += 1,
      v => v.start_iteration += 1, v => v.compatibility_sha256 = 'e'.repeat(64), v => v.star_build = 'wrong-build']) {
      const wrong = structuredClone(evidence); change(wrong);
      await writeFile(path.join(out, 'complete.json'), JSON.stringify(wrong));
      assert.notEqual(f.guard('complete', { FIR_RESULTS: out }).status, 0);
    }
    await writeFile(path.join(out, 'complete.json'), JSON.stringify(evidence));
    await writeFile(path.join(out, 'input.after.json'), '{}');
    assert.notEqual(f.guard('complete', { FIR_RESULTS: out }).status, 0);
    assert.equal(f.guard('status', { FIR_RESULTS: out }, ['1']).status, 0);
    assert.equal(JSON.parse(await readFile(path.join(out, 'monitoring/status.json'), 'utf8')).state, 'failed');
  });
}

test('normal process exit cannot publish finished before completion guards', async t => {
  const f = await fixture(t, 'solve');
  const out = path.join(f.root, 'results'); await mkdir(out);
  assert.equal(f.guard('status', { FIR_RESULTS: out }, ['0']).status, 0);
  assert.equal(JSON.parse(await readFile(path.join(out, 'monitoring/status.json'), 'utf8')).state, 'failed');
  const source = buildPackage(plan())['run_job.py'];
  assert.match(source, /state'\] = 'validating' if success/);
});


test('future wrapper supplies four explicit native reports to its real collector', async t => {
  const f = await fixture(t, 'solve');
  const program = `import json,os,tempfile
from unittest.mock import patch
from pathlib import Path
import run_job
received=[]
original=run_job.Collector
def collect(*args):
    received.append(args[3])
    return original(*args)
class Resources:
    def __init__(self,*args): pass
    def sample(self): pass
with tempfile.TemporaryDirectory() as out:
    os.environ.update(FIR_RESULTS=out,SLURM_JOB_ID='123',LM_PROJECT='fixture-project',CDLMD_LICENSE_FILE='fixture-license')
    with patch.object(run_job,'Collector',collect), patch.object(run_job,'ResourceUsage',Resources), patch.object(run_job.subprocess,'Popen',side_effect=OSError):
        try: run_job.run(['never-started'])
        except SystemExit: pass
    assert len(received)==1
    collector=original(Path(out),'123',forces=received[0])
    collector.consume('Iteration Full_Car_Downforce (N) Total_Car_Drag (N) Full_Car_Cl Full_Car_Cd Unknown_Drag (N)')
    collector.consume('1 -20 3 -.5 .1 999')
    for name,value in [('Full_Car_Downforce','-21'),('Total_Car_Drag','4'),('Full_Car_Cl','-.6'),('Full_Car_Cd','.2')]:
        collector.consume('FIR_REPORT: iteration=100 name='+name+' value='+value)
    collector.publish()
    data=json.loads((Path(out)/'monitoring'/'status.json').read_text())
    print(json.dumps(data['series']))
`;
  const result = runPython(['-c', program], { cwd: f.root, encoding: 'utf8', windowsHide: true });
  assert.equal(result.status, 0, result.stderr);
  const series = JSON.parse(result.stdout);
  assert.deepEqual(series.map(item => [item.name, item.unit, item.points]), [
    ['Full_Car_Downforce', 'N', [[1,-20],[100,-21]]],
    ['Total_Car_Drag', 'N', [[1,3],[100,4]]],
    ['Full_Car_Cl', '1', [[1,-.5],[100,-.6]]],
    ['Full_Car_Cd', '1', [[1,.1],[100,.2]]],
  ]);
  assert.equal(buildPackage(plan())['run.properties'].includes('checkpoint.every=100\n'), true);
});

test('final output hashing streams 8 MiB chunks and detects unstable saves', () => {
  const template = path.resolve(import.meta.dirname, '../templates');
  const result = runPython(['-c', `import sys,hashlib,tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
import guard
with tempfile.TemporaryDirectory() as root:
    path=Path(root)/'result.sim'
    assert guard.output_lineage(path)['output_sha256_reason']=='file-missing'
    assert guard.output_lineage(Path(root))['output_sha256_reason']=='not-regular-file'
    for data in (b'',b'fixture',b'x'*(8*1024*1024+7)):
        path.write_bytes(data)
        lineage=guard.output_lineage(path)
        assert lineage.pop('output_sha256_seconds')>=0
        assert lineage.pop('output_sha256_bytes')==len(data)
        assert lineage==dict(output_name='result.sim',output_sha256=hashlib.sha256(data).hexdigest())
    original_open=Path.open
    reads=[]
    class Stream:
        def __enter__(self):
            self.stream=original_open(path,'rb')
            return self
        def __exit__(self,*args): self.stream.close()
        def read(self,count):
            reads.append(count)
            return self.stream.read(count)
    with patch.object(Path,'open',return_value=Stream()):
        assert guard.output_lineage(path)['output_sha256']==hashlib.sha256(data).hexdigest()
    assert len(reads)>=3 and set(reads)=={8*1024*1024}, reads
    original_digest=guard.digest
    def changed(path):
        value=original_digest(path)
        path.write_bytes(b'changed')
        return value
    with patch.object(guard,'digest',side_effect=changed):
        result=guard.output_lineage(path)
    assert result['output_sha256'] is None and result['output_sha256_reason']=='file-changed'
    with patch.object(guard,'digest',side_effect=PermissionError('PRIVATE')):
        result=guard.output_lineage(path)
    assert result==dict(output_name='result.sim',output_sha256=None,output_sha256_reason='hash-unavailable')
`, template], { encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr || String(result.error));
});


test('Slurm comment directive is one quoted JSON argument without shell interpolation', () => {
  for (const [mode, kind] of [['mesh-only','mesh'], ['mesh-solve','mesh+solve'], ['solve','resume']]) {
    const input = plan(mode); input.run_name = 'Speed sweep (20)';
    const job = buildPackage(input)['job.sh'];
    const line = job.split('\n').find(line => line.startsWith('#SBATCH --comment='));
    const parsed = runPython(['-c', 'import json,shlex,sys;print(json.dumps(shlex.split(sys.argv[1])))', line.slice(8)], {encoding:'utf8'});
    assert.equal(parsed.status, 0, parsed.stderr);
    const argv = JSON.parse(parsed.stdout);
    assert.equal(argv.length, 1);
    assert.deepEqual(JSON.parse(argv[0].slice('--comment='.length)), {aero:1, kind, source_job:null, run_name:'Speed sweep (20)'});
    assert.ok(Buffer.byteLength(argv[0].slice(10)) <= 200);
    input.run_name = "x'$(touch bad)";
    assert.throws(() => buildPackage(input), /run name/);
  }
});


test('run names accepted by launcher normalization remain usable in comments, slugs and plan metadata', () => {
  for (const name of ['  Speed test  ', 'Speed sweep (20)+', 'V10.2_final', 'a_b', 'my  run', '  '+ 'a'.repeat(40) +'  ']) {
    const normalized = validateRunName(name);
    const input = plan('solve'); input.run_name = normalized;
    const files = buildPackage(input);
    const commentLine = files['job.sh'].split('\n').find(line => line.startsWith('#SBATCH --comment='));
    const comment = JSON.parse(commentLine.slice("#SBATCH --comment='".length, -1));
    assert.equal(comment.run_name, normalized);
    assert.equal(JSON.parse(files['plan.json']).run_name, normalized);
    assert.match(files['job.sh'], /#SBATCH --job-name=aero-[a-z0-9][a-z0-9-]*-[0-9a-f]{8}\n/);
  }
  for (const run_name of ['  _ .-Speed test  ', '---', '.test', '-x', ' padded ']) {
    assert.throws(() => buildPackage({ ...plan('solve'), run_name }), /run name/);
  }
});


test('package guard agrees with launcher wall-time rounding for non-whole-minute hours (#321)', async t => {
  const bytes = Buffer.from('synthetic fixture, not CFD');
  const sha = createHash('sha256').update(bytes).digest('hex');
  for (const [hours, expectedSeconds] of [[0.66, 2400], [4.4, 15840], [1 / 3, 1200], [0.121, 480]]) {
    for (const deferred of [false, true]) {
      const root = await mkdtemp(path.join(os.tmpdir(), 'fir-wall-round-'));
      t.after(() => rm(root, { recursive: true, force: true }));
      const input = plan('solve');
      input.resources.hours = hours;
      input.source.sha256 = sha;
      input.source.size_bytes = bytes.length;
      if (deferred) {
        input.preflight_location = 'fir';
        input.saved_state = null;
        input.target_iterations = null;
        input.start_iteration = null;
        input.additional_iterations = null;
      } else {
        input.saved_state.source_sha256 = sha;
      }
      const files = buildPackage(input);
      assert.match(files['run.properties'], new RegExp(`^wall\\.seconds=${expectedSeconds}$`, 'm'));
      await Promise.all(Object.entries(files).map(([name, body]) => writeFile(path.join(root, name), body)));
      await writeFile(path.join(root, 'input.sim'), bytes);
      const checked = runPython([path.join(root, 'guard.py'), 'package'], { cwd: root, encoding: 'utf8' });
      assert.equal(checked.status, 0, `hours=${hours} deferred=${deferred}: ${checked.stderr}`);
    }
  }
});


test('job template traps SIGTERM separately, skips guard complete when signalled, and waits on run_job.py (#322)', () => {
  for (const nodes of [1, 2]) {
    const input = plan('solve');
    if (nodes === 2) { input.resources.nodes = 2; input.resources.cores = 192; }
    const shell = buildPackage(input)['job.sh'];
    assert.match(shell, /trap finish EXIT/);
    assert.match(shell, /trap on_term TERM/);
    assert.match(shell, /if test "\$code" -eq 0 && test "\$signalled" -eq 0; then\n\s+if ! python3 "\$PACKAGE_DIR\/guard\.py" complete;/);
    assert.match(shell, /kill -TERM "\$run_pid" 2>\/dev\/null \|\| true\n\s+wait "\$run_pid" 2>\/dev\/null \|\| true/);
    assert.match(shell, /-batch "\$work_dir\/FirRun\.java" "\$work_dir\/input\.sim" &\nrun_pid=\$!\nwait "\$run_pid"/);
  }
});
