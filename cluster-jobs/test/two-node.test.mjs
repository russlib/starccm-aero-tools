import test from 'node:test';
import assert from 'node:assert/strict';
import os from 'node:os';
import path from 'node:path';
import { randomUUID, createHash } from 'node:crypto';
import { mkdtemp, writeFile, readFile, rm, realpath } from 'node:fs/promises';
import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { buildPackage, jobScript } from '../lib/fir-package.mjs';
import { createInspector } from '../lib/inspector.mjs';
import { caseMetadata } from '../lib/validation.mjs';
import { STAR_BUILD, STATE_HELPER_SHA256, SOLVE_DEFAULT_NODES, validateNodes, defaultNodes, billedCoreHours, billingWarnings, validateRunPlan, wallMinutes, slurmTimeLimit } from '../lib/run-policy.mjs';
import { runFields, savedState } from './fixtures.mjs';

// Nov 27 restarts of a 200 M cell full domain: 1 node x 192 ranks 9.96 s/iteration, 2 exclusive nodes x 192 ranks
// 3.85 s/iteration. A plan's cores and RAM are per node; 2 nodes always take whole 192-core nodes.
const TEMPLATE = readFileSync(new URL('../templates/job.template.sh', import.meta.url), 'utf8').replaceAll('\r\n', '\n');
const bash = process.platform === 'win32' ? path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Git', 'bin', 'bash.exe') : 'bash';
const FULL = { kind: 'full', reason: 'all full-domain conditions hold' };

function plan(mode = 'solve', resources = { cores: 192, ram_gib: 750, hours: 3.5 }) {
  const source = { path: 'C:\\Cases\\full.sim', sha256: 'b'.repeat(64), size_bytes: 58442651402 };
  return { id: randomUUID(), mode, source, resources: { ...resources }, target_iterations: 1000,
    mesh_operations: mode === 'solve' ? [] : ['Automated Mesh'], ...runFields(mode, source) };
}
const withNodes = (input, nodes) => ({ ...input, resources: { ...input.resources, nodes } });

test('a 1-node package is unchanged: explicit nodes 1 and an absent node count give identical files and the plain template', () => {
  assert.equal(jobScript(TEMPLATE, 1), TEMPLATE);
  for (const mode of ['mesh-only', 'mesh-solve', 'solve']) {
    for (const resources of [{ cores: 48, ram_gib: 256, hours: 2 }, { cores: 192, ram_gib: 750, hours: 8.5 }]) {
      const input = plan(mode, resources);
      const absent = buildPackage(input), one = buildPackage(withNodes(input, 1));
      assert.deepEqual(one, absent);
      const parsed = JSON.parse(absent['plan.json']);
      assert.deepEqual(parsed.resources, resources);
      assert.equal('nodes' in parsed.resources, false);
      // job.sh is the template with only its placeholders filled.
      const filled = absent['job.sh'];
      const pattern = new RegExp('^' + TEMPLATE.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/@@[A-Z_]+@@/g, '.*') + '$', 's');
      assert.match(filled, pattern);
      assert.match(filled, /#SBATCH --nodes=1\n/);
      assert.doesNotMatch(filled, /--exclusive|star_ranks|SRUN_CPUS_PER_TASK/);
      assert.match(filled, / -np "\$SLURM_CPUS_PER_TASK" /);
    }
  }
});

test('a 2-node package requests two exclusive 192-core nodes, per-node memory and every rank for STAR', () => {
  const input = withNodes(plan('mesh-solve'), 2);
  const files = buildPackage(input);
  const job = files['job.sh'];
  assert.match(job, /#SBATCH --nodes=2\n#SBATCH --exclusive\n#SBATCH --no-requeue\n#SBATCH --ntasks-per-node=1\n#SBATCH --cpus-per-task=192\n#SBATCH --mem=750G\n/);
  assert.match(job, /\ntest "\$\{SLURM_JOB_NUM_NODES:\?\}" -eq 2\ntest "\$\{SLURM_CPUS_PER_TASK:\?\}" -eq 192\ntest "\$\{SLURM_MEM_PER_NODE:\?\}" -ge \$\(\(750 \* 1024\)\)\n/);
  assert.match(job, /\nstar_ranks=\$\(\(SLURM_JOB_NUM_NODES \* SLURM_CPUS_PER_TASK\)\)\nexport SRUN_CPUS_PER_TASK="\$SLURM_CPUS_PER_TASK"\n/);
  assert.match(job, / -np "\$star_ranks" -mpi openmpi40 -cpubind "\$star_cpubind" -machinefile "\$work_dir\/machinefile" /);
  assert.doesNotMatch(job, /-np "\$SLURM_CPUS_PER_TASK"|-eq 1\n/);
  assert.equal(job.match(/-cpubind/g).length, 1);
  // Only the five multi-node edits differ from the 1-node script.
  const single = buildPackage({ ...input, resources: { ...input.resources, nodes: 1 } })['job.sh'];
  const removed = single.split('\n').filter(line => !job.split('\n').includes(line));
  assert.deepEqual(removed, ['#SBATCH --nodes=1', 'test "${SLURM_JOB_NUM_NODES:?}" -eq 1', 'test "$(wc -l < "$work_dir/machinefile")" -eq 1',
    ' -np "$SLURM_CPUS_PER_TASK" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile "$work_dir/machinefile" \\']);
  assert.deepEqual(JSON.parse(files['plan.json']).resources, { cores: 192, ram_gib: 750, hours: 3.5, nodes: 2 });
  const manifest = JSON.parse(files['package-manifest.json']);
  assert.equal(manifest.files['job.sh'], createHash('sha256').update(job).digest('hex'));
  const syntax = spawnSync(bash, ['-n'], { input: job, encoding: 'utf8', windowsHide: true });
  if (syntax.error?.code !== 'ENOENT') assert.equal(syntax.status, 0, syntax.stderr);
});

test('the machinefile must list each allocated node once with all its cores, and STAR gets their total', async t => {
  const job = buildPackage(withNodes(plan(), 2))['job.sh'];
  const start = job.indexOf('slurm_hl2hl.py');
  const checks = job.slice(start, job.indexOf('\n', job.indexOf("awk -F: -v expected")) + 1);
  const ranks = job.slice(job.indexOf('star_ranks='), job.indexOf('\n', job.indexOf("printf 'STAR_NODES=")) + 1);
  const directory = await mkdtemp(path.join(os.tmpdir(), 'fir-two-node-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  await writeFile(path.join(directory, 'slurm_hl2hl.py'), '#!/bin/sh\nprintf "$FAKE_MACHINES"\n', { mode: 0o755 });
  await writeFile(path.join(directory, 'run.sh'), `set -euo pipefail\nexport PATH="$PWD:$PATH"\nwork_dir="$PWD"\n${checks}${ranks}echo "SRUN=$SRUN_CPUS_PER_TASK"\n`);
  const run = machines => spawnSync(bash, ['run.sh'], { cwd: directory, encoding: 'utf8', windowsHide: true, timeout: 30000,
    env: { ...process.env, FAKE_MACHINES: machines, SLURM_JOB_NUM_NODES: '2', SLURM_CPUS_PER_TASK: '192' } });
  const good = run('fc20210:192\\nfc20225:192\\n');
  if (good.error?.code === 'ENOENT') { t.skip('Bash unavailable'); return; }
  assert.equal(good.status, 0, good.stderr);
  assert.equal(good.stdout, 'STAR_NODES=2 ranks=384 machinefile=fc20210:192 fc20225:192 \nSRUN=192\n');
  for (const bad of ['fc20210:192\\n', 'fc20210:192\\nfc20210:192\\n', 'fc20210:192\\nfc20225:96\\n', 'fc20210:192\\nfc20225:192\\nfc20226:192\\n']) {
    assert.notEqual(run(bad).status, 0, bad);
  }
});

test('node counts are 1 or 2, and 2 only as whole 192-core nodes, in requests, drafts and packages', () => {
  assert.equal(validateNodes(undefined, 48), 1);
  assert.equal(validateNodes(null, 48), 1);
  assert.equal(validateNodes(1, 48), 1);
  assert.equal(validateNodes(2, 192), 2);
  for (const [nodes, cores] of [[0, 192], [3, 192], ['2', 192], [1.5, 192], [true, 192], [2, 96], [2, 191]]) {
    assert.throws(() => validateNodes(nodes, cores), /Fir nodes|whole 192-core nodes/, `${nodes} x ${cores}`);
    assert.throws(() => buildPackage(withNodes(plan('solve', { cores, ram_gib: 750, hours: 1 }), nodes)), TypeError);
    assert.throws(() => validateRunPlan(withNodes(plan('solve', { cores, ram_gib: 750, hours: 1 }), nodes)));
  }
  assert.throws(() => buildPackage(withNodes(plan('solve', { cores: 192, ram_gib: 751, hours: 1 }), 2)), /memory/);
});

test('with SOLVE_DEFAULT_NODES at 1, the full-domain rule: 2 nodes by default only to solve a saved full-domain mesh above 150 M cells at 192 cores', () => {
  const inspection = (domain, cells) => ({ simulated_domain: domain, saved_state: { cells }, summary: { cells } });
  assert.equal(defaultNodes(inspection(FULL, 199_889_898), 192, 'solve', 1).nodes, 2);
  assert.match(defaultNodes(inspection(FULL, 199_889_898), 192, 'solve', 1).reason, /199,889,898/);
  // Meshing on 2 nodes is unverified: mesh-only and mesh-solve stay on 1 node unless chosen.
  for (const mode of ['mesh-solve', 'mesh-only', undefined]) {
    const sizing = defaultNodes(inspection(FULL, 199_889_898), 192, mode, 1);
    assert.equal(sizing.nodes, 1, String(mode));
    assert.match(sizing.reason, /2-node meshing not yet verified/);
  }
  assert.equal(defaultNodes(inspection(FULL, 150_000_000), 192, 'solve', 1).nodes, 1);
  assert.equal(defaultNodes(inspection(FULL, 199_889_898), 96, 'solve', 1).nodes, 1);
  assert.equal(defaultNodes(inspection({ kind: 'half', reason: '1 symmetry boundary(ies) on y=0' }, 199_889_898), 192, 'solve', 1).nodes, 1);
  assert.equal(defaultNodes(inspection(FULL, 0), 192, 'solve', 1).nodes, 1);
  assert.match(defaultNodes(inspection(FULL, 0), 192, 'solve', 1).reason, /no saved cell count/);
  assert.equal(defaultNodes({ simulated_domain: FULL, summary: { cells: 'unknown' } }, 192, 'solve', 1).nodes, 1);
  assert.equal(defaultNodes({ simulated_domain: FULL, summary: { cells: 180_000_000 } }, 192, 'solve', 1).nodes, 2);
  assert.equal(defaultNodes(null, 192, 'solve', 1).nodes, 1);
  // The read-only inspection cannot prove a full domain: a large undetermined mesh stays on 1 node, with a hint.
  const undetermined = { kind: 'undetermined', reason: 'car or fluid y bounds unreadable' };
  const hinted = defaultNodes(inspection(undetermined, 199_889_898), 192, 'solve', 1);
  assert.equal(hinted.nodes, 1);
  assert.match(hinted.reason, /^Domain not determined by the local inspection\. If this 199,889,898-cell mesh is a full domain, choose 2 nodes/);
  for (const [domain, cells, mode] of [[undetermined, 120_000_000, 'solve'], [undetermined, 199_889_898, 'mesh-solve'], [undefined, 199_889_898, 'solve']])
    assert.deepEqual(defaultNodes(inspection(domain, cells), 192, mode, 1).nodes, 1);
  assert.equal(defaultNodes(inspection(undetermined, 120_000_000), 192, 'solve', 1).reason, 'Domain not determined by the local inspection.');
});

test('every mesh-solve and solve defaults to 2 whole nodes at 192 cores, whatever the flow solver or domain; mesh-only stays on 1', () => {
  assert.equal(SOLVE_DEFAULT_NODES, 2);
  const HALF = { kind: 'half', reason: '1 symmetry boundary(ies) on y=0' };
  const inspections = [null, undefined, {}, { simulated_domain: HALF, summary: { cells: 93_500_000 } },
    { simulated_domain: FULL, saved_state: { cells: 199_889_898 }, summary: { cells: 199_889_898 } },
    ...['coupled', 'segregated', 'undetermined'].map(solver => ({ flow_solver: { solver, reason: 'r' }, summary: { cells: 93_500_000 } }))];
  for (const inspection of inspections) {
    assert.deepEqual(defaultNodes(inspection, 192, 'solve'), { nodes: 2, reason: '2 nodes: default for solves. Both 192-core nodes are held for the whole job.' });
    assert.deepEqual(defaultNodes(inspection, 192, 'mesh-solve'), { nodes: 2, reason: '2 nodes: default for solves. Both 192-core nodes are held for the whole job (mesh and solve).' });
    for (const mode of ['mesh-only', undefined]) assert.deepEqual(defaultNodes(inspection, 192, mode), defaultNodes(inspection, 192, mode, 1), String(mode));
    assert.equal(defaultNodes(inspection, 192, 'mesh-only').nodes, 1);
    // 2 nodes need whole 192-core nodes: fewer cores keep the default on 1 node rather than refusing the request.
    for (const mode of ['solve', 'mesh-solve'])
      assert.deepEqual(defaultNodes(inspection, 96, mode), { nodes: 1, reason: 'Solves default to 2 nodes, but 2 nodes need 192 cores per node.' });
  }
  // Billed core-hours shown with the default: both nodes for the whole time limit.
  assert.equal(billedCoreHours({ cores: 192, ram_gib: 725, hours: 12, nodes: defaultNodes(null, 192, 'solve').nodes }), 4608);
});

test('billed core-hours count every node: max(cores, RAM / 4) x nodes x time limit', () => {
  assert.equal(billedCoreHours({ cores: 192, ram_gib: 750, hours: 3.5, nodes: 2 }), 1344);
  assert.equal(billedCoreHours({ cores: 192, ram_gib: 750, hours: 8.5 }), 1632);
  assert.equal(billedCoreHours({ cores: 48, ram_gib: 256, hours: 2 }), 128);
  assert.deepEqual(billingWarnings({ cores: 192, ram_gib: 750, hours: 3.5, nodes: 2 }), []);
  // 4 h fits on one node (768) but not on two (1,536).
  assert.deepEqual(billingWarnings({ cores: 192, ram_gib: 750, hours: 4, nodes: 1 }), []);
  // 1-node plans never warn: the default 192 cores x 725 GiB x 12 h could bill 2,304.
  assert.deepEqual(billingWarnings({ cores: 192, ram_gib: 725, hours: 12, nodes: 1 }), []);
  assert.deepEqual(billingWarnings({ cores: 192, ram_gib: 725, hours: 12 }), []);
  assert.equal(billingWarnings({ cores: 192, ram_gib: 725, hours: 12, nodes: 2 }).length, 1);
  assert.match(billingWarnings({ cores: 192, ram_gib: 750, hours: 4, nodes: 2 })[0], /1,536 core-hours.*1,500 core-hour single-job limit/);
});

async function inspectorWith(t, rows, cells, flowRows = []) {
  const root = await realpath(await mkdtemp(path.join(os.tmpdir(), 'aero-two-node-')));
  t.after(() => rm(root, { recursive: true, force: true }));
  const file = path.join(root, 'full.sim');
  await writeFile(file, 'fixture source');
  const log = ['AERO_INSPECT_BEGIN', 'AERO_INSPECT\tSaved state\tIteration\t2500', 'AERO_INSPECT\tSaved state\tInitialized\ttrue',
    `AERO_INSPECT\tSaved state\tCells\t${cells}`, ...rows.map(([label, value]) => `AERO_INSPECT\tSimulated domain\t${label}\t${value}`),
    ...flowRows.map(([label, value]) => `AERO_INSPECT\tFlow solver\t${label}\t${value}`),
    `AERO_INSPECT\tSaved contract\tContract\t${JSON.stringify(savedState({ saved_iteration: 2500, initialized: true, cells }))}`, 'AERO_INSPECT_END', ''].join('\n');
  const inspector = await createInspector({ appDirectory: root, dataDirectory: path.join(root, 'data'), canonicalPath: file, candidateRoots: [root],
    runner: async job => {
      const source = { ...await caseMetadata(job.casePath), sha256: createHash('sha256').update(await readFile(job.casePath)).digest('hex') };
      await writeFile(path.join(job.outputDirectory, 'result.json'), JSON.stringify({ ok: true, source, log_file: 'inspection.log', star_build: STAR_BUILD, state_helper_sha256: STATE_HELPER_SHA256 }));
      await writeFile(path.join(job.outputDirectory, 'inspection.log'), log);
      return 0;
    } });
  await inspector.inspect();
  for (let index = 0; index < 200 && (await inspector.state()).running; index++) await new Promise(resolve => setTimeout(resolve, 5));
  assert.equal((await inspector.state()).inspection.status, 'complete');
  return inspector;
}

test('a reviewed draft records the node choice, its reason and 2-node billing; the operator can override it', async t => {
  const draft = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 60, cores: 192, ram_gib: 750, hours: 3.5 };
  const full = await inspectorWith(t, [['Kind', 'full'], ['Reason', FULL.reason]], 199_889_898);
  const automatic = (await full.plan(draft)).plan;
  assert.deepEqual(automatic.resources, { cores: 192, ram_gib: 750, hours: 3.5, nodes: 2 });
  assert.deepEqual({ ...automatic.node_choice, reason: undefined }, { nodes: 2, source: 'default', default_nodes: 2, reason: undefined });
  assert.equal(automatic.billed_core_hours, 1344);
  assert.deepEqual(automatic.billing_warnings, []);
  validateRunPlan(automatic);
  const packaged = JSON.parse(buildPackage({ ...automatic, id: automatic.id })['plan.json']);
  assert.equal(packaged.resources.nodes, 2);
  const single = (await full.plan({ ...draft, nodes: 1 })).plan;
  assert.deepEqual(single.resources, { cores: 192, ram_gib: 750, hours: 3.5, nodes: 1 });
  assert.deepEqual({ ...single.node_choice, reason: undefined }, { nodes: 1, source: 'operator', default_nodes: 2, reason: undefined });
  assert.equal(single.billed_core_hours, 672);
  const long = (await full.plan({ ...draft, hours: 4 })).plan;
  assert.match(long.billing_warnings[0], /1,536 core-hours/);
  const defaultSingle = (await full.plan({ ...draft, nodes: 1, ram_gib: 725, hours: 12 })).plan;
  assert.equal(defaultSingle.billed_core_hours, 2304);
  assert.deepEqual(defaultSingle.billing_warnings, []);
  // Mesh then solve holds both nodes for the whole job by default; mesh only stays on 1 node unless 2 are chosen.
  const meshDraft = { mode: 'mesh-solve', iteration_kind: 'absolute', iteration_value: 2500, cores: 192, ram_gib: 750, hours: 8 };
  const mesh = (await full.plan(meshDraft)).plan;
  assert.deepEqual({ nodes: mesh.resources.nodes, source: mesh.node_choice.source, default_nodes: mesh.node_choice.default_nodes }, { nodes: 2, source: 'default', default_nodes: 2 });
  assert.equal(mesh.node_choice.reason, '2 nodes: default for solves. Both 192-core nodes are held for the whole job (mesh and solve).');
  assert.equal(JSON.parse(buildPackage(mesh)['plan.json']).resources.nodes, 2);
  const meshOnly = { mode: 'mesh-only', cores: 192, ram_gib: 750, hours: 2 };
  assert.equal((await full.plan(meshOnly)).plan.resources.nodes, 1);
  const chosenMesh = (await full.plan({ ...meshOnly, nodes: 2 })).plan;
  assert.deepEqual({ nodes: chosenMesh.resources.nodes, source: chosenMesh.node_choice.source }, { nodes: 2, source: 'operator' });
  assert.equal(JSON.parse(buildPackage(chosenMesh)['plan.json']).resources.nodes, 2);
  const singleMesh = (await full.plan({ ...meshDraft, nodes: 1 })).plan;
  assert.deepEqual({ nodes: singleMesh.resources.nodes, source: singleMesh.node_choice.source }, { nodes: 1, source: 'operator' });
  await assert.rejects(full.plan({ ...draft, nodes: 3 }), /1 or 2 Fir nodes/);
  await assert.rejects(full.plan({ ...draft, nodes: 2, cores: 96 }), /whole 192-core nodes/);
  // Fewer cores keep the default on one node rather than refusing the request.
  assert.equal((await full.plan({ ...draft, cores: 96 })).plan.resources.nodes, 1);

  const half = await inspectorWith(t, [['Kind', 'half'], ['Reason', '1 symmetry boundary(ies) on y=0']], 199_889_898);
  // Every solve defaults to 2 nodes, whatever the domain; the explicit choice still wins.
  assert.equal((await half.plan(draft)).plan.resources.nodes, 2);
  assert.equal((await half.plan({ ...draft, nodes: 1 })).plan.resources.nodes, 1);
  const small = await inspectorWith(t, [['Kind', 'full'], ['Reason', FULL.reason]], 120_000_000);
  assert.equal((await small.plan(draft)).plan.resources.nodes, 2);
  // A failed read (what every real file gave before the read-only definitions), recorded as "half" by older
  // launchers, is undetermined: still 2 nodes by default, and the draft carries no half-car record.
  const failed = await inspectorWith(t, [['Kind', 'half'], ['Reason', 'domain detection failed (NeoException)']], 199_889_898);
  const failedPlan = (await failed.plan(draft)).plan;
  assert.equal(failedPlan.resources.nodes, 2);
  assert.equal(failedPlan.node_choice.reason, '2 nodes: default for solves. Both 192-core nodes are held for the whole job.');
  assert.deepEqual(failedPlan.local_inspection.simulated_domain, { kind: 'undetermined', reason: 'domain detection failed (NeoException)' });
});

test('a draft saved by the launcher on main with a failed-read "half" record still submits, as undetermined', async t => {
  // main's parser accepted kind "half" with any non-full reason and its review copied the record into the draft as is.
  const legacy = { kind: 'half', reason: 'domain detection failed (NeoException)' };
  const inspector = await inspectorWith(t, [['Kind', 'half'], ['Reason', legacy.reason], ['Evidence', `AERO_DOMAIN_KIND=half car_y=unknown fluid_y=unknown symmetry_on_y0=unknown symmetry_unknown=unknown reason=${legacy.reason}`]], 199_889_898);
  // The preview shows the decision as used, not the raw "half" row.
  const rows = (await inspector.state()).inspection.sections.find(section => section.name === 'Simulated domain').rows;
  assert.equal(rows.find(row => row.label === 'Kind').value, 'undetermined');
  assert.match(rows.find(row => row.label === 'Evidence').value, /^AERO_DOMAIN_KIND=undetermined /);
  const draft = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 60, cores: 192, ram_gib: 750, hours: 3.5 };
  const reviewed = (await inspector.plan(draft)).plan;
  const file = path.join(inspector.dataDirectory, 'plans', reviewed.id, 'plan.json');
  const asMain = JSON.parse(await readFile(file, 'utf8'));
  asMain.local_inspection.simulated_domain = { ...legacy };
  asMain.node_choice = { ...asMain.node_choice, reason: 'Half car.' };
  await writeFile(file, JSON.stringify(asMain, null, 2));
  const submitted = await inspector.submissionPlan(reviewed.id);
  assert.deepEqual(submitted.local_inspection.simulated_domain, legacy);   // the stored draft is not rewritten
  assert.deepEqual(JSON.parse(buildPackage(submitted)['plan.json']).simulated_domain, { kind: 'undetermined', reason: legacy.reason });
  // Only the domain record's form is forgiven: a different decision or any other changed field still asks for a review.
  for (const change of [plan => { plan.local_inspection.simulated_domain = { kind: 'half', reason: '1 symmetry boundary(ies) on y=0' }; },
    plan => { delete plan.local_inspection.simulated_domain; }, plan => { plan.local_inspection.summary = { ...plan.local_inspection.summary, cells: 1 }; }]) {
    const changed = structuredClone(asMain); change(changed);
    await writeFile(file, JSON.stringify(changed, null, 2));
    await assert.rejects(inspector.submissionPlan(reviewed.id), /local inspection changed/);
  }
});

test('a reviewed solve defaults to 2 nodes for the whole job whatever the flow solver, which is recorded as information; explicit nodes win', async t => {
  const HALF = [['Kind', 'half'], ['Reason', '1 symmetry boundary(ies) on y=0']];
  const solve = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 60, cores: 192, ram_gib: 750, hours: 3.5 };
  const meshSolve = { mode: 'mesh-solve', iteration_kind: 'absolute', iteration_value: 2500, cores: 192, ram_gib: 750, hours: 3.5 };
  const cases = [
    [[['Solver', 'coupled'], ['Reason', 'coupled flow model in 1 region continuum(s)'], ['Evidence', 'Physics 1: CoupledFlowModel']], { solver: 'coupled', reason: 'coupled flow model in 1 region continuum(s)' }],
    [[['Solver', 'segregated'], ['Reason', 'segregated flow model in 1 region continuum(s)']], { solver: 'segregated', reason: 'segregated flow model in 1 region continuum(s)' }],
    [[['Solver', 'undetermined'], ['Reason', 'flow solver detection failed (NeoException)']], { solver: 'undetermined', reason: 'flow solver detection failed (NeoException)' }],
    [[['Solver', 'coupled'], ['Reason', 'not a known reason']], null],   // malformed: no record
    [[], null],                                                          // older inspection: no Flow solver section
  ];
  for (const [rows, record] of cases) {
    const inspector = await inspectorWith(t, HALF, 93_500_000, rows);
    for (const draft of [solve, meshSolve]) {
      const reviewed = (await inspector.plan(draft)).plan;
      assert.deepEqual(reviewed.resources, { cores: 192, ram_gib: 750, hours: 3.5, nodes: 2 }, `${draft.mode} ${JSON.stringify(rows)}`);
      assert.deepEqual({ ...reviewed.node_choice, reason: undefined }, { nodes: 2, source: 'default', default_nodes: 2, reason: undefined });
      assert.match(reviewed.node_choice.reason, /^2 nodes: default for solves\./);
      assert.equal(reviewed.billed_core_hours, 1344);
      assert.deepEqual(reviewed.local_inspection.flow_solver ?? null, record);
      validateRunPlan(reviewed);
      const files = buildPackage(reviewed);
      assert.equal(JSON.parse(files['plan.json']).resources.nodes, 2);
      assert.match(files['job.sh'], /#SBATCH --nodes=2\n#SBATCH --exclusive\n/);
    }
    assert.equal((await inspector.plan({ mode: 'mesh-only', cores: 192, ram_gib: 750, hours: 2 })).plan.resources.nodes, 1);
    const single = (await inspector.plan({ ...solve, nodes: 1 })).plan;
    assert.deepEqual({ nodes: single.resources.nodes, source: single.node_choice.source, default_nodes: single.node_choice.default_nodes, billed: single.billed_core_hours },
      { nodes: 1, source: 'operator', default_nodes: 2, billed: 672 });
    assert.equal((await inspector.plan({ ...solve, cores: 96 })).plan.resources.nodes, 1);
  }
});

test('a draft reviewed before the flow solver read still submits as reviewed; a changed flow solver record asks for a review', async t => {
  const inspector = await inspectorWith(t, [['Kind', 'half'], ['Reason', '1 symmetry boundary(ies) on y=0']], 93_500_000,
    [['Solver', 'coupled'], ['Reason', 'coupled flow model in 1 region continuum(s)']]);
  const reviewed = (await inspector.plan({ mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 60, cores: 192, ram_gib: 750, hours: 3.5 })).plan;
  const file = path.join(inspector.dataDirectory, 'plans', reviewed.id, 'plan.json');
  const older = JSON.parse(await readFile(file, 'utf8'));
  // The older launcher's draft: no flow_solver record, 1 node by its default.
  delete older.local_inspection.flow_solver;
  older.resources.nodes = 1; older.node_choice = { nodes: 1, source: 'default', default_nodes: 1, reason: 'Half car.' };
  older.billed_core_hours = 672;
  await writeFile(file, JSON.stringify(older, null, 2));
  const submitted = await inspector.submissionPlan(reviewed.id);
  assert.equal(submitted.resources.nodes, 1);
  assert.equal(JSON.parse(buildPackage(submitted)['plan.json']).resources.nodes ?? 1, 1);
  for (const flow of [{ solver: 'segregated', reason: 'segregated flow model in 1 region continuum(s)' }, { solver: 'undetermined', reason: 'both coupled and segregated flow models' }]) {
    const changed = structuredClone(older); changed.local_inspection.flow_solver = flow;
    await writeFile(file, JSON.stringify(changed, null, 2));
    await assert.rejects(inspector.submissionPlan(reviewed.id), /local inspection changed/);
  }
  // Without the flow solver record every other field must still match.
  const otherChange = structuredClone(older); otherChange.local_inspection.summary = { ...otherChange.local_inspection.summary, cells: 1 };
  await writeFile(file, JSON.stringify(otherChange, null, 2));
  await assert.rejects(inspector.submissionPlan(reviewed.id), /local inspection changed/);
});

test('one whole-minute time limit: review billing equals nodes x cores x --time minutes / 60 for the exact package (4.4 h on 1 and 2 nodes)', async t => {
  assert.deepEqual([4.4, 3.5, 24, 0.1, 4.41, 1 / 60, 2].map(wallMinutes), [264, 210, 1440, 6, 265, 1, 120]);
  assert.deepEqual([4.4, 4.41, 24, 0.1].map(slurmTimeLimit), ['04:24:00', '04:25:00', '24:00:00', '00:06:00']);
  const inspector = await inspectorWith(t, [['Kind', 'half'], ['Reason', '1 symmetry boundary(ies) on y=0']], 93_500_000);
  const draft = { mode: 'solve', solution_policy: 'resume', iteration_kind: 'additional', iteration_value: 60, cores: 192, ram_gib: 750 };
  for (const [hours, nodes, clock] of [[4.4, 1, '04:24:00'], [4.4, 2, '04:24:00'], [4.41, 2, '04:25:00']]) {
    const reviewed = (await inspector.plan({ ...draft, hours, nodes })).plan;
    const files = buildPackage(reviewed);
    const [, hh, mm, ss] = files['job.sh'].match(/#SBATCH --time=(\d\d):(\d\d):(\d\d)\n/);
    assert.equal(`${hh}:${mm}:${ss}`, clock);
    assert.equal(ss, '00');
    const minutes = Number(hh) * 60 + Number(mm);
    assert.equal(reviewed.time_limit, clock);
    assert.equal(reviewed.billed_core_hours, nodes * 192 * minutes / 60, `${hours} h on ${nodes}`);
    assert.match(files['run.properties'], new RegExp(`\\nwall\\.seconds=${minutes * 60}\\n`));
  }
  // 4.4 h on 2 nodes: 1,689.6 core-hours, not the 1,696 Slurm would bill for the old 04:24:01 (rounded up to 04:25:00).
  assert.equal((await inspector.plan({ ...draft, hours: 4.4, nodes: 2 })).plan.billed_core_hours, 1689.6);
  // A saved time limit that disagrees with the hours is refused rather than packaged.
  const reviewed = (await inspector.plan({ ...draft, hours: 4.4, nodes: 2 })).plan;
  assert.throws(() => buildPackage({ ...reviewed, time_limit: '04:25:00' }), /time limit is inconsistent/);
});
