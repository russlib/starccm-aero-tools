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

1. **Swap the names.** This step needs a Git copy. If you downloaded a ZIP, first run `git init`, `git add -A` and
   `git commit -m "Original"` in the folder. Copy `tools/site.example.json` to `my-site.json`, fill it in, then:

   ```sh
   python tools/adapt_site.py --config my-site.json          # shows what would change
   python tools/adapt_site.py --config my-site.json --apply
   ```

   This replaces the placeholder Slurm account, cluster address, usernames and module versions in the
   code, tests and docs. `reader_user` is an optional second account for a dashboard. With only
   one account, enter a name nobody on the cluster has, such as `noreader`, and pass
   `--fir-user` with your own username to `engineering_operator.py`. The examples use `/scratch/<reader_user>/...`
   for results, so change those paths to your own username too, or the script refuses them. Leave
   `share_monitoring=no` in `job.template.sh`. Setting it to `yes` gives the second account the live
   status files and the solver log of each run, so only do that for an account you trust.
2. **Bring your own licence.** Cluster jobs read `~/.config/starccm/pod-env.sh`, which must export
   `LM_PROJECT` and `CDLMD_LICENSE_FILE`. Create it private before the key goes in:
   `mkdir -p ~/.config/starccm && touch ~/.config/starccm/pod-env.sh && chmod 600 ~/.config/starccm/pod-env.sh`. If you use a licence server instead of
   Power-on-Demand, put `port@server` in `CDLMD_LICENSE_FILE`. The scripts stop if `LM_PROJECT` is empty; some
   servers use it to track usage, so ask the administrator what to put there. The scripts also pass `-power`, which asks
   for a Power Session. Keep it if that is the licence you use. If not, remove it in `job.template.sh` and the three
   `job.sh` files under `postprocess/`.
   `star-pod.sh` is separate: it reads the key itself from `~/.config/starccm/pod.key`.
3. **Match the STAR-CCM+ version.** Do this before any job. Changing the module in step 1 does not change the
   version the scripts write in their records: those are fixed text, not a check of what ran. The cluster jobs and macros were tested on 20.04.007-R8. The
   version is written into the job scripts and the saved-state checks, so search for `20.04.007`, change
   every one and retest. `star-pod.sh` expects a 21.04.007 install in
   `~/Siemens`; set `STARCCM_BIN` to the full path of your own `starccm+`.
4. **Use your own part names.** These lists hold the team's boundary names and must match
   your `.sim` file:
   - `cluster-jobs/templates/FirRun.java`: `car` in `prepareTelemetry()`
   - `cluster-jobs/templates/monitoring.py`: `CAR_BOUNDARIES`, and `REPORT_DEFINITIONS` and `CORE_REPORTS` for the
     saved report names. Anything missing from these lists is dropped without a message.
   - `postprocess/shared/engineering-results.mjs`: `DESIGN_WHEELBASE_M`, an example wheelbase used for the
     front/rear balance. Set your own.
   - `postprocess/completed-exports/field/templates/ExportResultSweep4K.java`:
     `CAR_NAMES`, `CORE_CAR_NAMES`, `NON_CAR_NAMES`
   - `postprocess/completed-exports/mesh/templates/ExportMeshGallerySweep.java`:
     `COMPONENTS`, `CAR`, `CAR_ALIASES`, `CORE`, `CONTEXT`, `EXCLUDED`
   - `postprocess/completed-exports/mesh/templates/validate_output.py`: `CAR`,
     `CAR_ALIASES`, `CORE`, which must match the macro above
   - `postprocess/completed-exports/field/templates/contracts/`: the scenes and planes
     each render expects
   - `postprocess/engineering-results-any/ExtractEngineeringResults.java` and
     `cluster-jobs/InspectSetup.java`: the report and boundary names they look up

   The `.sim` file must also already contain what each part looks for. The setup report lists reports, criteria and scenes, but not a
   scene's displayers; look at those in STAR-CCM+. Check before paying for a run:
   - Solving: an active stopping criterion named `Maximum Steps`.
   - Mesh pictures: a scene named `3D_Mesh_Scene` with a displayer named `X Normal Mesh PLane` (spelled like that).
   - Force extraction: a force coefficient report (`Full_Car_Cl` or a name you pass) pointing along -z, using
     static pressure, whose reference area is exactly one saved frontal area report, and a pressure scene. Its frame
     has +x forward and +z up.
5. **Replace the machine file step.** `job.template.sh` calls `slurm_hl2hl.py`, a helper the
   Alliance clusters provide. Elsewhere, write `$work_dir/machinefile` yourself, one
   `host:cores` line per node. The template is not a finished script: `buildPackage` in
   `cluster-jobs/lib/fir-package.mjs` fills in its `@@...@@` fields. The team's cluster kept runs
   in `/scratch/<user>/aero`; search for `/scratch/` if yours differs. If your cluster has no
   base module like `StdEnv/2023`, delete only that word from the `module load` lines; the STAR-CCM+ module is on the
   same line. `my-site.json` does not accept blanks: with no GPU account, repeat the normal one.
6. **Check the machine size.** The templates assume nodes with 192 cores and up to 750 GiB.
   Search for `192`, `168`, `750`, `725` and `650` in `cluster-jobs/lib/` and `postprocess/`. They also assume that
   Slurm sets `SLURM_TMPDIR` to a fast local disk, that memory use can be read from cgroups, and that STAR-CCM+ uses
   Open MPI 4 (`-mpi openmpi40`). Check these in your cluster's documentation.
7. **Open the connection yourself.** The `*_operator.py` scripts never sign in. They reuse an SSH connection
   you opened. Each folder's README says how. They also expect the usernames set in step 1.
   `engineering_operator.py` requires that open connection. `export_operator.py` runs whatever `ssh` command you give
   it, so include `-o ControlPath=...` and `-o BatchMode=yes`, or it may open a new one.
8. **Start small.** The team's launcher, which uploads and submits jobs, is not included. For a first solve of a file
   that already has a mesh:

   ```sh
   node cluster-jobs/make-job.mjs copy.sim first-job --policy fresh --iterations 5 --cores 32 --ram 120 --hours 1
   ```

   This only writes files. Use `fresh` for a mesh with no solution yet, or to start again from zero. Use
   `resume` only if the file holds a saved solution to continue; without one the job fails after it starts. Allow time for starting,
   loading, saving and checking, not only for the iterations. Then:
   - read `first-job/job.sh` and check the account, cores, memory, time and modules;
   - on the cluster, make a private directory first: `mkdir -p -m 700 /scratch/USER/aero/first-job`. The scripts expect
     that `aero` folder. Run `chmod 700` on it if it already existed;
   - upload the files into it, and the simulation as `input.sim`. Run `sha256sum -c input.sha256` there;
   - in that directory run `sbatch --test-only job.sh`, which submits nothing;
   - tell the person the largest possible cost, and get a yes;
   - run `sbatch job.sh` once and write down the job number. If the reply is lost, look in `squeue` and `sacct`
     before doing anything else. Results appear in `results/<job number>/`.

   The files pass this repository's checks, but this exact path has not been run on a real cluster.

## Without Slurm

There is no ready-made single-computer version. `run_job.py`, `guard.py` and `FirRun.java`
read `SLURM_JOB_ID`, `SLURM_TMPDIR` and `FIR_*` variables that `job.template.sh` sets, so a
local wrapper has to set the same ones and drop the `#SBATCH`, `module` and machine-file
lines. That has not been built or tested here. `star-pod.sh` is the part known to work on a
workstation.

## What the tests tell you

The tests should still pass after step 1. Tests
cannot show that a macro works with your `.sim` file; only a small real run can.
