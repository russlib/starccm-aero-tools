# Export a completed run

This package generates source-bound pressure/velocity X/Y/Z and signed X-vorticity
exports, individual saved streamline stills, or an uninitialized mesh gallery and X sweep. The maintained templates
replace manual edits to historical job packages. Saved objects must still match
the documented full-car scene/region/boundary contracts; this is not an arbitrary
STAR case converter. A compile or fixture test does not prove those objects exist
in a particular source. A separate native preview checks them.

## Cost of a first preview

A preview renders five frames but asks for the same machine as the full render. Mesh, `pressure-x` and the other
historical targets ask for 192 cores and 725 GiB for up to two hours: up to 384 core-hours. `velocity-x`, `velocity-y`
and `velocity-z` ask for 64 cores and 240 GiB for 90 minutes: up to 96. Start with a velocity one. Read the generated
`job.sh` and `manifest.json` and get approval before you submit.

## Prepare locally

Record the completed job's exact scheduler WorkDir, canonical source path, full
SHA-256, byte size, final iteration and cell count in a JSON file outside Git:

```json
{
  "job_id": "12345678",
  "path": "/scratch/cfdreader/aero/example/results/12345678/result.sim",
  "sha256": "REPLACE_WITH_ACTUAL_64_CHARACTER_LOWERCASE_SHA256",
  "bytes": 123456789,
  "iteration": 2000,
  "cells": 254574767
}
```

The example is deliberately invalid until actual source evidence replaces it.
For mesh sources use iteration zero, `meshed.sim` and `"type":"meshed"`.
The sole supported historical shared-input exception is documented in
[mesh](mesh/README.md). A solved SIM cannot pass as an uninitialized mesh.

From the repository root, using a new destination outside the checkout:

```sh
python3 postprocess/completed-exports/prepare_export.py field /operator/source.json pressure-x /operator/packages/run-pressure-x
python3 postprocess/completed-exports/operator/export_operator.py prepare /operator/packages/run-pressure-x /operator/state/run-pressure-x --fir-user cfdops
```

`--fir-user` (`cfdops` or `cfdreader`) is the Fir account that stages and
submits the export under `/scratch/<user>/aero`; the source may belong to either
account. See [operator Fir accounts](operator/README.md#fir-accounts).

Generate each requested source/quantity separately. `prepare_export.py` is
offline; the operator's `prepare` freezes its full declared runtime closure.
Existing or incomplete destinations are refused. Keep plans, journals, sources,
frames and media outside Git. Preserve previous packages and outputs.

## Stage and submit

Read the [operator commands and recovery procedure](operator/README.md). Supply
the existing authenticated SSH route as an argv JSON array, with the destination
host but without a trailing remote command. The operator appends `python3 -`.
It does not provision access or copy credentials.

Before live submission, compile the generated Java against installed STAR
20.04.007-R8/JDK21 without starting STAR, check generated shell/Python syntax,
run offline tests and follow [the working rules](../../AGENTS.md).
Source-only staging rechecks the exact completed scheduler record, source hash
and runtime closure and runs `sbatch --test-only`. Actual submission is a
separate command with durable intent/receipt records. Recover a lost
acknowledgement; never repeat an uncertain submission.

Start with a bounded batch of preview jobs. Each field preview produces five
4K frames; each mesh preview also produces seven component gallery images and
an eighth full-car context image when that view succeeds. A failed context view
is recorded in artifact-validation.json; the seven component views will be
published without the full-car view.
Review every source/quantity's saved-field metadata, beginning/middle/end
frames, clipping, legend, direction and resource receipts. Mesh galleries may
be used independently of a full mesh sweep. Sharing a gallery between runs
requires verified mesh lineage; matching cell counts alone is insufficient.

Only a reviewed preview configuration and its exact SHA can authorize that
package's full contract-sized render. Changed runtime bytes or source require a new
preview. Render and preview allocations end independently; no node waits for a
human. Encode each successful full render separately, then retrieve explicit
hash-verified artifacts and inspect playback. These are spatial sweeps through
one saved field, not transient simulations.

## Runtime contracts

- [Field builder](field/README.md): seven sweep contracts and streamline stills, source/private/package
  preservation and sampled cgroup memory guards (on non-file memory). New video
  targets use 64 CPUs, 240 GiB/216 GiB guard and 90 minutes (96 billed
  core-equivalent-hours); stills use 32 CPUs and 160 GiB/144 GiB guard, 60 minutes
  for streamline stills (41.03) and 20 minutes for bottom stills (13.68); historical targets retain 192 CPUs, 725 GiB/650 GiB guard and 2 hours.
- [Mesh builder](mesh/README.md): iteration-zero/uninitialized source, seven
  component views plus optional full-car context and preview/full mesh-X sweep,
  private frozen runtime.
- [Operator](operator/README.md): create-only staging, separate stage/config
  intents, receipt recovery, bounded artifact inventory and verified retrieval.
- Encoders use a separate 2-CPU/8-GiB allocation. A guarded full render is
  required; preview frames cannot be encoded as a completed video. Original
  PNGs remain. Encoding creates 4K and 1080p H.264 display renditions.

Each render target is described in the [field export README](field/README.md).

## Offline verification

Run each suite in a separate Python process to keep generated module names
isolated. POSIX process-group checks require Linux/WSL:

```sh
python3 -m unittest discover -s postprocess/completed-exports/field -p 'test_*.py'
python3 -m unittest discover -s postprocess/completed-exports/mesh -p 'test_*.py'
python3 -m unittest discover -s postprocess/completed-exports/operator -p 'test_*.py'
python3 -m unittest discover -s postprocess/completed-exports -p 'test_integration.py'
```

Native previews and actual scheduler receipts remain separate evidence. Record
what you tested and the live results in your own `MY-SETUP.md`.
