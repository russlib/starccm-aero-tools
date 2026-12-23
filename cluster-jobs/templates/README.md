# Fir desktop job package

To build a first job, see step 8 of [Using this somewhere else](../../docs/ADAPTING.md). The rest of this file is the team's
reference. It mentions their launcher, collector and **Check connection** button, which are not included.

Explicit remesh modes now accept a previously solved source: dependency checks run first, then the private solution is cleared before replacing its mesh. This also corrects the previously unreachable clearing branch for retained inspected packages. The original source stays unchanged. Native volume dimensions are checked against `Dimensions.Builder().volume(1).build()`; STAR's derived Volume exponent is not represented as a length exponent of three.

`buildPackage(plan)` only prepares UTF-8 text files. It never copies a simulation, connects to Fir, submits, or starts STAR. The caller supplies an immutable server-validated plan and separately transfers an independently hash/size-verified source as `input.sim`. Private licensing remains in the existing `$HOME/.config/starccm/pod-env.sh`; no credentials enter the package.

Both package paths require UUID `id`; `mode` = `mesh-only`, `mesh-solve` or `solve`; `source.{path,sha256,size_bytes}`; `resources.{cores,ram_gib,hours}`; and a validated solution/iteration request. Resources are bounded to 1–192 cores, 1–750 GiB RAM and positive walltime up to 24 hours. The time limit is rounded up once to a whole minute; `#SBATCH --time` (HH:MM:00), `wall.seconds` and the review's billed core-hours all use that value. Optional `resources.nodes` is 1 or 2; cores and RAM are per node, and 2 nodes require 192 cores. A 2-node `job.sh` is the 1-node template with five edits: `--nodes=2` plus `--exclusive`, a 2-node allocation check, a machinefile check for one 192-core line per distinct node, `SRUN_CPUS_PER_TASK` exported for the ranks OpenMPI starts on the second node, and `-np` set to both nodes' ranks. A 1-node `job.sh` and `plan.json` are unchanged (`plan.json` has no `nodes` field). The CPU binding check samples every node of a multi-node job with one overlapping `srun` step and logs a `CPU_BINDING_NODE` line per node (`rank_cpus` is the union of that node's rank CPU masks). These bounds do not establish case fit. Names and source paths remain data files and are never interpolated into executable Java or shell code.

## New GUI drafts: allocated Fir preflight

New GUI drafts carry `preflight_location: "fir"`, `saved_state: null`, `start_iteration: null`, `target_iterations: null`, `additional_iterations: null`, and `mesh_operations: []`. The empty operation list means unresolved, not that the source has no operations. `solution_policy` is `none` for mesh-only, `fresh` for mesh-solve, and an explicit `fresh` or `resume` for saved-mesh solve. `iteration_request` is null for mesh-only or `{kind: "absolute"|"additional", value: 1..10000000}` for solve modes. Saving binds local source hash/version and intent without launching STAR. Optional local inspection is display evidence only; its 2 GiB cap and 16 GiB free-RAM guard do not cap submission size or prove remote resource fit.

After transfer and scheduler allocation, package/input/property guards and a checksum-verified node-local copy precede STAR launch. `FirRun.java` captures the native saved state through `SavedStateContract`, verifies source/helper/build identity, resolves requested iterations and validates physics inventory, an active unambiguous `Maximum Steps` criterion for solve, and supported mesh dependencies or saved-mesh solve readiness. These checks happen before any clear, initialize, mesh or solve action. Fir derives mesh-operation names in saved order from nonempty dirty operations plus the supported volume mesher, then repeats bounded type/input/dependency/order checks. Clean usable upstream geometry is retained. Unsupported or ambiguous cases fail closed.

The native start is the saved iteration for Resume and zero for Fresh. Absolute requests name the final target; additional requests add their value to that native start. The resolved final target must be later than the start and at most 10,000,000. Before preflight there is no asserted saved iteration or actual final target, including when an optional local report exists. Mesh-only resolves its runtime counters to zero and has no solve request.

Successful preflight writes source/plan/build/helper-bound `preflight.json`, including saved state, compatibility fingerprint, selected operations and resolved counters, before execution changes the private case. Failure stops before mesh/solution actions and attempts to retain a failed preflight receipt. Missing, contradictory, unsupported or invalid evidence cannot pass final guards. The original unresolved `plan.json` remains unchanged; completion validation checks native evidence and derives the resolved contract from it.

## Older inspected packages

Older packages without `preflight_location` retain the locally resolved versioned `saved_state`, `start_iteration`, absolute final `target_iterations`, `additional_iterations`, `iteration_request`, and exact inspected mesh-operation names. Their saved-state contract binds source SHA, saved iteration, initialization diagnostic, cells/representation, `20.04.007-R8` build receipt, shared-helper SHA and deterministic continuum/model/solver/region-mapping compatibility fingerprint. Missing, inconsistent, unknown-version or wrong-build metadata prevents preparation. Their local inspection-derived operation allowlist and runtime comparison checks remain enforced; this compatibility path is not how new GUI drafts are produced.

## Shared runtime guards

`SavedStateContract.java` is the one authoritative getter-only helper. Preparation appends its package-private source to `FirRun.java`; the inspector runner appends the same normalized bytes to `InspectSetup.java`. Both compile as independent single-source macro units, without relying on external helper-class lookup. The helper is also included separately in the package for hash/provenance validation. Older inspected packages compare reviewed iteration, cells/representation and compatibility digest; new Fir-preflight packages capture and validate that contract natively before execution. The receipt's declared installed build and fixed Slurm module both specify `20.04.007-R8`; this does not claim an independent runtime version API query.

Known absence of physics, model/solver objects or region assignment is explicit canonical fingerprint data with `physics_ready=false`, so it does not abort inspection or prevent mesh-only work. Both solve modes require that flag true before private-solution changes: native preflight owns this gate for new drafts. Missing/unreadable metadata, ambiguous identities and unknown referenced mappings remain errors. `physics_ready` identifies inventory presence/assignment, not numerical or engineering validity. Before STAR launch, Python requires every `run.properties` value to match prepared `plan.json`, rejecting duplicate properties or policy/arithmetic divergence even when file hashes have been resealed. New packages contain pending intent properties rather than fabricated saved-state counters.

The runtime macro repeats dependency/type/input/order checks and supports `AutoMeshOperation`, `SubtractPartsOperation` and the installed `star.surfacetools.OffsetPartsOperation`. There must be exactly one supported volume mesh operation, last. A dirty or empty unplanned geometry producer blocks execution. Single- and multi-region cases (for example porous radiator or fan regions) are supported; a case with no region fails closed. Per-component downforce reports search every region for each named car boundary and integrate same-named boundaries together.

All STAR work uses a fresh checksum-verified node-local copy. The packaged input is preserved and hashed before/after; the original Windows source path is never passed to STAR. Private macro/properties/operation snapshots are hash checked before/after. Periodic, batch, mesh and checkpoint autosave are disabled; explicitly managed saves use synchronous pending files followed by atomic replacement.

- `mesh-only`: explicitly discard stale private solution if present, replace the private mesh, perform basic numeric checks, save `meshed.sim`, stop at iteration zero without initializing/solving.
- `mesh-solve`: generate and check the new mesh, synchronously save `meshed.sim` at iteration zero before initializing once on the newly generated mesh, then solve to the configured exact absolute target and save `result.sim`. This runs as two STAR sessions in the same job (`run_job.py` sets `FIR_PHASE`): the `setup` session does everything up to and including the iteration-zero `checkpoint-0.sim` save, records that file's size, identity, modification time and head/tail SHA-256 (a sampled check, not a whole-file hash) with the runner's per-attempt nonce in `solve-handoff.properties` in the private work directory and exits. Once its process group and, on a multi-node job, every other Slurm step are confirmed gone (job steps that cannot be listed count as not gone), a new `solve` session loads `checkpoint-0.sim`, checks it is that file at iteration zero with the saved cell count, and steps, checkpoints and completes as before. The runner re-checks the file before every launch. A failed setup session (non-zero exit, `MESH_FAILED` or no handoff line), a record or file from an earlier attempt, a mismatched file, a cancellation or too little time before the walltime guard stops the job before any solve, with the stage named in the status error. A cancellation is never cleared: a session launched during one is signalled at once and no further session starts. A licence refused before the solve macro starts, when that refusal is why STAR exited, is retried twice, 60 s apart, after the refused session is confirmed gone; recorded errors are kept. All waits between the sessions count against the one walltime guard. Measured on 2 x 192 cores, a fresh session loading a saved full-car mesh iterated 1.3-1.4x faster than the session that generated it.
- `mesh-solve` with `remove_cutoff_cells: true` (opt-in, absent by default; adds `mesh.remove.cutoff.cells=true` to `run.properties`): after `meshed.sim` is saved and before initializing, split the largest fluid region (other fluid regions are left alone) by connectivity and delete pieces under 1000 cells that are not the largest of their region. The run fails with nothing deleted if there are more than 20 pieces, more than 5000 cells, a second piece of 1000 cells or more, any piece with faces on a non-wall boundary or on a boundary that takes part in any interface (parents included), an interface whose boundaries cannot be read, or a region whose largest piece is not the original region object under its original name (it is never renamed back). Each piece is logged (`FIR_CUTOFF_PIECE:`, `FIR_CUTOFF_CELLS_REMOVED:`) and recorded in `cutoff-cells.json`, which completion requires and reconciles: listed pieces must match `pieces` and sum to `cells`, each under 1000 cells with faces only on walls, and the generated cell count minus `cells` must equal the final cell count. `meshed.sim` is the mesh as generated; `result.sim` does not contain the removed pieces.
- `solve` with `solution_policy=resume`: require a saved nonempty mesh and a target beyond the saved iteration; continue the private saved state without clearing, remeshing or explicitly initializing it. A positive-iteration source is not rejected merely because `isInitialized=false`. At iteration zero, resume requires initialized=true; otherwise explicitly choose fresh.
- `solve` with `solution_policy=fresh`: keep the saved nonempty mesh, clear only the private solution, verify iteration zero/uninitialized state and unchanged cell count, initialize once, then solve from zero. The reviewed source's former iteration remains recorded separately.

Basic generated-mesh checks require positive cell/vertex counts, a readable finite mesh report and positive finite minimum/maximum cell volume using the installed `Volume` field. Missing diagnostics, stale operations, empty meshes, invalid/non-finite volumes and failed saves stop before solving. These checks do not establish mesh quality suitability or engineering acceptance. The full mesh report is retained and `quality_accepted` remains false. Other saved physics and stopping criteria remain. Exactly one active `Maximum Steps` criterion is required before solution changes; only its private maximum is updated to the target and read back. Early stopping does not count as completion.

Solve modes retain two rolling checkpoint slots every 100 iterations, the mesh checkpoint when applicable, and a final result only after exact target completion. The four core total reports, pressure extrema and maximum speed must be finite at checkpoint boundaries; non-finite solver table values/fatal STAR errors trigger termination. Optional component report failures do not prevent checkpoints. Checkpoint field reports are reused to keep report count bounded. No result is presented as physically validated.

`run_job.py` redacts license values, captures STAR output, samples memory cgroup data every five seconds, and supplies residual/checkpoint/stage monitoring. Cancellation and walltime guards terminate only the owned process group and escalate after 15 seconds. Slurm reserves one node and the selected MPI ranks/CPUs, using the tested STAR 20.04.007-R8/Open MPI 4 contract, bounded BLAS threads and STAR's default BLAS implementation.

Sharing is off unless `share_monitoring=yes` is set in `job.template.sh`; the rest of this section describes it when on. `monitoring_access.py` grants the fixed dashboard reader `cfdreader` named POSIX ACLs. Before submission, the launcher checks the reader and ACL tools, tests default inheritance on the package filesystem, and grants traversal through the owner's scratch/package/results directories. The job creates its own `results/JOBID/monitoring` directory and configures reader read/traverse access plus a default ACL before any telemetry writers run. Ordinary atomic replacements inherit reader access even under `umask 077`. Submission stops with an actionable error if this setup fails.

Only the monitoring directory receives a default ACL. Its allowlist is telemetry (`status.json`, `resources.json`, `monitors.csv`, `pressure.png`, `velocity.png`, `status.json.tmp`, `resources.tmp`), captured settings (`variables.json` and `variables.json.tmp`), and minimal validated cell records (`mesh-cells.json`, `complete-cells.json`, and their `.tmp` files). Files must be regular, owner-owned and single-link. Captured settings keep the original exact bytes; cell copies contain only validated `job_id`, `cells`, `input_sha256`, and completed `state`. Their private originals remain private, and the collector retains the existing bounded validation and fallback rules.

The exact redacted `results/JOBID/star.log` also receives a read-only named ACL for `cfdreader`, with no new directory listing permission. The job template creates this log exclusively before ACL setup and before STAR starts; the writer appends to that same inode without truncation or replacement. The collector remains unchanged: its existing read examines at most 2 MiB (full log if small, otherwise a 64 KiB head plus bounded tail). GB-sized and growing logs stay bounded; omitted middle history remains explicit, so this grants the same history recovery available for the collector owner's runs rather than guaranteeing every iteration of an arbitrarily large log.

Existing effective reader grants are preserved. Simulations, job source, other logs (including Slurm output), configuration and licensing files receive no new reader ACL. Before adding traversal, the helper audits direct package/job artifacts and rejects existing nontelemetry files or unexpected directories accessible to a distinct reader, unsafe inherited defaults outside monitoring, symlinks, foreign ownership, other-account writable directories, path escapes, unexpected monitoring entries and mask changes that would expose another existing grant. Numeric sibling jobs with existing traversal are checked without changing their files; only their exact regular, owner-owned, single-link `star.log` may already have read-only reader access. A writable log or reader write/execute permission fails closed before ACL mutation. Repairs never chmod existing nontelemetry artifacts or walk arbitrary subdirectories.

New packages and submission journals are created with `umask 077`; the verified uploaded simulation is explicitly set to mode `0600` after its pinned identity/hash checks. The `sbatch` process inherits `077` so its Slurm output starts private before the job script runs. Job startup installs its failure trap before attempting monitoring ACL setup and starts no solver if setup fails. Traversal still makes ordinary permissions relevant to known paths elsewhere in an owner's scratch directory; this is not a claim that every unrelated scratch file is private.

For owner-authorized repair, pass this reviewed helper via SSH stdin to `python3 - --results /scratch/OWNER/aero/desktop-UUID/results/JOBID`; its CLI accepts only that exact owner/path shape and a positive numeric job ID. Run it separately for each intended job. The repair grants read-only access to an existing safe `star.log` without reading, copying, truncating or replacing it; a missing log is left missing. This also restores bounded history recovery for existing finished runs on the next collector poll. Future runs need a launcher install with these templates; no collector or website update is required for this log-sharing change. Old packages need owner repair separately for each run. The repair updates existing telemetry and directory ACLs and, when the original `variables.json` exists, atomically copies its exact bytes into monitoring with reader access. The original must be regular, owner-owned, single-link and at most 512 KiB; symlinks and unsafe originals are rejected before ACL changes. The original is never chmodded or given a new reader ACL. Subsequent monitoring replacements inherit the directory default. Review ACL conflicts rather than broadening package permissions. Local policy tests run in the desktop suite; real Linux ACL tests require an isolated Linux root environment with `getfacl`, `setfacl` and `setpriv` (`sudo python3 test/test_monitoring_access.py`).

Future packages use `monitoring.py:REPORT_DEFINITIONS` as the report allowlist,
including declared units and quantity (`force` or `coefficient`). `run_job.py`
derives the column mappings and the macro's `FIR_REPORT_ALLOWLIST` environment
from that declaration. At the existing finite-flow/checkpoint boundaries,
`FirRun.java` samples each declared report that exists; missing reports are
skipped. Lookup must return the exact case-sensitive presentation name, so a
case-insensitive STAR lookup cannot sample one report under both undertray spellings.
No physical report is created or modified. The four core totals retain their
fail-fast evaluation/nonfinite behavior. Each non-core report is isolated:
lookup/evaluation exceptions or nonfinite values emit a categorical
`FIR_REPORT_UNAVAILABLE: <exact name> <reason>` marker, at most once per report
per run, and solving/checkpoint saves continue. Reasons are fixed strings
(`lookup-failed`, `evaluation-failed`, `non-finite`), all under 80 characters;
exception details are never logged. Monitoring records one bounded warning and
the collector ignores the marker as a sample, preserving any valid history.

| Exact saved report | Unit | Quantity |
| --- | --- | --- |
| `Full_Car_Downforce`, `Total_Car_Drag` | N | force |
| `Full_Car_Cl`, `Full_Car_Cd` | 1 | coefficient |
| `Downforce_Front_Wing`, `Downforce_Rear_Wing`, `Downforce_Undertray` | N | force |
| `Downforce_undertray` | N | force; distinct historical native-log spelling |

The upper-case component identities and laboratory -z pressure-and-shear
definitions come from the team's inspected setup.
The lower-case spelling appears in some older saved files;
it is preserved separately, never normalized or substituted. These three
components do not cover every car region; no standalone flow-conditioning
report is invented. `Full_Car_ClA` is not a `FIR_REPORT` series; the whole-car
ClA report is sampled separately (below).

Telemetry preserves the saved selection, sign and coefficient reference area.
Saved force and coefficient reports are never scaled. The launcher's desktop
inspection of the saved sim decides half car or full domain with the
engineering extraction's rule (`InspectSetup.java` holds a pinned copy of
`ExtractEngineeringResults.java`'s `DomainKind`) and the decision travels in
`plan.json` as `simulated_domain`; nothing is queried on Fir. The inspection
runs STAR `-readonly`, where every geometry extent query is refused, so the
evidence is saved definitions: the fluid block's corners and face patches, the
symmetry boundaries' patches and the wheel-axis origins (see `DefinitionDomain`).
That proves a half car only when all of it agrees and every part of every
fluid region is accounted for: one outer fluid part made only by subtractions
from one simple block (used in no other role), every other fluid part a cutter
of those subtractions or a simple block, a symmetry boundary on that block's
y=0 face, the fluid and every wheel axis on one side of y=0, no symmetry
boundary of unknown extent, no transform of the fluid geometry, and wheel axes
that are one side of a Formula SAE car against the plane (0.2 to 1.2 m from
it, within 0.15 m of each other). A cutter reused as a fluid region must have
only wall or interface boundaries and an interface with the outer region;
beyond that it is assumed to lie inside the half block, and the inspection's
`Fluid parts` row counts it as `unbounded_cutter_fluid_parts`. It never
proves a full domain, which needs the car's true extent. Any contradiction is
undetermined. The monitor records the
decision in `status.json` as `domain` and derives one ClA trend from
`Full_Car_Cl` and its saved reference area: whole-car `2 x Cl x area` only for
a half car, whole-car `Cl x area` for a full domain, and otherwise (including
every full domain decided this way, no local inspection, or any read failure,
whose call, exception class and message are kept in `plan.json` as `detail`)
the simulated domain's own `Cl x area` labelled as undetermined, with a
warning giving the reason. A provenance note says which applies.

Whole-car ClA from the saved report: the desktop inspection (`InspectSetup.java`
`ClaReport`, definition reads only, valid in `-readonly`) looks for exactly one
`ForceCoefficientReport` whose presentation name is "Full Car CLA" in any case
with spaces or underscores (`Full_Car_ClA` matches; `Full_Car_Cl` does not)
whose saved force direction is laboratory -z (downforce; the team's 2026-10-15
`Full_Car_ClA` was +x and is refused, as is an unreadable direction), and
records its name and reference area in `plan.json` as `cla_report`. The
inspection report shows it, its saved force direction and the check before
submit. On Fir, `run_job.py` passes that exact name to `FirRun.java`, which
prints the area it reads (`FIR_CLA_REFERENCE_AREA_M2`) and samples the report
as STAR computes it (`FIR_CLA_REPORT`). The monitor plots it as
`Whole-car ClA (Full Car CLA report, reference area A m^2)` with no factor, and
records `cla_report` {source, name, reference_area_m2, expected_area_m2, check}
in `status.json`. The geometry check only warns: a proven y=0 symmetry plane
expects 0.5 m², no symmetry plane (or a proven full domain) expects 1 m², and
an undetermined domain is not checked. Without the report (missing, ambiguous,
another class, not laboratory -z, direction or area unreadable, or refused or
unreadable on Fir, which repeats the direction check) the `Full_Car_Cl` derivation
above stays, labelled as the fallback, with `cla_report` {source: fallback,
reason}. If a report sample fails on Fir (evaluation failed or non-finite), the
run switches to that fallback from the same iteration for the rest of the run,
in its own series, with reason `sample-failed`, so the trend never goes blank
or stale. When the report's parts (read from definitions) differ from
`Full_Car_Cl`'s, a fixed warning says so before submit and on Fir; the value is
still used. A package built without an inspected record for that file carries
`cla_report` {status: discover}: `FirRun.java` finds the report itself by the
same name, class and direction rule and names it (`FIR_CLA_REPORT_NAME`), and
there is no pre-submit area to compare. A `plan.json` without `cla_report`
(older launchers) runs exactly as before and writes no record. Up to 32 series retain 500 points each, leaving room for
all declared reports and supported residuals. Existing packages and running
jobs are unchanged. Collector source support requires a **separate approved
collector install**, and native live sampling still needs a future authorized run.

Completion requires `complete.json`, the correct nonempty final file, exact mode/policy/start/saved-iteration/target/source/plan/build/compatibility identity, unchanged cell count for saved-mesh solves, mesh checkpoint evidence where applicable, unchanged packaged input, and unchanged package/snapshot hashes. New packages additionally require valid passed native `preflight.json` consistent with their unresolved request; the final receipt must match its resolved contract. Only then does `job.sh` emit `job-complete` and publish monitoring state `finished`; a normal STAR exit remains `validating` until these guards pass, and trap failures publish `failed`. Process exit zero alone is insufficient. Results are isolated in a fresh `results/JOBID` directory. `meshed.sim`, latest rolling checkpoint and incomplete pending saves remain available on failure.

The desktop's **Check connection** performs a read-only refresh of the latest submitted Fir-preflight job's recorded evidence. The UI separates scheduler acceptance/job ID, preflight pending/passed/failed and run pending/completed/failed, and shows native counters only when available after passed preflight. There is no automatic remote job-status polling or automatic resubmission. Uncertain receipts retain their existing recovery and source-blocking rules; do not clear journals or retry a submission to diagnose uncertainty.

Free-space guards reserve the greater of seven times input bytes and requested RAM plus 32 GiB on both scratch and result filesystems. This is conservative headroom, not a prediction of model size or a quota check. The current transport checks its existing identity, sbatch availability, scratch writability and license-file existence; quota and resource-fit readback remain unverified. A free-space check is not a quota check. Rendering, full solve runtime, scaling and engineering acceptance are outside source-only API compilation and synthetic package tests.
