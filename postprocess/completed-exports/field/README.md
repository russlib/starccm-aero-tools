# Source-bound field exports

`builder.prepare(source: dict, target: str, destination: pathlib.Path) -> dict`
creates a new package without opening a Fir source or making network calls. The
source has exactly `job_id`, `path`, `sha256`, `bytes`, `iteration`, and `cells`.
All are required. `job_id` is a positive numeric string; hash is lowercase
SHA-256; numeric values are positive bounded integers, never booleans. `path`
is canonical `/scratch/.../results/<job_id>/result.sim`. Runtime source guards
must independently establish that this path resolves to the expected regular
file, size, and complete hash. Metadata alone does not establish source identity.

Targets are `pressure-x`, `pressure-y`, `pressure-z`, `vorticity-x`, `velocity-x`, `velocity-y`, `velocity-z`, `streamline-stills`, `streamline-stills-velocity`, `bottom-stills-pressure`, `bottom-stills-wall-shear-stress`, `bottom-stills-rear-wing-pressure`, `bottom-stills-rear-wing-wall-shear-stress`, `rear-stills-rear-wing-pressure`, `rear-stills-rear-wing-wall-shear-stress`, `cp-sweep` (see Cp vs x at every y station, below) and `radiator-stills-upstream-pressure` (see Radiator face still, below). Each
package is pinned to one source and target and contains only its target contract.
An existing destination, including an incomplete one, is always refused. No
pre-existing export package or original kernel is rewritten. `export-plan.json`
(schema 1, kind `field`) binds source, target, and the names, byte sizes, and
SHA-256 of all nine runtime files, excluding the plan itself. It also declares
`preview-` and `render-` output prefixes and the separate encoder contract.
The operator verifies this exact closure before source-only staging.

The maintained kernel is `templates/`. `builder.TOKEN_COUNTS` explicitly audits
all identity/target token sites. Adding or removing a site requires updating that
audit; substitutions use only the seven fixed tokens and validated values. Eight
source-specific script copies must never become independently maintained code.
Pressure-X shares the strengthened car-region, bounded proxy, scalar field, SI
units, and saved Laboratory plane-axis checks. Its saved displayer is `X Plane`
and saved input is `X Normal Velocity Plane`.
Later sims rename that plane `X Normal Plane`, so the X targets accept exactly
the names in their contract's `saved_input_names` (the macro's `X_INPUTS` list
must match). Any other name, a non-Laboratory frame, a normal off the X axis or
anything but one plane section still fails, and `render-config.json` records the
saved plane's actual name. Y and Z keep their single exact name.

Multi-region sims (porous radiator/fan regions beside the main fluid region, any
names) are supported. The car region is the one region owning the 13 car
boundaries, gathered across every region. Sweep section planes cut every fluid
region, so a cut through the radiator shows it; `render-config.json` records the
car region as `saved_region` and the cut regions as `plane_regions`. The saved
plane may select several regions but must include the car region. A
single-region sim behaves as before.

Car parts evolve. The 13 classic car boundary names are the starting set; a
later STAR name may fill a classic slot (`Wing Mounting` replaced `Rear Wing
Mounting` and covers the front and rear mountings; the classic name wins if both
exist). Only the seven main bodies (Bodywork, Chassis, Front Wing, Percy, Rear
Wing, Undertray, UC26 Suspention) are required; another missing part is recorded.
Every other wall of the car region that is not ground, symmetry, tunnel or a
region interface (detected by its InterfaceBoundary class) is an extra car
surface (Sidepods, radiator and fan shrouds), drawn and framed with the car. The
tunnel names include `Former Sym Plane`, the old y=0 boundary that a full-domain
sim keeps as a slip wall; a tunnel wall with any other new name would be framed
as car, and the `Non-car bounds` error then lists the extra car surfaces. A
saved car-surface source must show every present classic part and nothing beyond
the car surfaces. When anything differs from the classic car, render-config.json
carries `car_parts` (`renamed_car_boundaries`, `extra_car_boundary_names`,
`missing_car_boundary_names`, `unclassified_boundary_names`, each only when
non-empty), so a classic car adds no car-part fields (its config still changes
where it hashes the new macro or package). When no saved car-surface source
matches, saved-scene-metadata.txt rows also list each displayer's
`lacks_car_boundary_names` and `outside_car_boundary_names` (sorted, at most 40
each); a run that finds its source writes them as before.

Every sweep target uses a linear upper-to-lower sweep at 3840x2160 and 30 fps.
Frame counts come from the target contract: every sweep uses 210 (7 seconds;
until December 2026 velocity-Y used 300 and the others 450). Frame i of N sits at
start + (end - start) * i / (N - 1), so frame 0 and frame N-1 are the sweep ends
whatever N is. The builder pins the macro, encoder, plan
and preview indices to that count. Preview indices are 0, N/4, N/2, 3N/4 and N-1
(integer division): 0, 52, 105, 157, 209. Every pressure
axis intersects its padded car sweep interval with the actual fluid section regions' bounds,
insets clamped boundaries by 0.0001 m, preserves the camera crop, and records
clipping and legend evidence. On a half car, pressure-X retains the historically
approved r3 legend position `[0.64, 0.24]`, avoiding the excess whitespace from the
farther right placement. Pressure-Y/Z retain `[0.85, 0.24]`; vorticity-X retains
`[0.64, 0.24]`. A full-domain sim lays out its own section and legend (see
Full-domain sims below). The encoder checks each pressure legend against its own target
contract. The exporter preserves exact scalar source and
saved field references, uses the actual simulated domain (half or full) without mirroring, and hides
the body. Vorticity remains the built-in Laboratory component zero, with saved
fixed scalar range. These are display choices requiring visual preview review.
Pressure and vorticity sweep planes use Smooth Filled contours, set explicitly. On
the saved pressure X Plane displayer of 65135225 (Fir job 2365720), Automatic
resolved to cell Filled, which draws each cell edge as a stepped colour boundary
(#167). Vorticity uses its own saved displayer and is covered by its per-target
preview; follow-up #226 tracks those preview checks and re-rendering published
sweeps. `render-config.json` records `fill` and `saved_fill`. Velocity planes are
LIC vector displayers with no fill (see below).

### Pressure sweep LIC look

the team's post-processing setup (2026-11-22) adds, in the saved `Total Pressure
Coefficient` scene, one vector displayer per axis: `X Plane WITH LIC`, `Y Plane
WITH LIC` and `Z Slice WITH LIC` (the contracts' `lic_displayer`). Each draws the
built-in Velocity as Line Integral Convolution streaks coloured by Total Pressure
Coefficient. When the displayer for the sweep's axis is saved, the pressure sweep
draws that look on a new vector displayer on the swept plane. It copies the
saved colour range, colour map, reverse and number of colours, the LIC intensity,
noise frequency and line length, the projection, and the vector units, clip,
range and automatic range mode. It requires LIC mode, SCALAR colouring by the same
Total Pressure Coefficient field as the scalar plane, dimensionless units, a fixed
(never automatic), finite, increasing colour range, usable LIC settings, and one
saved plane accepted by `saved_input_names`. Anything else, several displayers of
that name, or one that is not a vector displayer, fails before any frame, and
`render-config.json` `pressure_look` records why. The legend keeps the scalar
sweep's title, position, size, five labels and `%.2f`; the camera and frames do
not change. A LIC pressure sweep re-reads its display and colour mode after the
first frame into `display-mode-after-print.json` instead of the Smooth Filled
check, and the encoder requires that file and accepts the saved range in place of
the contract's `[-1, 1]`.

Without the LIC displayer (every sim saved before this setup), the scalar plane
is drawn exactly as before and `pressure_look` records `look: scalar`. The scalar
plane displayers (`X Plane`, `Y Plane`, `Z Plane`) stay required either way.

On job 5079925 with the team's changes (preview 5297239), the team's own saved range of -1
to 1 puts the freestream at the top end colour, labelled `> 1.00`; the wake uses
the whole range. His own print of the displayer looks the same.

For those scalar planes the exporter also checks the style STAR actually draws (effective fill mode).
STAR resolves it only when it draws: in STAR 20.04 `Scene.initializeAndWait()`
does nothing, and Fir job 2378972 read a stale Filled after it, which became Smooth
Filled only after the first print. The read after `initializeAndWait()` is
therefore diagnostic only and never fatal. The check that counts always runs right
after the first frame is printed, whatever the earlier read said, and the job fails
there, before any further frame, unless the style is Smooth Filled.
`render-config.json` is written before the frames, so the result goes to
`effective-fill.json`: `effective_fill`, `effective_fill_checked` (always
`after_first_frame`), `effective_fill_after_init` (the diagnostic pre-print read)
and `render_config_sha256`. The encoder refuses a render unless that record matches
the render's configuration, says Smooth Filled (`NODE_FILLED`) and was checked
`after_first_frame`.

The render job freezes its runtime files to a private Slurm temporary package,
uses a distinct regular source copy, and hashes source/copy/package before and
after execution. It rejects any target other than the pinned one. Full render
requires the exact reviewed preview configuration and SHA; the Java exporter
recomputes configuration and requires byte equality before exporting any frame.
Completion records bind source path, source job, source SHA/size, iteration,
cells, sweep ID, contract, macro, frozen package and configuration hashes.

Resource contract: one node, 192 CPUs, 725 GiB, 168 MPI ranks, 16 render threads,
8 helper CPUs. The 5-second cgroup sampler includes job descendants and cached
memory. Missing/invalid current or sampled-peak telemetry fails closed before
child startup, during rendering, and on the final sample. Any sampled current,
peak, or sampled peak at 650 GiB aborts the process group. Existing 6900-second
runner deadline, 15-second termination escalation and 2-hour allocation remain.

`encode.sh` is a separately allocated, separately frozen 2-CPU/8-GiB encoder, with
30 minutes for most targets and 90 for velocity. It requires a completed contract-sized render and rejects preview output. The encoder
revalidates source/target/axis/units/proxy/clipping/metadata, verifies 4K PNGs,
fully decodes frames and outputs, and writes 4K plus 1080p H.264 variants with
hashes. Original PNG frames remain. The MP4s are lossy display renditions.

Offline checks (no STAR or scheduler use):

```powershell
py -3 -m unittest discover -s postprocess/completed-exports/field -p test_*.py
```

Tests generate differing coarse/fine identities and seven independent sweep targets plus streamline stills;
exercise clipping and legend evidence on all pressure axes; reject malformed
source metadata, stale config/target/frame sources and source identity changes;
check create-only behavior, original preservation, LF text and complete package
hash closure; and prove unavailable telemetry prevents child startup. A POSIX
fixture also proves telemetry loss/650-GiB abort kills a harmless child; it skips
on Windows. Where a local STAR-CCM+ 20.04 install exists (default
`C:\Program Files\Siemens\20.04.007-R8`, or `AERO_STAR_API_JARS` and
`AERO_STAR_JAVAC` for its `modules/ext` jars and JDK 21 `javac`), one test
compiles the whole macro against that Java API; otherwise it skips. Synthetic
checks do not establish STAR rendering or engineering acceptance. Real separate
previews remain required.

## Full-domain sims and the fluid attitude

Half-car sims are cut on a y=0 symmetry plane. A full-domain sim keeps the car
fixed in the Laboratory frame and rotates the whole fluid volume (the tunnel box)
to apply yaw, pitch or roll. The macro decides which one it has from the solved
sim, never from an operator flag (`DOMAIN_RULE`, the contracts' `full_domain`
`detection`). A source is full only when all of these hold:

- every symmetry boundary of the fluid regions has known extents, and none lies
  on y=0 (both y ends within `tolerance_m` 0.005 m). A symmetry boundary off y=0,
  such as a slip side wall of a rotated tunnel, does not count;
- the car reaches at least `car_side_m` 0.1 m to each side of y=0;
- the fluid extends beyond the car on each side in y by more than `tolerance_m`
  (any real tunnel wall clearance passes, including the bounds of a rotated box).

Anything else keeps the historical half-car rendering. That includes a half car
whose bounds poke a few millimetres past y=0 (it fails the 0.1 m car rule), with
or without a symmetry-type boundary, unreadable fluid bounds, contradictory
evidence such as a y=0 symmetry plane beside a whole car, and any exception while
reading bounds, boundary types or symmetry extents. The check never fails a
source. Only a full source gets new behaviour. Every sweep and streamline-stills
job writes one log line with the evidence and the decision, for half and full
alike, for example `AERO_DOMAIN_KIND=half car_y=[-0.8, 0.006] fluid_y=[-10.0,
0.006] symmetry_on_y0=1 symmetry_unknown=0 reason=1 symmetry boundary(ies) on
y=0`. A half source adds nothing to `render-config.json`.

For a full domain the sweeps change only in what they say and how the section and
legend are laid out:

- `render-config.json` `data_domain` is `actual simulated full domain, no
  mirroring`, `frame-metadata.csv` rows say `actual simulated full domain`, and the
  label's second line starts `Raw full domain`. The config also records the
  evidence (`simulated_domain`: the tolerances, car and fluid y bounds, and every
  symmetry boundary with its y extent) and the legend layout (`legend_layout`).
- The section (the crop box on screen) is made as large as the frame allows
  (`sweepFullLayout`, the contracts' `layout_rule`). The reserved areas, each kept
  0.02 clear, are:
  - the two-line caption, with room for the longest plausible attitude text (all
    five parameters, 150 characters): x up to 0.92, y up to 0.08;
  - STAR's axis triad: x up to 0.13, y up to 0.24;
  - its watermark ("Simcenter STAR-CCM+"): x up to 0.245, y from 0.93.

  The legend's bar, labels and estimated title (r3/r4 text sizes, a 30-character
  title, centred on the bar's right edge) need room on the right, 0.02 after the
  section. Every free window bounded by these areas and the 0.02 frame margin is
  tried. The crop is fitted at its own aspect ratio into the window that gives the
  largest section. The section and legend are then centred together across that
  window, and the section is centred in its height. The parallel scale and focal
  point follow from the section. The legend bar sits 0.02 plus the title's overhang
  to the right of the section, at y 0.24.

  Before any frame the macro checks that the section stays inside the margin and
  clear of the reserved areas, and that the legend stays inside the image, clear
  of the section and the reserved areas, and above the lower-third band (y 0.14).
  Half-car sweeps keep their camera and legend: a half-car X section ends at y=0,
  about 0.54 of the width, which is why the r3 review could pull its legend in to
  0.64.
- For an example full-domain X sweep (a 4:3 crop), the section is x 0.173-0.781, y 0.10-0.91 of the frame, with
  the legend bar at x 0.854. The window below the watermark and right of the triad
  binds, and a brute-force search over placements finds no taller legal section.
  Y and Z gain about 9% over their earlier framing, which used 0.72 of the width
  where 0.78 is free.
- The caption and triad areas and the title width are estimates from the first
  full-domain renders (1920 px: triad x 0.047-0.112 and y 0.097-0.208; caption y
  0.028-0.065; watermark x 0.015-0.241 and y 0.940-0.977).
- The encoder accepts the half-domain wording as before, or a full-domain render
  whose evidence satisfies the contract's own rule and tolerances. It checks that:
  - the evidence's car bounds produced the recorded crop, and its fluid bounds
    match the recorded clipping bounds;
  - each symmetry boundary's y=0 flag agrees with its recorded extent;
  - the recorded section frame matches the one recomputed from the crop and the
    camera, stays inside the contract's frame margin and clears its reserved areas;
  - the recorded legend (its position is no longer fixed) stays inside the image,
    above the label band and clear of the section and the reserved areas, and the
    clipping record's legend position is that same x at y 0.24;
  - the frame rows carry the full-domain wording.

  Any mix fails.

The streamline stills record the full-domain `data_domain` and `simulated_domain`;
their framing already fits the raw car. The bottom stills keep their own rule: a car
spanning y=0 is drawn whole and not mirrored (`data_domain` `whole car simulated,
no mirroring`), so their contracts are unchanged. The mesh gallery and mesh X sweep
render a full-domain source with their own centred framing, using this macro's
domain rule byte for byte (see the [mesh README](../mesh/README.md)).

A full-domain sweep's lower third also shows the fluid volume's attitude and the
car setup when the solved sim has the global parameters `Yaw_Angle`,
`Pitch_Angle`, `Roll_Angle`, `Ride_Height` or `Steer_Angle` (the front wheel
angle), for example `Raw full domain | spatial sweep | +Y right / +Z up | Yaw 8
deg | Pitch 0 deg | Roll 0 deg | Ride height 45 mm | Steer 2.5 deg`. The names
are defined once, in `ATTITUDE_PARAMETERS` in the macro; rename them there. They are read from the live sim's global parameters
(the solved source of truth), not from the submit-time `variables.json`.

- Each value is evaluated (`getSIValue`, converted to the parameter's own units by
  STAR's `Units.convertOutput`), so a definition of `2 * 4` in degrees shows `8`. It is shown with at most
  two decimals, trailing zeros trimmed (`7.5`, `7.46`), followed by the units' name.
  A dimensionless angle is shown in `deg` by the team's convention. Ride height is
  a length: it keeps up to four decimals so a height in metres shows as entered
  (`0.035 m`), and a dimensionless one is shown as the bare number, never `deg`.
- Missing parameters are left out, and the rest keep yaw, pitch, roll, ride
  height, steer order. A
  parameter of one of these names that is not a scalar, cannot be read, or is not
  finite is also left out, and the reason goes to
  `render-config.json` `fluid_attitude_warnings` and the log
  (`AERO_ATTITUDE_WARNING=`). It never fails the render.
- `fluid_attitude` records each shown value with its definition and SI value, so
  preview approval binds them.
- The attitude joins the second label line rather than adding a third, which
  would reach the axis triad. With all five parameters the line runs to about
  0.92 of the width, into the empty bottom-right corner below the legend; the
  reserved caption area was widened to match, which leaves every section and
  legend position computed so far unchanged.

Half-car sweeps never read these parameters: their label text and render
configuration fields are as before.

Not verified natively: no full-domain sweep or attitude label has been rendered by
STAR yet, `getSIValue` on an expression parameter is unproven, and the legend
clearance is an estimate. The first full-domain preview must be checked by eye.

## Velocity planes and individual streamline stills (#181/#184/#185)

The velocity X contract serves both #181's slice along the car and #185's X
sweep. Y/Z complete #185. Each uses the existing saved Laboratory pressure-plane
geometry as a read-only axis/input/representation check. The car stays hidden;
clipping, contract-sized 4K frames, preview approval and the two video renditions follow the
pressure pipeline. Velocity also requires the fluid-region clipping evidence
(the historical metadata key remains `pressure_axis_clip`). Native preview must
check saturation, actual field identity, empty sections and legend/camera layout.

Each velocity plane follows the sim's `Velocity Planes and Surface Pressure`
scene (the contract's `velocity_look`). A saved scene can't be swept, so a new
private vector displayer of the built-in Velocity on the swept plane is drawn
as Line Integral Convolution (LIC) streaks, always with the `blue-yellow-red` colour
map. The range comes from the saved plane's own colouring, one side at a time: its vector
magnitude when coloured by its vector, or its colouring scalar when that is the built-in
Velocity magnitude. Only fixed endpoints are read, each in SI, so `220` typed in kph and
`2*mag($${Air_Speed})` both read 61.1 m/s. A fixed side keeps its saved value; an automatic
side takes 0 (min) or 2 x |Air_Speed| rounded to the nearest whole m/s (max). A negative,
non-finite or unreadable fixed endpoint, a range that is not increasing, or any other
colouring falls back to 0 to 2 x |Air_Speed|. A saved 0 to 25 m/s still renders 0 to 25;
UC27 at 110 kph (min automatic, max `2*mag($${Air_Speed})`) renders 0 to 61.1. The encoder
rederives the range from what the macro recorded. Legend labels take round steps when the
range allows (0, 5, ... 25) and otherwise six labels with the fewest decimals that keep them
distinct (0 to 61.1: 0, 12, 24, 37, 49, 61; 0 to 1: 0.0, 0.2, ... 1.0). `render-config.json` records the range used and its source. The saved
plane for the axis is the velocity vector displayer with a plane section normal
to it in Laboratory coordinates, named `<axis> Normal ... Plane` (UC27: `X Normal
Plane`, `Y Normal Plane`, `Z Normal Velocity PLane`). A lone plane with another name
also counts, unless its name says it shows part of the car, as `Front Wing Flow
Conditioning 1 Plane` does. Its LIC intensity (unchanged, even above 0.5), noise
frequency, line length, projection and number of colours are copied, and the saved
scene stays read-only.

The streaks follow the copied projection, but the colour is the Velocity magnitude
scalar (`colour_mode` `SCALAR`), so the legend is true for any projection. With
`VectorColorMode.VECTOR`, a tangential plane would plot in-plane speed under a
velocity magnitude legend.

| `velocity_look.path` | When | LIC and colour map |
| --- | --- | --- |
| `saved-scene` | saved plane found, it is a usable LIC with `blue-yellow-red` | saved |
| `saved-scene-partial` | saved plane found, but not a usable LIC or another colour map | saved where usable, the rest explicit |
| `explicit` | no such scene, no single saved plane, or unreadable (older sims) | intensity 0.5, STAR's own noise frequency and line length, STAR's predefined `blue-yellow-red` |
| `failed` | STAR batch refuses LIC or the colouring, or there is no `blue-yellow-red` table | job fails before any frame; `render-config.json` holds only `failure` and what was read |

`render-config.json` records the path, every fallback in `reasons`, the source of
each setting and the saved values next to the applied ones. The vector displayer
has no fill, so `display-mode-after-print.json` replaces `effective-fill.json` for
these targets. That re-read guards against the server reverting the properties.

These checks don't prove the look. A real preview must be checked by eye on the
first Fir run: streaks drawn on the moving plane, colour and legend agreeing, and the
flow speeds believable for the case.

LIC frames are slow: on run 5339916 (94 M cells, 64 CPUs) the pressure LIC sweeps
took about 5.4 s per frame, so 450 frames need about 47 min with loading.
Pressure-y and pressure-z stopped at frames 396 and 444 under the old 45 min
limit (Fir jobs 5362568 and 5362580), so videos now get 90 min (96 core-h cap;
billing is on elapsed time).

A render stops early only when it clearly can't finish, timed from the end of the
first frame against the job end less 150 s. Its reason goes to
`frame-budget-stop.json`, which can be fetched from the failed job's output.

- From frame 10: the frames left can't fit even at 6 times the fastest frame so far.
  At 40 s per frame this stops about 7 min in.
- From frame 45: they can't fit at 3 times the median of the last 31 frames, for 45
  checks in a row.

A sweep that fits and whose frame times stay within a factor of 3 of each other is
never stopped, and a single storage stall doesn't count against the median. A
render that speeds up by more than these factors after a long slow stretch could
still be stopped, for example if all of its first 10 frames stall. Measure the first
Fir run before trusting this.

Noise-like LIC frames also encode more slowly: a synthetic worst case took about 30
min on a desktop, with Fir unmeasured. Velocity encodes therefore get 90 minutes.
A failed or timed-out encode keeps its finished render: an operator can
run one `encode-retry` of the same frames, under its own billing charge and
submission key.

Two stills targets share one macro path (`exportStills`, switched on the target
id) and differ only in the car surface, the streamline colour map and the
legends:

| Target | Car surface | Streamline colour map | Legends |
| --- | --- | --- | --- |
| `streamline-stills` | saved surface pressure scalar | plasma-like: dark blue, purple, pink, orange | pressure above velocity |
| `streamline-stills-velocity` | one constant light grey (RGB 0.78) | full spectrum: blue, cyan, green, yellow, red | velocity only |

Everything else (views, framing, parts enumeration, read-only saved scenes,
velocity range, colour-map lifetime, acceptance) is the same. Each target has
its own contract (`contracts/<target>.json`), its own runtime package and its
own preview approval.

`streamline-stills` and `streamline-stills-velocity` enumerate saved `star.vis.StreamPart` derived parts, sorted
by their names. It never creates streamlines or changes seeds, integration,
reports, regions or physics. One derived part can contain several seeded curves;
this contract isolates the saved part, not each curve inside it. Inventory is
written before scene selection. Zero parts, duplicate names or more than 100
parts fail clearly without rendering or completion. No subset is silently
accepted. A read-only inventory is needed before approving a larger collection.

In `streamline-stills`, surface pressure uses a saved scalar displayer of the built-in `Pressure` field
on exactly the 13 car boundaries. UC27 sims repeat one "Surface Pressure"
displayer in three scenes, so the one in `Streamline_and_Surface_Pressure`
(the contract's `pressure_preferred_scene`) is used. Without that scene, the
candidates must be equivalent (field, parts, units, range, colour map, fill);
otherwise the job fails and lists them. Its representation must resolve to
Volume Mesh; SI pressure units and a finite saved range are mandatory. Missing
or ambiguous candidates retain `saved-scene-metadata.txt` and fail before
images. The new surface displayer copies that field, fixed range, fill and colour
map. All saved scenes and derived parts remain read-only even in the private
copy. Confirm the candidate scene/displayer and its range in the source preview.

Surface Pressure Coefficient (the team's post-processing setup, 2026-11-22; the
contracts' `surface_coefficient` and `surface.coefficient`): the displayer named
`Surface Pressure` in `Streamline_and_Surface_Pressure` decides the car surface
field for `streamline-stills` and `bottom-stills-pressure`. If it shows the
built-in `Pressure`, the Pa rules above apply unchanged. If it shows the built-in
Pressure Coefficient (function `PressureCoefficient`, exact class
`PressureCoefficientFunction`; never Total Pressure Coefficient or a user
function) on exactly the car surfaces, it is the only candidate and the car is
coloured by it over a fixed -2 to 2, whatever range or automatic range it was
saved with (the team saved it with automatic BOTH). The legend is dimensionless, titled
`Pressure Coefficient` (STAR adds no units), with five labels `-2 -1 0 1 2`
(`%.0f`); values beyond the range take the end colours and STAR marks the end
labels `< -2` and `> 2`, as it does for Pa. Any other field or displayer type,
several displayers of that name, or a coefficient displayer that is not on exactly
the car surfaces fails. Another scene's displayer is never used in its place:
without this rule the new source would silently have taken the `Total Pressure
Coefficient` scene's Pa `Surface Pressure`. `render-config.json` records units
`dimensionless`, `range`, `saved_range`, `saved_auto_range`, `range_rule` and the
legend labels, format and title.

`streamline-stills-velocity` does not look for a saved pressure scalar. A new
part displayer shows exactly the 13 car boundaries as a surface (no outline or
mesh) in one constant neutral light grey, RGB (0.78, 0.78, 0.78); the job fails
if the constant colour mode or colour does not read back. It has no pressure
legend, and `render-config.json` records `surface_colouring` `constant` with the
grey instead of the pressure fields.

Streamlines are coloured by velocity magnitude (the contract's
`streamline_colouring`). Every saved part must integrate the built-in
`Velocity` field. The new stream displayer then uses scalar colour mode with
`Velocity.getMagnitudeFunction()` in SI m/s. Its range is fixed, never auto,
and tightened around freestream because most of the air moves near it: lower =
0.35 x and upper = 1.45 x the magnitude of the sim's own `Air_Speed` global
(SI), each rounded to the nearest whole m/s (halves up). For UC27, Air_Speed is
(-50, 0, 0) km/h, so 13.89 m/s gives 4.86 and 20.14, a range of 5-20 m/s with
labels at 5, 8, 11, 14, 17 and 20. The #209 range (0-21 m/s) bunched the
near-freestream flow in the middle of one hue family. The job fails before any
scene is created if Air_Speed is missing, is not a velocity vector, is
non-finite, or is so small that the rounded range would be empty (0.5 m/s gives
0-1 m/s; 0.3 m/s fails). There is no upper speed limit. The range is not
clipped (`ClipMode.NONE`), so slower flow, including the slow wake, takes the
lowest colour and faster flow the top colour.

Each colour map is a new user lookup table that the macro builds in the private
copy (`LookupTableManager.createLookupTable`, then `setColorMap` with an RGB
`ColorMap`) with evenly spaced stops:

- `streamline-stills`, "Aero stills velocity blue-purple-orange": #0d0887,
  #5402a3, #8b0aa5, #b83289, #d94f5c, #e86a14. A plasma-like run from dark
  blue through purple, violet, pink and coral to orange, stopping before
  yellow, with lightness rising steadily from CIE L* 15 to 59. There is no
  near-white end; the lightest (orange) stop has 3.2:1 contrast against the
  white background. It shares some hues with the blue-yellow-red pressure map
  on the car; this variant accepts that.
- `streamline-stills-velocity`, "Aero stills velocity blue-cyan-green-yellow-red":
  #2140c8, #0aa0c8, #2ca02c, #d8b400, #d62020. The car is grey, so the lines use
  the full spectrum; the yellow is a darker gold (2.0:1 on white) so it still
  shows against the background.

The job fails if the table's name, colour space or stops do not read back, or
if the legend does not take the table.

STAR 20.04 saves user tables in the client settings, under
`Places.getUserDirectory()/config`. That is the NetBeans user directory, which
the `starccm+` launcher sets from `-nbuserdir` (default
`$HOME/.star-<release>`). `job.sh` already starts STAR with
`-nbuserdir "$SLURM_TMPDIR/result-sweep-client"`. So the table is saved inside
this job's temporary directory, which the scheduler removes even after a kill.
It never reaches the account's settings, and parallel jobs never share a
settings file. That flag changes only the client settings and log location. The
PoD licence still comes from `~/.config/starccm/pod-env.sh` and `-licpath`.
Before it creates the table, the macro checks that `netbeans.user` resolves to
exactly `$SLURM_TMPDIR/result-sweep-client`. Both paths are resolved through
symlinks first, so a symlinked `SLURM_TMPDIR` still passes. When the macro can see
`Places.getUserDirectory()`, it also checks that this matches; otherwise it
refuses. The table is deleted after the last image and before the manifest and
completion marker. A `finally` deletes it too if the job fails partway.

Each job starts with an empty settings directory, so earlier client settings
cannot supply a table with this name. One can exist at start-up only if the
source `.sim` already contains it. The macro checks for that case before it
creates its own table. A same-named table with
identical stops is treated as a leftover from this macro: it is removed and
recreated, and `replaced_stale_table` records this. A same-named table with any
other content is refused, because it may be someone else's colour map. With
current sources, `replaced_stale_table` is expected to be `false`. The stills manifest records the
settings directory and the deletion; `render-config.json` contains no
job-specific paths, so preview approval still matches the render. Lines are 4 px wide, which is still
2 px in the 1920 px web copies. `render-config.json` records the Air_Speed
vector, the freestream speed, the range rule and range, the colour map name and
stops (`velocity_colour_stops_hex` and the STAR read-back), the surface
colouring, the line width, the legend titles and the legend layout, so preview
approval covers them. Before the table is deleted, the velocity legend returns
to the new stream displayer's own default table.

In `streamline-stills`, two vertical legends share one column at x 0.87, with the same bar and text
sizes: pressure on top (from y 0.56) and velocity below (from y 0.12), each
0.30 high. `streamline-stills-velocity` has only the velocity legend, in the
same column and size, centred on the frame height (from y 0.35). STAR 20.04 ignores `Legend.setDataName`, so each title is the field
name with its units, for example "Velocity: Magnitude (m/s)", and that is the
title recorded in `render-config.json`. The title is
centred on the bar's right edge. The macro estimates each legend's box (bar,
labels and title) from the measured r3/r4 text sizes. It refuses the layout if
a box leaves the image or overlaps the other legend, the car frame
(x 0.04-0.82) or the lower-left axis triad. The long velocity title would reach
into the car frame at the old x 0.85, so the legend column moved to 0.87.
The automatic blank-render gate stops sampling 0.02 left of the leftmost
legend box of the variant being rendered (the velocity title, x 0.83, in both).

Units are checked by name, conversion, offset and the units' fundamental
exponents (`Units.getFundamental()`), and the field must carry the units'
dimensions. STAR stores Velocity and Pressure in derived dimension slots, so a
base-unit `Dimensions.Builder()` value never equals them; each failed condition
has its own message with the value found.

Preview produces four images for each of the first min(2, N) saved parts,
initializing the scene after every part switch so preview covers that path. A reviewed identical
configuration authorizes a separate full job with every saved part, four PNGs
each: cameras from +X, -Y, +Z and (+X,-Y,+Z), using parallel projection.
Streamlines may leave the frame. Each view is fitted separately (the contract's
`camera_framing`): the raw car bounds are projected onto that view's screen axes
(right = up x direction-to-camera) and the parallel scale (half the visible
height) makes the car fill 58% of the 16:9 width or 65% of the height,
whichever binds first. The stills pad the car with their own box, 0.15 m on both
ends in X, 0.15 m in Y and 0.10/0.20 m below/above in Z (the sweep crop keeps
its 0.50 m ahead of the nose). The padded box must still fit inside x 0.04-0.82
(clear of the legends from 0.87) and y 0.06-0.94; if it would not, the view zooms
out until it does.
The wake trails toward -X (UC27 nose at +X), so the padded box is pushed against
the upstream side of that frame and the free space falls where the streamlines
go: screen-left for -Y and +Z, up-left for the isometric view. The +X view looks
along the flow and stays centred. For UC27 the car fills 0.58 of the width in
-Y/+Z (car 0.21-0.79 of the width, nose next to the 0.82 limit) and 0.65 of the
height in +X and the isometric view, and the padded box fits in every view; the
old single diagonal fit gave the car 0.29 of the width in -Y. Every view's focal
point, eye, scale, binding constraint and car and box fill are in
`render-config.json` (`view_cameras`, with the padding), so
preview approval binds them, and cameras are repeated in the stills manifest. Filenames
are `stills/stream-NNNN-{plus-x,minus-y,plus-z,isometric}.png`; indices map to exact
saved names in `streamline-inventory.json` and `stills-manifest.json`. The latter
records image hashes and sizes. Stills have no encode stage. The runtime, local
operator and Fir helper each refuse stills encoding. Outputs must resolve to the
new `SLURM_SUBMIT_DIR/{preview,render}-SLURM_JOB_ID` directory. The existing source,
copy and frozen-package before/after guards remain mandatory for both modes.

## Stills from below (#216)

Two targets each render one 4K still of the car seen from directly below,
coloured by one saved surface quantity; the wall shear stress still also draws
the stress direction as Line Integral Convolution (LIC) streaks (#227). The stills show the simulated half-car
only: nothing is mirrored, so the car's other half is absent from the frame.

| Target | Saved scalar | Range | Legend labels |
| --- | --- | --- | --- |
| `bottom-stills-pressure` | built-in `Pressure` on exactly the 13 car boundaries, preferring `Streamline_and_Surface_Pressure`, as `streamline-stills` | fixed -300 to 300 Pa; with a preferred `Surface Pressure` displayer of the built-in Pressure Coefficient, fixed -2 to 2 (see Surface Pressure Coefficient above) | 7 (every 100 Pa), `%.0f`; Pressure Coefficient 5, `%.0f` |
| `bottom-stills-wall-shear-stress` | the solver's built-in Wall Shear Stress vector (internal function name `WallShearStress`, never a user field function, matched as that same STAR object and never by presentation name): a saved scalar displayer of its magnitude, or a saved vector displayer of it however coloured, showing every car boundary (others may be included), preferring the saved scene named `Wall Shear Stress`; it gives the colour map and LIC settings only | the built-in Skin Friction Coefficient, fixed 0 to 0.015 whatever the saved range or colouring (see Skin friction coefficient below) | 4 (0, 0.005, 0.01, 0.015), `%-6.3g` |

`bottom-stills-rear-wing-pressure` and `bottom-stills-rear-wing-wall-shear-stress`
(the team, 2026-11-26) are the same two stills with only the rear wing shown: the
car region's `Rear Wing` boundary, its elements and endplates (`REAR_WING_PARTS`
in `builder.py`); the wing mountings, swan necks and every other part are hidden.
The saved source, colour map, legend and LIC settings are chosen on the whole
car exactly as for the full-car still, with the same colouring and range, so the
two compare directly.
The rear wing bounds, mirrored across y=0 whenever the car is, fill frame x
0.10-0.90 or y 0.25-0.95, whichever binds first (`REAR_WING_FRAMING`). A sim
with no (or a renamed) `Rear Wing` boundary is found from the boundary names
before the strict car checks, which need the rear wing too; it, or bounds that
are not a plausible wing, ends the job successfully with no image and a
source-bound `no rear wing found` result (render-config.json `result` and
`rear_wing`, a stills manifest with no images and `skip`), which the operator
accepts only for a rear wing target and the collector reuses for all four. The
rear wing stills request 8 minutes (`wing-still` in `RENDER_ALLOCATIONS`, 5.47
core-h). On job 6430019 the wing's mirrored span binds and fills 70% of the
frame height.

`rear-stills-rear-wing-pressure` and `rear-stills-rear-wing-wall-shear-stress`
(the team, 2026-11-27) show the same rear wing from behind, so separation on the
upper flaps can be judged: camera on -X looking forward along +X, level (+Z up,
-Y right), the same frame, colours, legend and LIC (`REAR_WING_BEHIND_FRAMING`),
image `stills/rear-minus-x.png`, view `minus-x`. All four rear wing stills turn
specular lighting off on their new displayer (`REAR_WING_LIGHTING`: displayer
lighting is ambient, diffuse, specular, specular power; only specular is set to
0 and read back); the full-car stills keep STAR's default. All four use the
full-car stills' wall shear code path, so a change to it applies to them too.

They are separate targets so a sim without a Wall Shear Stress scene still gets
its pressure still. In one UC27 sim (job 1816638) the saved `Wall Shear
Stress` scene holds an outline and one vector displayer of the field (no scalar);
its saved magnitude range reads 0 to 2 Pa in the input file. The still takes that
displayer's colour map and LIC settings. It draws the built-in vector itself on a
new vector displayer as LIC streaks, coloured by the skin friction coefficient
(see "Skin friction coefficient" and "Wall shear LIC" below). The saved
displayer's vector display and colour modes are recorded in `render-config.json`. A
vector displayer of the built-in vector is a candidate however it is coloured (its
own magnitude, or a scalar such as the Skin Friction Coefficient), since the still
never uses its colouring or range. A user field function that
is only named `Wall Shear Stress` (for example one derived from pressure, also in
Pa) is never a candidate, and a sim without the built-in `WallShearStress` vector
fails after the inventory is written. The saved range is read with
`DisplayQuantity.getRange()` and recorded only. The vector
`getMinMagnitude/MaxMagnitude` getters are not used: in STAR 20.04.007
`getMaxMagnitude()` returns the minimum. Each has its own contract, package and preview approval.
The macro path is `exportBottom`. It writes `saved-scene-metadata.txt` (every
saved scene's displayers and every saved scalar and vector displayer's field,
root, units, range, automatic-range mode, vector display and colour modes and
whether it shows the car) before selecting anything. No candidate fails then, before any scene or image; so do two
candidates in the preferred scene, or several candidates that differ (field,
parts, units, range, colour map, fill; for wall shear vector displayers also
display mode and, for LIC, every stored LIC setting) with none in it; the error
lists each candidate with those values. Both require the saved representation to
resolve to Volume Mesh and SI pascals (checked as in `streamline-stills`).
Saved scenes, displayers, parts, regions, reports and physics stay read-only; a
new private scene shows exactly the 13 car boundaries. Pressure uses a new scalar
displayer with the saved field, units, colour map, reversal and fill. Wall shear
stress uses a new vector displayer of the built-in `WallShearStress` vector (the
same STAR object, checked after it is set) with the saved colour map and
reversal, coloured by the Skin Friction Coefficient. Both use the range above
(`ClipMode.NONE`, so values beyond it take the end colours) and a linear scale. The body is visible, and the data is the actual
half-domain, not mirrored.

### Skin friction coefficient (2026-11-27)

Every wall shear still (full car and the rear wing ones, one code path) is
coloured by the built-in Skin Friction Coefficient, Cf = |tau_w| / (0.5 rho U^2),
over a fixed 0 to 0.015, so stills at different speeds compare (the team chose the
range from test frames at 50 and 110 kph). The macro sets the function's
references on the private copy, never saved (`skinFrictionReferences`,
`WALL_SHEAR_SKIN_FRICTION` in `builder.py`):

- reference velocity: |Air_Speed| in SI from the sim's global vector parameter.
  A missing, non-velocity, non-finite or zero `Air_Speed` fails that target before
  any image; the run's other targets are separate jobs and unaffected.
- reference density: the density the solver used: the constant-density
  material's own value, which Density on all car surfaces (the rear wing stills
  too) must match; otherwise the area average of Density on the car surfaces.
  The Density reports are set to kg/m^3 and read in SI through their own units
  (a sim with imperial preferred units reports lb/ft^3). The saved Pressure
  Coefficient reference density is never used. If it differs from the fluid
  density by more than 0.5%, `render-config.json` records a warning (older
  sims, such as job 4302776, leave it at 1.0).

After the print the macro reads back what the displayer drew (colouring field,
colour mode, units, range, clip, legend labels, format and title, both
references), checks it against the contract and the references it set, and
writes it as the stills manifest image's `colour`, beside the PNG's SHA-256.
Stills bypass the encoder, so operator acceptance (`require_skin_friction_still`
in `operator/export_common.py`) and the publisher reject a missing record or
reference, or any disagreement with `render-config.json`; both also require the
hashed render-config and the drawn record (range, legend labels, format and
title, field and units) to equal the contract itself. The contract values have
one definition, `postprocess/shared/skin-friction-still.json`: the publisher reads it
and a field test asserts `builder.py` and the macro's `WSS_CF_*` equal it. Among several saved
candidates, the one the earlier rule selected (a scalar of the magnitude, or a
vector coloured by its own magnitude) wins; otherwise they must agree on the
colour map, reversal and LIC settings, the only things the still copies.
The team checked STAR's Cf at 25 real faces against |WSS| / (0.5 rho |Air_Speed|^2)
from the material density and the parameter; that data is not included.

`render-config.json` records `quantity`, `field`, `units` (dimensionless),
`range`, `range_rule` and `skin_friction`: the reference velocity and density
with their sources, the dynamic pressure, the saved references, the saved
Pressure Coefficient reference density and `warnings` (also at the top level).
The legend title is the field's name alone, "Skin Friction Coefficient"
(dimensionless units have a blank name), with four labels. The vector's own
range is not shown and is fixed at 0 to 2 Pa so it never depends on the saved
scene. Stills published before this change keep their Pa colours, and the
website names each still from its own colour metadata.

### Wall shear LIC (#227)

The wall shear displayer is coloured by the Skin Friction Coefficient
(`VectorColorMode.SCALAR`) and set to `VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC`.
If STAR batch does not accept LIC (the mode does not read back as LIC), or the
4K print fails, the job fails with a message naming LIC. In STAR 20.04.007,
`LICSettings` stores three visual settings (javap), each declared with
`[0, 1]` bounds: `Intensity` (UI "Color Transparency": 0 shows surface colour
only, colour starts to fade from 0.5, 1 is grey LIC only), `NoiseFrequency` (UI
"Line Thickness") and `LineLength` (UI "Line Length"). It also stores the
deprecated `AppendData` flag, which is recorded but never set. `Enhanced`,
`NumberOfSteps`, `StepSize` and `UseFloatTexture` are constant stubs, so they
are neither set nor recorded.

If the selected saved displayer is already a LIC vector displayer, its three
visual settings are copied (`wss_display_mode_source`: `saved`), except that a
saved intensity above 0.5 is capped at 0.5: above that the surface colour fades
and the legend would overstate what the image shows. Otherwise LIC is set
explicitly with intensity 0.5, full colour with the streaks over it, and STAR's
own noise frequency and line length (`explicit`). Saved and applied intensity
must lie strictly between 0 and 1, since 0 draws no streaks and 1 drops the
colour the legend describes; noise frequency and line length must lie in
STAR's `[0, 1]`. When no candidate is in the `Wall Shear Stress` scene, the
candidates must also agree on display mode and, for LIC, on all four stored
settings, so a 0.3 and a 0.7 intensity fail as ambiguous instead of one being
picked by order. `render-config.json` records `wss_display_mode`,
`wss_display_mode_source`, `wss_lic` (applied `intensity`, `saved_intensity`,
`intensity_capped`, `intensity_max`, noise frequency, line length,
`append_data`, `saved_append_data`, which were set, and the rule) and
`wss_projection`. The projection mode is the new displayer's default, read back
and recorded, never chosen or set (`wss_projection_rule`).

STAR titles the colour bar by the colouring field, "Skin Friction Coefficient"
(Fir preview, 2026-11-27); `legend.title` records it and the preview must
confirm it in the image.

STAR keeps no effective vector display mode: `VectorDisplayer` has only its
`DisplayMode` property, with no tag like the scalar `EffectiveFillMode`. After
the image's `printAndWait` the macro re-reads that property, which returns what
`setDisplayMode` wrote. This guards against the server reverting it while
drawing and fails unless it is still LIC, but it does not show that streaks were
drawn: only the preview image does. The read goes to
`display-mode-after-print.json` (`display_mode_after_print`, the pre-print
`display_mode_before_print`, the LIC settings after the print, and
`render_config_sha256`) and the log line `AERO_DISPLAY_MODE_AFTER_PRINT=`, not
to `render-config.json`, which must stay byte-identical to the approved preview.
The operator retrieves it as metadata. STAR's guide warns that LIC hardcopies
can fail when graphics memory runs out above 4096 pixels; the still is
3840 x 2160. Until a native Fir preview has been checked, treat the streaks'
legibility at 3840 x 2160 and in the 1920 px web copy as unverified.

The camera sits on -Z looking up +Z, with screen up -Y and parallel projection,
so +X (the nose) is on the right as in the streamline side and top views.

Both halves are shown. The UC27 sims are half-car models cut on the y=0
symmetry plane (raw car bounds y -0.8 to 0 m), so the earlier stills stopped at
the centreline. When the raw car bounds touch y=0 from one side (within 5 mm), the
one car displayer gets a mirror transform across y=0 and the camera fits the
mirrored extent, y from -max|y| to +max|y|. The mirror is the solver's own
`SymmetricRepeat` of the one car-region symmetry boundary lying on y=0 (bounds
within 5 mm of y=0); if the sim has none, a new private `GraphicsSymmetricRepeat`
on the plane y=0 (a,b,c,d = 0,1,0,0) in `REPEAT` mode, which keeps the simulated
half and adds its mirror image. Several y=0 symmetry repeats fail. A car that
already spans y=0 is whole and is not mirrored; a car clear of y=0 fails before
any image. Saved transforms are only read, and the private copy is never saved.
`render-config.json` records `shown_car` (whether mirrored, the simulated y range,
the shown bounds, every symmetric repeat seen and the mirror chosen) and
`data_domain`. The scalar range, colour map, legend and image size are unchanged.

The shown car bounds, without padding, fill x 0.02-0.98 or y 0.25-0.98 of the
frame, whichever binds first, centred there: as close as the frame allows with the
whole car in view. For mirrored UC27 the car's full width binds: it fills
the y band, with the centreline in the middle of the
band. The STAR 20.04 API compile check covers the transform calls; that the
mirror draws on the pressure scalar and on the wall shear LIC vector displayer is
unverified until a native Fir preview.
One horizontal legend (bar from x 0.30, y 0.05, 0.40 long, 0.025 thick) sits
centred under the car with dark text (RGB 0.12, 0.15, 0.18). The macro estimates
its box (labels below, title above) and refuses it if the box leaves the image,
overlaps the car frame or the axis triad, or reaches above y 0.14. That last
check keeps the legend inside the bottom band the automatic blank-render gate
never samples, so the gate excludes no legend column and a legend alone cannot
pass it. STAR 20.04 ignores `Legend.setDataName`; the title is the shown field's
name with its units, for example "Pressure (Pa)" (wall shear: see above).

`render-config.json` records the saved scene and displayer, the candidate list,
field and vector root, units, saved and used range, automatic-range mode, colour
map, fill, representation proof, legend layout and box, camera (focal point,
eye, up, parallel scale, binding fit, car fill and frame) and image name, so
preview approval binds them. The only image is `stills/bottom-minus-z.png`;
`stills-manifest.json` records its hash and size. Preview and full render make
the same one image. There is no streamline inventory and no encode stage; the
runtime, local operator and Fir helper refuse to encode either target. Resources
are those of the other stills (below). The legend
geometry and the horizontal title and label placement are estimates until a native
preview confirms them.

## Cp vs x at every y station (`cp-sweep`)

the team's sims save an XY plot of Pressure Coefficient against x on plane sections at one
y: one section each for the front wing, rear wing and undertray, and an outline
section plotted with the `Scaled Position for Cp Plot` user function. The
`cp-sweep` target exports that plot at every y station so the run page can redraw
it at any y. It writes data, not images, and has no encoder.

`exportCpSweep` runs before any car, scene or region contract is read. It looks
for the one saved plot whose data sets are each one plane section in Laboratory
coordinates with a y normal, all saved at one y, with a Pressure Coefficient
series. When several qualify, it takes the only one titled Cp. Series names,
sections, input parts, y-axis functions and saved symbol colours all come from that
plot; nothing is hardcoded. A sim without such a plot completes with
`status: skipped` and the reason in `render-config.json` and
`cp-sweep-manifest.json`. The collector shows that target as
`not applicable: no saved Cp vs x plot` and never retries it.

Stations are every multiple of 10 mm strictly inside the y extent of the sections'
input parts (temporary Min/Max reports of Laboratory Position[1], removed
afterwards), 0.5 mm in from each edge, plus the saved plane y and the scalar
parameter `Cp_Plot_Y` when the sim has one. A half car's symmetry plane is
therefore left out (a plane exactly on it gives a degenerate section). A full
domain is swept on both sides through y = 0. All the plot's plane sections move
to each station together. The plot is exported as CSV and parsed: STAR 20.04 pads
a shorter data set by repeating its last point and writes `null` for an empty
one, and both are removed. The points are packed as little-endian int16 at
0.1 mm in x and 0.001 in Cp; an x that does not fit fails the job. A Cp
beyond ±32.767 is clipped, and `clipped_values` records how many were. `cp-sweep-reference.csv` is STAR's own export of the plot as saved.
A preview exports only the first, saved-plane and last stations.

The packing and CSV rules mirror `postprocess/shared/cp-sweep-model.mjs`, and
`test_cp_sweep.py` checks the Java and JavaScript packers byte for byte. Before using
a sweep, compare its saved-plane station point by point with the reference; the
team's website refused any point-count difference or |dCp| above 0.02.

Allocation: 64 CPUs, 240 GiB (216 GiB guard). The time limit depends on the
source size. Up to 120 M cells it is 15 minutes, at most 16 billed core-hours.
The pipeline job on run 6430019 (94 M cells, half car, Fir
6619047) took 7.2 min, 7.64 core-hours. Above 120 M cells it is 30 minutes, at
most 32 core-hours. That covers a 200 M cell full domain: about twice the
stations (both sides), each slower on the larger mesh. A timed-out sweep costs
only itself.

The sweep only reads a plot whose x axis is the streamwise position (STAR's
DIRECTION mode along +x). A saved Cp vs z plot does not qualify, and the
website build checks the axis again before publishing. `Cp_Plot_Y` counts only
inside the usable station interval, so a stale 0 on a half car (the symmetry
plane) falls back to the saved plane, and `render-config.json` records why.
y = 0 stays valid for a full domain.

To export one, take the manual path: `prepare_export.py field SOURCE.json cp-sweep
PACKAGE`, then the operator's `prepare`, `stage`, preview, reviewed render and `fetch`
of the three files.

## Radiator face still (`radiator-stills-upstream-pressure`)

the team, 2026-12-02: one still per run of the radiator's upstream face, seen
square-on from upstream, coloured by the built-in Pressure Coefficient over a
fixed -1 to 1 on every run (`RADIATOR_SURFACE`), so runs compare directly. The
colour map, its reversal and the fill are the saved `Surface Pressure`
displayer's, as on the full-car pressure stills; the legend is vertical on the
right with 11 labels (`%.1f`, `RADIATOR_LEGEND`); the face displayer turns
specular lighting off (`RADIATOR_LIGHTING`). The rest of the car is drawn in
plain grey: every wall boundary of every region except region interfaces,
ground/symmetry/tunnel and the face itself, cut by a private threshold on the
signed distance from the face plane to the slab from 0.5 m to 2 mm behind it
(`RADIATOR_CONTEXT`), so nothing in or in front of the face plane covers it.
Image `stills/radiator-upstream.png`, view `upstream`, no caption.

The candidates are the parts of the saved report `Radiator Upstream Mass Flow`
(read first) that have faces. Only when none of their faces passes, every
boundary named like `upstream` of every region named like `radiator`
(case-insensitive; a full-domain car has a left and a right one) is tried
instead. Each rule, exactly (`RADIATOR_FACE` states the same):

- **Report part with zero faces.** A part the report selects for which STAR has
  no bounds on the volume mesh has zero faces. It is no face from the report
  (recorded in `radiator.report_parts_without_faces`), not a failed read. A part
  that exists but cannot be read fails the job.
- **Candidate part.** A part needs plausible bounds (largest extent 0.03-1.5 m,
  second at least 0.02 m) and a Pressure Coefficient that varies over it (a
  region interface reads as one constant).
- **Core region.** The core is the radiator region the face belongs to. The
  boundary is the candidate itself when it is a region boundary, or the
  boundary STAR assigns it to when it is a part surface (the saved report on
  the UC27 runs selects the part surface `Cooling System.Rad.Radiator
  Upstream`). The region is that boundary's own region when that is a radiator
  region, else the one radiator region the boundary's interfaces reach. Any
  other part, a part surface assigned to no boundary, or interfaces reaching no
  radiator region or more than one, fails the job. The core is never chosen by
  distance. `radiator_region_rule` records the boundary and which case applied.
- **Face table.** A private XYZ table of the part gives X, Y, Z, the field, the
  three `Area` components and the three `Velocity` components, found by name,
  all required. Every row must have every column, and every one of those values
  must be finite, or the job fails. Only blank lines are ignored. A face weighs
  its area |Area|. Without the `Area` field function the job fails: statistics,
  the plane and the flow check are all weighted by face area.
- **Left/right split.** A part's faces are one face, or a left (centroid
  y < 0) and a right (centroid y > 0) face. They split only when both of these
  hold:
  - the part has face centroids on both sides of y = 0;
  - b - a is more than `split_band` = 0.1 times the part's y extent (its
    bounds). Here a is the largest y the left faces reach and b the smallest y
    the right faces reach.

  a and b are STAR's bounds of each side: a private threshold of the part on
  Position[1] at 0, so each face's real extent counts, not an estimate from
  its centroid or area. Nothing else ever splits a part, so the answer is the
  same at 60 mm, 10 mm and 4:1 cells. Only a part with centroids on both sides
  gets the two thresholds; a half-car radiator face never does. Each face, or
  each side of a split part, needs at least 20 faces of a plausible size.
- **Plane.** The normal is the smallest principal axis of the area-weighted face
  centres, in closed form, whenever the centres span a plane: the middle
  eigenvalue of their covariance is above the smallest by more than 1e-6 of the
  largest. That eigenvector is normalised directly, and degeneracy is judged
  only from the eigenvalues relative to the largest, never from a length, so
  the face size does not matter (tested from 1 mm to 2 m). Only when they do
  not (on a line or at one point) is it the
  area-weighted mean of the face normals (the sum of the face area vectors).
  When that is zero too, the job fails. The upstream check orients either.
- **Upstream.** A face counts as upstream from the solution, not from its name.
  The normal is pointed into the core region's bounds centre, which must lie
  more than 1 mm off the face plane. Then at least 10% of the area-weighted
  speed must cross the face into the core. A downstream face that a stale
  report selects (the flow leaves the core through it) fails, and so does a
  face the flow runs along.
- **Choice.** Of the faces that pass, the one whose centroid has the most
  negative y is shown (the side a half-car run has).
- **Drawn face.** Only the chosen face is drawn: the whole part when it was not
  split, else its faces on the chosen side of y = 0 (the side threshold the split
  was decided with). The area of STAR's face table of exactly what is drawn
  must equal the chosen face's area within 1% (`drawn_area_tolerance`), or the
  job fails. `radiator.drawn` records both areas.

render-config.json `radiator` records every candidate and why, the chosen face
and whether another exists.

The camera looks along the normal from the side the flow comes from. Up is +Z
projected onto the plane, and the face fills frame x 0.06-0.80 or y 0.08-0.90,
whichever binds first (`RADIATOR_FACE`, `RADIATOR_FRAMING`). No coordinate is
hard-coded.

Only an affirmative absence ends the job successfully with no image and a
source-bound `no radiator face found` result (render-config.json `result` and
`radiator` with the reason, a stills manifest with no images and `skip`). That
means one of two things:
- no region is named like `radiator` and no saved report part has faces
  (decided before the strict car checks);
- there is no candidate at all: no report part with faces, and no boundary
  named like `upstream` in any radiator region.

Any other outcome fails the job, so it can be retried and is never a skip:
- a failed read;
- report parts with faces but no radiator region to check them against;
- a candidate whose radiator region cannot be told;
- candidates of which none passes.

The operator accepts the skip only for this target and
returns the reason; the collector shows `no radiator face found` and keeps it
final for that source. The still requests 32 CPUs / 160 GiB for 10 minutes
(`radiator-still` in `RENDER_ALLOCATIONS`, 6.84 core-h). It is the collector's
third optional tier, after the rear wing stills and the Cp sweep; the website
keeps it off public copies and public pages, like the rear wing stills.

## Bounded cost and submission

Allocations are right-sized from Fir job 2779216, which ran every media target on
128 CPUs / 480 GiB: videos used 38-48% of the CPUs for 7.8-18.8 minutes,
streamline stills 12% for 4.5-5.4 minutes, bottom stills ran 1.9-2.3 minutes, and
all peaked near 100-110 GB. Each render now requests one node with 16 render
threads and 8 helper CPUs, and MPI ranks are the rest of the CPUs
(`builder.render_allocation`):

| Render | CPUs | MPI ranks | Memory / guard | Wall time | Billed cap, core-eq-h |
| --- | --- | --- | --- | --- | --- |
| Videos (every sweep in automatic media, and velocity-x/y/z) | 64 | 40 | 240 / 216 GiB | 90 min | `64 * 90/60 = 96` |
| Streamline stills | 32 | 8 | 160 / 144 GiB | 60 min | `160/3.9 * 60/60 = 41.03` |
| Bottom stills | 32 | 8 | 160 / 144 GiB | 20 min | `160/3.9 * 20/60 = 13.68` |
| Historical manual pressure/vorticity | 192 | 168 | 725 / 650 GiB | 2 h | 384 |

Alliance billing is estimated as `max(CPUs, memory / ~3.9 GiB) * elapsed hours`;
the stills' memory request dominates. The stills' time limits allow about twice
the 128-CPU wall time (streamline stills up to the 100-part maximum, planned
below at about 20 minutes -> 40; bottom stills 2.3 minutes, with room for a
slower load on 8 ranks). Videos get 90 minutes because LIC pressure sweeps need
about 47 minutes on 64 CPUs (above). Billing is on elapsed time, so the higher
limit costs nothing when a job finishes early. Every automatic job stays at or
below the 96 per-job cap that the Fir helper enforces.
The script requires exactly the requested memory and CPUs and checks the
Slurm start/end interval to refuse resource overrides that would exceed this cap.

The sampled guard reads the job cgroup's non-file memory: `memory.current` (v1
`memory.usage_in_bytes`) minus the active and inactive file pages in
`memory.stat`. The cgroup total also counts the cached copy of the staged `.sim`:
the retained Y preview peaked at about 219 GiB including the cached 72 GB copy
(`uc27-exports/pressure-y/monitoring/resources.json`). Under a 160 GiB limit that
total settles near the limit while the kernel reclaims cache, so a guard on it
would stop a healthy still. Missing or invalid `memory.stat` fields make the
sample unavailable, which fails closed as before; the total and the kernel peak
are still recorded. The automatic first-frame watchdog is 720 seconds, the same
billed time as the earlier 360 seconds at 128 CPUs.

The runner deadline uses `SLURM_JOB_END_TIME - 150 seconds`, including time spent
before runner startup. The margin covers 15-second termination escalation and
about 71 seconds of observed post-STAR verification, with spare time. Without
that environment variable, it falls back to the time limit less 60 seconds from
runner startup (2640 for videos, 3540 for streamline stills, 1140 for bottom
stills, 6900 for historical targets). The script still requires Slurm start/end times.

No October 23 `sacct` elapsed/allocation rows were recorded in the supplied
`uc27-exports` folder or plan log. The retained `*.fetch-complete.json` tokens
preserve approximate preview write times: X allocation 1792780142, first/last
frames 1792780300/1792780304, final sample 1792780306; Y 1792780516,
1792780669/1792780678, 1792780685; Z 1792780607, 1792780731/1792780738,
1792780740. All used 192 CPUs/168 MPI ranks. These exclude scheduler startup and
some final checks; they are planning evidence rather than measured billing.

**Historical, do not use for cost:** the original 128-CPU planning model (its caps and frame counts are out of date; the estimates below are
for 128 CPUs, the caps for the current allocations) scales load-to-first-frame time by `168/104`, retains the
observed X/Y/Z cadence of 1/2.25/1.75 seconds per frame, and adds **71 seconds**
for final checks. Preview has four frame intervals; full has N-1 intervals.
Streamline costs use the conservative Y cadence and four images per saved part.
The billed cap uses requested resources and the full time limit, independently
of these provisional duration estimates:

| Job | Full frames/images | Preview estimate, billed core-eq-h | Full estimate, billed core-eq-h | Per-job billed cap, core-eq-h |
| --- | --- | --- | --- | --- |
| velocity-x | 450 | 11.74 | 27.56 | 48 |
| velocity-y | 300 | 11.63 | 35.23 | 48 |
| velocity-z | 450 | 9.90 | 37.58 | 48 |
| streamline-stills | 4*N, N <= 100 | 11.95 for 2 parts | 11.31 + 0.32*N, up to 43.31 | 41.03 |
| streamline-stills-velocity | 4*N, N <= 100 | 11.95 for 2 parts | 11.31 + 0.32*N, up to 43.31 | 41.03 |
| bottom-stills-pressure, bottom-stills-wall-shear-stress, each | 1 | unmeasured, below the stills' 11.95 | same as preview | 13.68 |
| Separate velocity encode, each axis | 2 videos | no baseline | no baseline | ~3.077 |

The velocity encoder requests 2 CPUs, 8 GiB and 90 minutes; its memory-based billed
cap is `max(2, 8/3.9) * 1.5`, about 3.077 core-equivalent-hours, and one retry after
a failed encode can add the same again. Other targets request 30 minutes, about
1.026 core-equivalent-hours. Reduced MPI ranks,
streamline integration and view costs remain unmeasured. Measure the native
preview before full submission; a timeout preserves partial output without a
completion marker. No job has been submitted by this offline preparation.

Prepare all five bundles locally, with actual source metadata and a fresh BASE:

```powershell
$targets = 'velocity-x', 'velocity-y', 'velocity-z', 'streamline-stills', 'streamline-stills-velocity'
foreach ($target in $targets) {
  py -3 postprocess/completed-exports/prepare_export.py field SOURCE.json $target "BASE/package-$target"
  py -3 postprocess/completed-exports/operator/export_operator.py prepare "BASE/package-$target" "BASE/state-$target" --fir-user cfdops
}
```

After review and native SDK compilation, on the existing authorized workhorse
route use the updated operator from this revision. `ROUTE.json` must refer to the
existing authenticated SSH route; do not reuse the historical driver or its
pressure/vorticity preview approvals. Repeat for each target's own STATE:

```text
python3 OPERATOR --ssh-argv-json ROUTE.json stage STATE
python3 OPERATOR --ssh-argv-json ROUTE.json submit STATE preview
python3 OPERATOR --ssh-argv-json ROUTE.json status STATE preview
python3 OPERATOR --ssh-argv-json ROUTE.json inventory STATE preview PREVIEW_JOB
python3 OPERATOR --ssh-argv-json ROUTE.json fetch STATE preview PREVIEW_JOB render-config.json NEW_CONFIG_FILE
python3 OPERATOR --ssh-argv-json ROUTE.json fetch STATE preview PREVIEW_JOB render-config.sha256 NEW_SHA_FILE
```

Fetch representative images and source/inventory/resource evidence using the
allowlisted artifact names, inspect them, and retain the exact reviewed config
SHA. The stage result supplies the new remote RUN directory. Then:

```text
python3 OPERATOR --ssh-argv-json ROUTE.json submit STATE render --config-sha256 SHA --preview-job PREVIEW_JOB --approved-config RUN/preview-PREVIEW_JOB/render-config.json
python3 OPERATOR --ssh-argv-json ROUTE.json status STATE render --config-sha256 SHA
python3 OPERATOR --ssh-argv-json ROUTE.json inventory STATE render RENDER_JOB --config-sha256 SHA
```

For velocity targets only, after guarded full completion:

```text
python3 OPERATOR --ssh-argv-json ROUTE.json submit STATE encode --config-sha256 SHA --render-job RENDER_JOB --render-dir RUN/render-RENDER_JOB
python3 OPERATOR --ssh-argv-json ROUTE.json inventory STATE render RENDER_JOB --config-sha256 SHA
python3 OPERATOR --ssh-argv-json ROUTE.json fetch STATE render RENDER_JOB encoded-TIMESTAMP-UNIQUE/velocity-x-4k.mp4 NEW_VIDEO_FILE --config-sha256 SHA
```

Use the actual target in the video filename. Stills finish with inventory and
explicit PNG/manifest retrieval. Recover uncertain submission acknowledgements
with the operator recovery command; never resubmit them. This workflow does not
publish, alter old packages, save a SIM or submit jobs during offline preparation.
