// Opt-in cut-off cell removal: /api/plan input -> reviewed plan -> Fir package -> guard.
// The Java removal itself runs against fake STAR classes in fir-preflight-native.test.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import os from 'node:os';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { mkdtemp, writeFile, rm, realpath } from 'node:fs/promises';
import { createInspector } from '../lib/inspector.mjs';
import { buildPackage } from '../lib/fir-package.mjs';

const sha = text => createHash('sha256').update(text).digest('hex');
const runPython = (args, options) => spawnSync(process.platform === 'win32' ? 'py' : 'python3',
  [...(process.platform === 'win32' ? ['-3.11'] : []), ...args], { windowsHide: true, encoding: 'utf8', ...options });
const MESH_SOLVE = { mode: 'mesh-solve', cores: 48, ram_gib: 128, hours: 2, iteration_kind: 'additional', iteration_value: 20 };
const MESH_ONLY = { mode: 'mesh-only', cores: 48, ram_gib: 128, hours: 2 };
const SOLVE = { mode: 'solve', cores: 48, ram_gib: 128, hours: 2, solution_policy: 'fresh', iteration_kind: 'additional', iteration_value: 20 };

async function inspectorFixture(t) {
  const root = await realpath(await mkdtemp(path.join(os.tmpdir(), 'aero-cutoff-')));
  t.after(() => rm(root, { recursive: true, force: true }));
  const file = path.join(root, 'fresh.sim');
  await writeFile(file, 'fixture source');
  const inspector = await createInspector({ appDirectory: root, dataDirectory: path.join(root, 'data'), canonicalPath: file,
    candidateRoots: [root], runner: async () => { throw new Error('No STAR inspection in this test'); } });
  return { root, inspector };
}

async function packageGuard(t, files) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'aero-cutoff-package-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const write = async (name, text) => writeFile(path.join(root, name), text);
  await Promise.all(Object.entries(files).map(([name, text]) => write(name, text)));
  const reseal = async (name, text) => {
    await write(name, text);
    const manifest = JSON.parse(files['package-manifest.json']);
    manifest.files[name] = sha(text);
    await write('package-manifest.json', JSON.stringify(manifest));
  };
  const guard = () => runPython([path.join(root, 'guard.py'), 'package'], { cwd: root });
  return { root, guard, reseal };
}

test('remove_cutoff_cells is off unless requested and leaves plans and packages unchanged', async t => {
  const { inspector } = await inspectorFixture(t);
  for (const draft of [MESH_ONLY, MESH_SOLVE, SOLVE]) {
    const omitted = (await inspector.plan(draft)).plan;
    assert.equal('remove_cutoff_cells' in omitted, false);
    assert.doesNotMatch(omitted.stages.join('\n'), /cut-off/i);
    const files = buildPackage(omitted);
    assert.equal('remove_cutoff_cells' in JSON.parse(files['plan.json']), false);
    assert.doesNotMatch(files['run.properties'], /cutoff/);
    const { guard } = await packageGuard(t, files);
    assert.equal(guard().status, 0, guard().stderr);
  }
  // An explicit false is the same as leaving the field out.
  const off = (await inspector.plan({ ...MESH_SOLVE, remove_cutoff_cells: false })).plan;
  const omitted = (await inspector.plan(MESH_SOLVE)).plan;
  const strip = plan => ({ ...plan, id: null, created_at: null });
  assert.deepEqual(strip(off), strip(omitted));
});

test('remove_cutoff_cells carries from the /api/plan body into plan.json, run.properties and the guard', async t => {
  const { inspector } = await inspectorFixture(t);
  const { plan } = await inspector.plan({ ...MESH_SOLVE, remove_cutoff_cells: true });
  assert.equal(plan.remove_cutoff_cells, true);
  assert.deepEqual(plan.stages.slice(1, 4), ['Mesh', 'Save meshed.sim', 'Remove cut-off fluid cell groups from the private copy']);
  assert.equal(plan.stages[4], 'Initialize fresh solution');
  assert.deepEqual(await inspector.submissionPlan(plan.id), plan);

  const on = buildPackage(plan);
  assert.equal(JSON.parse(on['plan.json']).remove_cutoff_cells, true);
  assert.equal(on['run.properties'].match(/^mesh\.remove\.cutoff\.cells=true$/gm)?.length, 1);
  const off = buildPackage((({ remove_cutoff_cells, ...rest }) => rest)(plan));
  // Only the plan, its properties and their manifest differ; templates and helpers are identical.
  for (const name of Object.keys(on)) {
    if (['plan.json', 'run.properties', 'package-manifest.json'].includes(name)) assert.notEqual(on[name], off[name], name);
    else assert.equal(on[name], off[name], name);
  }
  assert.equal(on['run.properties'], off['run.properties'] + 'mesh.remove.cutoff.cells=true\n');
  assert.deepEqual(JSON.parse(on['plan.json']), { ...JSON.parse(off['plan.json']), remove_cutoff_cells: true });

  const packaged = await packageGuard(t, on);
  assert.equal(packaged.guard().status, 0, packaged.guard().stderr);
  // The property must match the reviewed plan exactly, in both directions.
  await packaged.reseal('run.properties', off['run.properties']);
  assert.match(packaged.guard().stderr, /Run properties differ/);
  const unrequested = await packageGuard(t, off);
  await unrequested.reseal('run.properties', on['run.properties']);
  assert.match(unrequested.guard().stderr, /Run properties differ/);
  for (const value of [{ mode: 'mesh-only', solution_policy: 'none', iteration_request: null }, { remove_cutoff_cells: 'true' }, { remove_cutoff_cells: false }]) {
    const tampered = await packageGuard(t, on);
    await tampered.reseal('plan.json', JSON.stringify({ ...JSON.parse(on['plan.json']), ...value }));
    assert.notEqual(tampered.guard().status, 0, JSON.stringify(value));
  }
});

test('remove_cutoff_cells is refused where it cannot apply', async t => {
  const { inspector } = await inspectorFixture(t);
  await assert.rejects(inspector.plan({ ...MESH_ONLY, remove_cutoff_cells: true }), /applies only to Mesh then solve \(mode mesh-solve\)/);
  await assert.rejects(inspector.plan({ ...SOLVE, remove_cutoff_cells: true }), /applies only to Mesh then solve \(mode mesh-solve\)/);
  for (const value of ['true', 1, null]) await assert.rejects(inspector.plan({ ...MESH_SOLVE, remove_cutoff_cells: value }), /must be true or false/);
  await assert.rejects(inspector.sweep({ run: { ...MESH_SOLVE, remove_cutoff_cells: true }, parameter: 'Speed', values: [1, 2] }), /single-run switch/);
  await assert.rejects(inspector.sweep({ run: { ...MESH_SOLVE, remove_cutoff_cells: false }, parameter: 'Speed', values: [1, 2] }), /single-run switch/);

  const { plan } = await inspector.plan({ ...MESH_SOLVE, remove_cutoff_cells: true });
  assert.throws(() => buildPackage({ ...plan, mode: 'mesh-only', solution_policy: 'none', iteration_request: null }), TypeError);
  assert.throws(() => buildPackage({ ...plan, remove_cutoff_cells: 'true' }), TypeError);
  assert.throws(() => buildPackage({ ...plan, remove_cutoff_cells: false }), TypeError);
});
