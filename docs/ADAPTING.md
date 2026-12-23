# Using this somewhere else

Written for a person or an AI agent starting from a copy of this repository. It was
built for one Formula SAE team on one cluster, so expect to take parts of it rather than
run all of it. If you are setting it up, start with [Set this up with your AI](START-WITH-AI.md).

## What is worth taking

| You want to… | Start with | Needs |
| --- | --- | --- |
| Mesh and solve unattended, with checkpoints and clear failures | [`cluster-jobs/templates/`](../cluster-jobs/templates/README.md): `FirRun.java`, `run_job.py`, `guard.py`, `job.template.sh` | STAR-CCM+, Slurm |
| Read a `.sim` file's setup without changing it | `cluster-jobs/InspectSetup.java` | STAR-CCM+ |
| Change parameters or sweep speed | `cluster-jobs/ParameterOverrides.java`, `cluster-jobs/lib/sweep.mjs` | STAR-CCM+ |
| Render pressure, velocity and vorticity videos, and stills | [`postprocess/completed-exports/`](../postprocess/completed-exports/README.md) | STAR-CCM+, Slurm, ffmpeg |
| Get forces, centre of pressure and ClA from a finished run | [`postprocess/engineering-results-any/`](../postprocess/engineering-results-any/README.md) | STAR-CCM+, Slurm |
| Look at a finished run as a web page | [`viewer/`](../viewer/README.md). Filling it from your own run is not automated yet. | Python 3 |
| Run STAR-CCM+ on one workstation with a Power-on-Demand key | [`workstation/star-pod.sh`](../workstation/star-pod.sh) | STAR-CCM+ on Linux or WSL |
| Decide how long to run and how many cores to use | [Run sizing](run-sizing.md) | nothing |
| Avoid failures we already hit | [Lessons](LESSONS.md) | nothing |

## Steps

1. **Swap the names.** Copy `tools/site.example.json` to `my-site.json`, fill it in, then:

   ```sh
   python tools/adapt_site.py --config my-site.json          # shows what would change
   python tools/adapt_site.py --config my-site.json --apply
   ```

   This replaces the placeholder Slurm account, cluster address, usernames and module versions in the
   code, tests and docs. `reader_user` is an optional second account for a dashboard. With only
   one account, enter a name nobody on the cluster has, such as `noreader`, and pass
   `--fir-user` with your own username to `engineering_operator.py`. Leave
   `share_monitoring=no` in `job.template.sh`. Setting it to `yes` gives the second account the live
   status files and the solver log of each run, so only do that for an account you trust.
2. **Bring your own licence.** Cluster jobs read `~/.config/starccm/pod-env.sh`, which must export
   `LM_PROJECT` and `CDLMD_LICENSE_FILE`. If you use a licence server instead of
   Power-on-Demand, put `port@server` in `CDLMD_LICENSE_FILE`, set `LM_PROJECT` to any
   placeholder text such as `licence-server` (the scripts stop if it is empty), and remove `-power` in
   `job.template.sh` and the three `job.sh` files under `postprocess/`.
   `star-pod.sh` is separate: it reads the key itself from `~/.config/starccm/pod.key`.
3. **Match the STAR-CCM+ version.** The cluster jobs and macros were tested on 20.04.007-R8. The
   version is written into the job scripts and the saved-state checks, so search for `20.04.007` and
   retest after changing it. `star-pod.sh` expects a 21.04.007 install in
   `~/Siemens`; set `STARCCM_BIN` to the full path of your own `starccm+`.
4. **Use your own part names.** These lists hold the team's boundary names and must match
   your `.sim` file:
   - `cluster-jobs/templates/FirRun.java`: `car` in `prepareTelemetry()`
   - `cluster-jobs/templates/monitoring.py`: `CAR_BOUNDARIES`. Reports for a part missing from this list are
     dropped without a message.
   - `postprocess/shared/engineering-results.mjs`: `DESIGN_WHEELBASE_M`, an example wheelbase used for the
     front/rear balance. Set your own.
   - `postprocess/completed-exports/field/templates/ExportResultSweep4K.java`:
     `CAR_NAMES`, `CORE_CAR_NAMES`, `NON_CAR_NAMES`
   - `postprocess/completed-exports/mesh/templates/ExportMeshGallerySweep.java`:
     `COMPONENTS`, `CAR`, `CORE`
   - `postprocess/completed-exports/mesh/templates/validate_output.py`: `CAR`,
     `CAR_ALIASES`, `CORE`, which must match the macro above
   - `postprocess/completed-exports/field/templates/contracts/`: the scenes and planes
     each render expects
   - `postprocess/engineering-results-any/ExtractEngineeringResults.java` and
     `cluster-jobs/InspectSetup.java`: the report and boundary names they look up
5. **Replace the machine file step.** `job.template.sh` calls `slurm_hl2hl.py`, a helper the
   Alliance clusters provide. Elsewhere, write `$work_dir/machinefile` yourself, one
   `host:cores` line per node. The template is not a finished script: `buildPackage` in
   `cluster-jobs/lib/fir-package.mjs` fills in its `@@...@@` fields. The team's cluster kept runs
   in `/scratch/<user>/aero`; search for `/scratch/` if yours differs. If your cluster has no
   base module like `StdEnv/2023`, remove that `module load` by hand.
6. **Check the machine size.** The templates assume nodes with 192 cores and up to 750 GiB.
   Search for `192` and `750` in `cluster-jobs/lib/` and `postprocess/`.
7. **Open the connection yourself.** The `*_operator.py` scripts never sign in. They reuse an SSH connection
   you opened. Each folder's README says how. They also expect the usernames set in step 1.
8. **Start small.** Run a tiny case for a few iterations before a real one.

## Without Slurm

There is no ready-made single-computer version. `run_job.py`, `guard.py` and `FirRun.java`
read `SLURM_JOB_ID`, `SLURM_TMPDIR` and `FIR_*` variables that `job.template.sh` sets, so a
local wrapper has to set the same ones and drop the `#SBATCH`, `module` and machine-file
lines. That has not been built or tested here. `star-pod.sh` is the part known to work on a
workstation.

## What the tests tell you

The tests should still pass after step 1. Tests
cannot show that a macro works with your `.sim` file; only a small real run can.
