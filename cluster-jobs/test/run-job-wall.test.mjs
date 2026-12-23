import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const templates = fileURLToPath(new URL('../templates/', import.meta.url));
const wall = (plan, end, now) => {
  const run = spawnSync(process.platform === 'win32' ? 'py' : 'python3', [...(process.platform === 'win32' ? ['-3.11'] : []), '-c',
    `import json,sys; sys.path.insert(0, ${JSON.stringify(templates)}); import run_job; print(run_job.star_wall_seconds(json.loads(sys.argv[1]), sys.argv[2] or None, float(sys.argv[3])))`,
    JSON.stringify(plan), end ?? '', String(now)], { encoding: 'utf8', windowsHide: true, timeout: 30000 });
  assert.equal(run.status, 0, run.stderr);
  return Number(run.stdout.trim());
};
const GiB = 1024 ** 3, rate = 150 * 1024 ** 2;
const plan = (mode, bytes, hours = 12) => ({ mode, source: { size_bytes: bytes }, resources: { hours } });

test('mesh modes reserve hashing time for a large saved result even from a small source', () => {
  const small = 541944883;
  for (const mode of ['mesh-only', 'mesh-solve']) {
    assert.equal(wall(plan(mode, small), null, 0), 12 * 3600 - (120 + Math.ceil((small + 32 * GiB) / rate)));
  }
  // A saved-mesh solve's result is about its source size.
  assert.equal(wall(plan('solve', 30 * GiB), null, 0), 12 * 3600 - (120 + Math.ceil(60 * GiB / rate)));
});

test('the actual Slurm end time tightens the deadline after staging time is spent', () => {
  const reserve = 120 + Math.ceil((541944883 + 32 * GiB) / rate);
  const now = 1_800_000_000, end = now + 11 * 3600; // one hour already spent before STAR starts
  assert.equal(wall(plan('mesh-solve', 541944883), String(end), now), 11 * 3600 - reserve);
  // Implausible or missing end times fall back to the allocation, never a longer wall.
  assert.equal(wall(plan('mesh-solve', 541944883), 'not-a-time', now), 12 * 3600 - reserve);
  assert.equal(wall(plan('mesh-solve', 541944883), String(now + 99 * 3600), now), 12 * 3600 - reserve);
  assert.equal(wall(plan('mesh-solve', 541944883), String(now - 5), now), 12 * 3600 - reserve);
  assert.equal(wall(plan('mesh-only', 541944883, 0.01), null, 0), 1);
});
