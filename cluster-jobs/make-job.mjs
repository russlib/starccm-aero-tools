#!/usr/bin/env node
/* Write a small first solve job to a new folder. Nothing is uploaded or submitted.

   node cluster-jobs/make-job.mjs COPY.sim NEW_FOLDER --policy resume --iterations 5 --cores 32 --ram 120 --hours 1

   The file must already have a volume mesh. --policy resume continues its saved solution
   and fails if there is none; fresh starts from zero. */
import { createHash, randomUUID } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { mkdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { buildPackage } from './lib/fir-package.mjs';
import { billedCoreHours, normalizeDeferredRequest, slurmTimeLimit } from './lib/run-policy.mjs';

const usage = 'Usage: node cluster-jobs/make-job.mjs COPY.sim NEW_FOLDER --policy resume|fresh --iterations N --cores N --ram GIB --hours H';
try {
  const { values, positionals } = parseArgs({ allowPositionals: true, options: Object.fromEntries(
    ['policy', 'iterations', 'cores', 'ram', 'hours'].map(name => [name, { type: 'string' }])) });
  if (positionals.length !== 2 || Object.keys(values).length !== 5) throw new Error(usage);
  const [sim, folder] = positionals.map(value => path.resolve(value));
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(sim)) hash.update(chunk);
  const resources = { nodes: 1, cores: Number(values.cores), ram_gib: Number(values.ram), hours: Number(values.hours) };
  const files = buildPackage({
    id: randomUUID(), mode: 'solve', mesh_operations: [],
    source: { path: sim, sha256: hash.digest('hex'), size_bytes: (await stat(sim)).size },
    resources,
    ...normalizeDeferredRequest({ mode: 'solve', solution_policy: values.policy, iteration_kind: 'additional', iteration_value: Number(values.iterations) }),
  });
  await mkdir(folder);
  for (const [name, text] of Object.entries(files)) await writeFile(path.join(folder, name), text);
  console.log(`Wrote ${Object.keys(files).length} files to ${folder}. Nothing was submitted.\n` +
    `Time limit ${slurmTimeLimit(resources.hours)}. Largest possible charge: ${billedCoreHours(resources).toFixed(1)} core-hours, if your cluster bills\n` +
    'like the one this was built on: the larger of cores and memory / 4 GiB. Check your own cluster\'s rules.');
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
