# Extract CoP and vertical ClA from a completed solve

The package never solves, initializes, clears, remeshes or saves a simulation.
STAR opens a unique node-local disposable copy with autosave disabled. Original
and copy must pass SHA-256 and metadata checks before and after extraction.

## One UC27 run

From the repository root on Windows:

```powershell
py -3 postprocess/engineering-results-any/engineering_operator.py prepare 65441349 --date 20261017 --result-path /scratch/cfdreader/aero/my-run/results/65441349/result.sim --expected-iteration 2000 --expected-cells 254574767
```

The path uses the second account, `cfdreader`. If your own account owns the result, put your username in the path
and add `--fir-user YOUR_USERNAME`; the two must match.

This creates an **offline pending plan**, not a readiness claim, in
`postprocess/engineering-results-any/.state/65441349/`. Optional
`--expected-size BYTES` and `--expected-sha256 SHA256` pin the completed result.
Without a SHA pin, the Fir guard computes and records the source SHA before
copying, then enforces it throughout.

Before submission, a separately authorized operator must compile the prepared
`ExtractEngineeringResults.java` against an installed Siemens 20.04.007-R8
SDK without running STAR, inspect the exact saved names, and review the package.
Local javac tests compile only the actual discovery helper, not STAR APIs.

Submitting asks for one node with 192 cores and 725 GiB for up to two hours, so up to 384 core-hours. Get approval first.

Later, from Linux or WSL with the same package and `.state` plan, Python 3.11+ and an SSH
connection you opened with `ssh -M -S ~/.ssh/cluster-USER USER@HOST`:

```bash
python3 postprocess/engineering-results-any/engineering_operator.py submit 65441349
python3 postprocess/engineering-results-any/engineering_operator.py status 65441349
python3 postprocess/engineering-results-any/engineering_operator.py recover 65441349
python3 postprocess/engineering-results-any/engineering_operator.py fetch 65441349 engineering-guarded.json
```

Before remote staging/submission, the helper requires the exact source job to be
`COMPLETED` and a nonempty, non-symlink `WorkDir/results/JOB/result.sim`, resolving
WorkDir from `sacct -j JOB -X`. Pins must agree; stat records the completed size.
Only allowlisted source files and metadata are staged. The run directory is
`/scratch/USER/aero/engineering-results-JOB-YYYYMMDD` (USER is cfdreader or cfdops); job name is
`engineering-JOB`. Local journals and a Fir target-wide exclusive intent reject
repeat submissions across dates/state directories. Never delete an intent to
retry: recovery requires one exact scheduler name/directory/time-window match
and never submits. An incomplete source creates no extraction package.

Fetch accepts only small named evidence files (2 MiB maximum), never SIM files.
Fetch `target.json`, `native-evidence.json`, `engineering-guarded.json`,
`job-complete`, `source.before.json`, `source.after.json`, `staged-copy.json`,
`staged-copy.after.json`, and `package.sha256`, then qualify:

```bash
python3 postprocess/engineering-results-any/qualify_snapshot.py postprocess/engineering-results-any/.state/65441349/extraction-EXTRACTION_JOB qualified-65441349.json --package-inspection postprocess/engineering-results-any/.state/65441349/package-inspection.json
```

Submit/recover stores that resolved package inspection locally. Fetch/output
files are create-only. Qualification preserves the website contract; it does
not publish. Other completed solves can supply their own optional pins.

The qualified file holds checked raw values. To get ClA, drag area and front/rear balance, pass it through
`validateEngineeringResults` and then `deriveEngineeringResults` in `postprocess/shared/engineering-results.mjs`;
`test_qualify_snapshot.py` has a working example. Two balances come out: one from the axles saved in the file, and
`reference_balance` from `DESIGN_WHEELBASE_M`, which is an example value until you set your own. x points forward
and downforce is along -z.

## Definitions and discovery

Vertical ClA = saved positive-downforce coefficient along lab -z times its exact
evaluated reference area. Dynamic pressure uses that coefficient's own density
and velocity, including `mag($${Air_Speed})`. The whole-car ClA is taken
from the saved Full Car CLA report when there is one (below). The coefficient's exact `${saved-report-name}` area
reference must identify a FrontalAreaReport.

Reports, representation, scene, region and boundary roles are discovered by name
and recorded with force selections and boundary/part surfaces. Missing,
ambiguous or incorrectly typed objects fail explicitly. Exact overrides use
`--names-json names.json`, e.g. `{"cl":"Full_Car_Cl","region":"Fluid",
"ground":"Road","symmetry":"Mirror","front":"Front Wheels",
"rear":"Rear Wheels","scene":"Pressure"}`. Each wheel role requires one
boundary with one supported saved rotation axis; unsupported layouts fail
qualification.

Transient Center of Loads and independent origin Moment reports inherit Cl's
force selection/settings. `My = residualMy + z*Fx - x*Fz` must match the
independent report. Ground-plane CoP is `(z_ground*Fx - My)/Fz`; front fraction
is `(x_eq-x_rear)/(x_front-x_rear)` from saved rotation axes, not accepted CAD
axles. Signed fractions outside the span remain; near-zero Fz supplies no
balance. Optional saved `Full_Car_CoP` stays separate for website compatibility.
Whole-car ClA is 2 times simulated half only after native symmetry-boundary,
one-sided negative-y domain/car bounds and unidealized-report evidence qualify.
This is a modeling convention, not physical validation or engineering acceptance.

Whole-car ClA from the saved report: the macro evaluates exactly one
`ForceCoefficientReport` named "Full Car CLA" (any case, spaces or underscores;
`Full_Car_ClA` matches, `Full_Car_Cl` does not) whose saved force direction
is laboratory -z (downforce; otherwise, or unreadable, it is not used) as saved, records it in
`native-evidence.json` (`cla_report`, with its definition) and carries
{name, value, reference_area_m2} in the candidate; the qualifier requires the
exact same numbers. The website then shows that value as the whole-car ClA with
its reference area and no factor, and warns (never rescales) when the area is
not 0.5 m² for the qualified half car or 1 m² for a qualified full domain.
Missing, ambiguous, another class or a failed evaluation is recorded as
{status} and the Cl × area derivation above stays, labelled as the fallback.
A non-finite direction is recorded as null (`direction-unreadable`), never as
NaN. When both part selections are readable, `parts` (same or differ, against
the saved `Full_Car_Cl`) is recorded and carried; differ is a warning only.
Snapshots from older macros carry neither field and display as before.

Half car or full domain is decided from the solved sim by the slice-video rule
(`DomainKind`, the same as `ExportResultSweep4K.java`): full only when no
symmetry boundary lies on y=0, the car reaches at least 0.1 m to both sides of
y=0 and the fluid extends beyond it on both sides. The job log prints
`AERO_DOMAIN_KIND=half|full ... reason=...`; `native-evidence.json` keeps the
full record (`simulated_domain`) and the snapshot keeps `domain` {kind, reason}.
A full domain (yaw/pitch/roll by rotating the tunnel around a fixed car) has
no symmetry role, so a `Former Sym Plane` wall is never used, and
`target.names.symmetry` is refused. Its values are full-car values as saved,
never scaled; its geometry scope is `full-domain`. Anything not proven full,
including a failed read, is a half car and still requires its symmetry boundary.

Resources: one 192-core, 725 GiB node, two hours; 168 MPI ranks / 16 render /
8 helper CPUs; 30-minute STAR deadline; 650 GiB total-cgroup guard including
cache. Existing protected license values stay redacted.

## Local verification

```powershell
py -3 -m unittest discover -s postprocess/engineering-results-any -p "test_*.py"
```

Evidence tier: **fixture/local**. Tests use small synthetic files and mocked
scheduler/SSH calls, the real website validator, and javac/java helper checks.
Implementation used no cluster access, transfer, submission or STAR execution.
Native SDK compilation, result identity, saved names, Air_Speed evaluation,
symmetry bounds, axes and moment/force checks remain for an authorized operator.
