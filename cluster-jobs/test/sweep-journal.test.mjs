import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import os from 'node:os';
import fs from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { syncBuiltinESMExports } from 'node:module';
import { createSweepManager } from '../lib/sweep.mjs';

async function fixture(t) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'aero-sweep-journal-'));
  const options = { dataDirectory: directory, transport: {
    state: async () => ({ connection: { status: 'connected', username: 'aeroalice', slurm_account: 'def-yourpi_cpu' } }),
  } };
  const managers = [];
  const manager = await createSweepManager(options); managers.push(manager);
  const study_id = randomUUID();
  await manager.create([{ id: randomUUID(), study_id }]);
  const file = path.join(directory, 'sweeps', `${study_id}.json`);
  t.after(async () => {
    // Restore both the default fs object and the named builtin import bindings.
    t.mock.restoreAll(); syncBuiltinESMExports();
    await Promise.all(managers.map(value => value.close()));
    await fs.rm(directory, { recursive: true, force: true });
  });
  return { manager, study_id, file,
    read: async () => JSON.parse(await fs.readFile(file, 'utf8')),
    entries: () => fs.readdir(path.dirname(file)),
    async anotherManager() { const value = await createSweepManager(options); managers.push(value); return value; },
  };
}

test('concurrent persists to one sweep path never overlap and the last queued state wins', async t => {
  const f = await fixture(t), other = await f.anotherManager();
  const open = fs.open.bind(fs), rename = fs.rename.bind(fs);
  let enter, release, active = 0, maximum = 0, opened = 0;
  const entered = new Promise(resolve => { enter = resolve; });
  const held = new Promise(resolve => { release = resolve; });
  const snapshots = [];
  t.mock.method(fs, 'open', async (file, ...args) => {
    const handle = await open(file, ...args);
    if (file.startsWith(`${f.file}.`) && file.endsWith('.tmp')) {
      opened++; active++; maximum = Math.max(maximum, active);
      if (opened === 1) { enter(); await held; }
    }
    return handle;
  });
  t.mock.method(fs, 'rename', async (source, target) => {
    if (target !== f.file) return rename(source, target);
    try { snapshots.push(JSON.parse(await fs.readFile(source, 'utf8'))); await rename(source, target); }
    finally { active--; }
  });
  syncBuiltinESMExports();
  const stopped = f.manager.stop(f.study_id, 'stop-releasing');
  await entered;
  const ended = other.end(f.study_id, 'end-sweep');
  try {
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(opened, 1, 'the second manager must queue before opening its temp file');
  } finally { release(); }
  const [stop, end] = await Promise.all([stopped, ended]);
  assert.equal(stop.status, 'paused'); assert.equal(end.status, 'ended');
  assert.equal(maximum, 1); assert.equal(active, 0); assert.equal(opened, 4);
  assert.deepEqual(snapshots.map(value => value.status), ['ending', 'ending', 'paused', 'ended']);
  assert.deepEqual(await f.read(), snapshots.at(-1));
  assert.deepEqual(await f.entries(), [`${f.study_id}.json`]);
});

for (const code of ['EPERM', 'EBUSY', 'EACCES']) test(`sweep rename retries transient ${code} and persists the latest state`, async t => {
  const f = await fixture(t), rename = fs.rename.bind(fs);
  let attempts = 0;
  const sources = [];
  t.mock.method(fs, 'rename', async (source, target) => {
    if (target !== f.file) return rename(source, target);
    sources.push(source);
    if (++attempts <= 2) throw Object.assign(new Error('simulated Windows rename race'), { code });
    return rename(source, target);
  });
  syncBuiltinESMExports();
  assert.equal((await f.manager.end(f.study_id, 'end-sweep')).status, 'ended');
  assert.equal(attempts, 4, 'two retries, then successful ending and ended writes');
  assert.equal(new Set(sources.slice(0, 3)).size, 1, 'retry the same fsynced temp file');
  assert.equal((await f.read()).status, 'ended');
  assert.deepEqual(await f.entries(), [`${f.study_id}.json`]);
});

test('persistent sweep rename EPERM rethrows, removes its temp file and permits a later persist', async t => {
  const f = await fixture(t), before = await f.read();
  const error = Object.assign(new Error('persistent Windows rename race'), { code: 'EPERM' });
  let attempts = 0;
  t.mock.method(fs, 'rename', async () => { attempts++; throw error; });
  syncBuiltinESMExports();
  await assert.rejects(f.manager.end(f.study_id, 'end-sweep'), value => value === error);
  assert.equal(attempts, 10);
  assert.deepEqual(await f.read(), before, 'failed replacement preserves the previous durable journal');
  assert.deepEqual(await f.entries(), [`${f.study_id}.json`]);
  t.mock.restoreAll(); syncBuiltinESMExports();
  assert.equal((await f.manager.end(f.study_id, 'end-sweep')).status, 'ended');
  assert.equal((await f.read()).status, 'ended');
});
