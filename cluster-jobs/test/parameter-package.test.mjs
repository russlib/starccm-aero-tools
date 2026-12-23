// Package and Python guard integration only. This never invokes STAR or a scheduler.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {mkdtemp, mkdir, writeFile, readFile, rm} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import os from 'node:os';
import {buildPackage, OVERRIDES_HELPER_SHA256, OVERRIDES_HELPER_SOURCE} from '../lib/fir-package.mjs';
import {normalizeDeferredRequest} from '../lib/run-policy.mjs';
import {canonicalJson} from '../lib/parameter-plan.mjs';

const sha = value => createHash('sha256').update(value).digest('hex');
const input = Buffer.from('synthetic untouched parameter source');
const properties = text => Object.fromEntries(text.trimEnd().split('\n').map(line => {
  const equals = line.indexOf('='); return [line.slice(0, equals), line.slice(equals + 1)];
}));

function plan(overrides) {
  return {id: randomUUID(), mode: 'mesh-solve',
    ...normalizeDeferredRequest({mode:'mesh-solve', iteration_kind:'absolute', iteration_value:2000}),
    source:{path:'C:\\Synthetic Cases\\source.sim', sha256:sha(input), size_bytes:input.length},
    resources:{cores:2, ram_gib:4, hours:1}, mesh_operations:[], study_id:randomUUID(),
    overrides, correct_coefficient_reference_velocity:true};
}

test('deferred parameter mesh packages reject walltime consumed by hashing before creating a package', () => {
  for (const mode of ['mesh-only', 'mesh-solve']) {
    const draft = { ...plan([]), mode, ...normalizeDeferredRequest({mode,
      ...(mode === 'mesh-only' ? {} : {iteration_kind:'absolute', iteration_value:2000})}) };
    draft.resources.hours = 0.1;
    assert.throws(() => buildPackage(draft), /Mesh walltime too short:.*reserved for post-run hashing.*60 seconds for (?:STAR|the meshing session)/);
    draft.resources.hours = 0.2;
    assert.equal(JSON.parse(buildPackage(draft)['plan.json']).preflight_location, 'fir');
  }
});

async function fixture(t, draft) {
  const root=await mkdtemp(path.join(os.tmpdir(), 'fir-parameter-package-'));
  t.after(() => rm(root, {recursive:true, force:true}));
  const files=buildPackage(draft),out=path.join(root,'results'); await mkdir(out);
  await Promise.all(Object.entries(files).map(([name, text]) => writeFile(path.join(root,name),text)));
  await writeFile(path.join(root,'input.sim'),input);
  const guard=() => spawnSync(process.platform==='win32'?'py':'python3',
    [...(process.platform==='win32'?['-3.11']:[]),path.join(root,'guard.py'),'package'],
    {cwd:root, env:{...process.env,FIR_RESULTS:out}, encoding:'utf8', windowsHide:true, timeout:10000});
  return {root,files,guard};
}

test('real scalar/vector override packages preserve canonical study provenance and pass the Python package guard for numeric edge spellings', async t => {
  const numericCases=[
    {scalar:80, vector:[-80,0,0]},
    {scalar:1e-7, vector:[1e21,-0,1e-6]},
    {scalar:Number.MAX_VALUE, vector:[Number.MIN_VALUE,-1e20,-1e-7]},
  ];
  for (const values of numericCases) {
    const draft=plan([{name:'Length',kind:'scalar',value:values.scalar,units:'mm'},
      {name:'Air_Speed',kind:'vector',value:values.vector,units:'kph'}]);
    const before=structuredClone(draft),f=await fixture(t,draft),doc=JSON.parse(f.files['plan.json']),p=properties(f.files['run.properties']);
    assert.deepEqual(draft,before,'Package creation preserves the reviewed draft');
    assert.equal(doc.study_id,draft.study_id);assert.equal(p.study_id,draft.study_id);
    const canonical=canonicalJson(doc.overrides),hash=sha(canonical);
    assert.equal(doc.parameters_sha256,hash);assert.equal(p.parameters_sha256,hash);
    assert.equal(Buffer.from(p['parameters.canonical.base64'],'base64').toString('utf8'),canonical);
    assert.equal(p['coefficient.reference.velocity.correct'],'true');assert.equal(doc.correct_coefficient_reference_velocity,true);
    for (const [i,override] of doc.overrides.entries()) {
      assert.equal(Buffer.from(p[`parameter.${i}.name.base64`],'base64').toString('utf8'),override.name);
      assert.equal(Buffer.from(p[`parameter.${i}.units.base64`],'base64').toString('utf8'),override.units);
      assert.equal(p[`parameter.${i}.kind`],override.kind);
      assert.deepEqual(JSON.parse(p[`parameter.${i}.value`]),JSON.parse(JSON.stringify(override.value)));
    }
    const manifest=JSON.parse(f.files['package-manifest.json']);
    assert.equal(f.files['ParameterOverrides.java'],OVERRIDES_HELPER_SOURCE);
    assert.equal(manifest.files['ParameterOverrides.java'],OVERRIDES_HELPER_SHA256);
    assert.equal(sha(f.files['ParameterOverrides.java']),OVERRIDES_HELPER_SHA256);
    assert.ok(f.files['FirRun.java'].includes(`String overrideSha="${OVERRIDES_HELPER_SHA256}"`));
    const result=f.guard();assert.equal(result.status,0,`scalar=${values.scalar}: ${result.stdout} ${result.stderr}`);
    assert.deepEqual(await readFile(path.join(f.root,'input.sim')),input);
  }
});

test('resealed package manifests cannot hide reviewed override, study, scalar/vector property or unknown-property divergence', async t => {
  const f=await fixture(t,plan([{name:'Length',kind:'scalar',value:30,units:'mm'},
    {name:'Air_Speed',kind:'vector',value:[-80,0,0],units:'kph'}]));
  assert.equal(f.guard().status,0);
  const cases=[
    ['plan scalar override', files => {const doc=JSON.parse(files['plan.json']);doc.overrides[0].value=31;files['plan.json']=JSON.stringify(doc);} ],
    ['plan vector override', files => {const doc=JSON.parse(files['plan.json']);doc.overrides[1].value=[-81,0,0];files['plan.json']=JSON.stringify(doc);} ],
    ['plan study', files => {const doc=JSON.parse(files['plan.json']);doc.study_id=randomUUID();files['plan.json']=JSON.stringify(doc);} ],
    ['plan hash', files => {const doc=JSON.parse(files['plan.json']);doc.parameters_sha256='a'.repeat(64);files['plan.json']=JSON.stringify(doc);} ],
    ['property scalar', files => files['run.properties']=files['run.properties'].replace('parameter.0.value=30\n','parameter.0.value=31\n')],
    ['property vector', files => files['run.properties']=files['run.properties'].replace('parameter.1.value=[-80,0,0]\n','parameter.1.value=[-81,0,0]\n')],
    ['property vector length', files => files['run.properties']=files['run.properties'].replace('parameter.1.value=[-80,0,0]\n','parameter.1.value=[-80,0]\n')],
    ['property study', files => files['run.properties']=files['run.properties'].replace(/^study_id=.*$/m,`study_id=${randomUUID()}`)],
    ['property correction', files => files['run.properties']=files['run.properties'].replace('coefficient.reference.velocity.correct=true\n','coefficient.reference.velocity.correct=false\n')],
    ['unknown property', files => files['run.properties']+='parameter.unknown=unexpected\n'],
    ['duplicate property', files => files['run.properties']+='parameter.0.value=30\n'],
  ];
  for (const [label,tamper] of cases) {
    const changed={...f.files};tamper(changed);
    const manifest=JSON.parse(f.files['package-manifest.json']);
    for (const name of ['plan.json','run.properties']) {manifest.files[name]=sha(changed[name]);await writeFile(path.join(f.root,name),changed[name]);}
    await writeFile(path.join(f.root,'package-manifest.json'),JSON.stringify(manifest));
    const result=f.guard();assert.notEqual(result.status,0,`${label} passed package validation: ${result.stdout} ${result.stderr}`);
    assert.deepEqual(await readFile(path.join(f.root,'input.sim')),input,label+' preserves the source');
  }
});
