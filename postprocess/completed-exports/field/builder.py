"""Create one immutable, source-bound field export package without remote access.

Only audited @@TOKEN@@ occurrences are substituted. Fir source bytes are checked
by generated runtime guards; this offline builder does not open the Fir source.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"
SWEEPS = ("pressure-x", "pressure-y", "pressure-z", "vorticity-x", "velocity-x", "velocity-y", "velocity-z")
# Two stills variants share one macro path: pressure-coloured car (A) or a grey car (B).
STILLS = ("streamline-stills", "streamline-stills-velocity")
# #216: one parallel still from directly below the car per saved surface scalar (pressure, wall shear stress).
BOTTOM_STILLS = ("bottom-stills-pressure", "bottom-stills-wall-shear-stress")
# the team, 2026-11-26/27: the same two stills with only the rear wing shown, from below and from behind (to judge separation on
# the upper flaps). Each shares its full-car counterpart's saved source, colours, legend and LIC (one wall shear code path, so a
# later change to it applies to all of them); only the shown parts, view, framing and lighting differ (REAR_WING_FRAMINGS,
# REAR_WING_PARTS, REAR_WING_LIGHTING).
REAR_WING_BOTTOM_STILLS = ("bottom-stills-rear-wing-pressure", "bottom-stills-rear-wing-wall-shear-stress")
REAR_WING_REAR_STILLS = ("rear-stills-rear-wing-pressure", "rear-stills-rear-wing-wall-shear-stress")
REAR_WING_STILLS = REAR_WING_BOTTOM_STILLS + REAR_WING_REAR_STILLS
REAR_WING_COUNTERPART = dict(zip(REAR_WING_STILLS, BOTTOM_STILLS * 2))
# Cp vs x at every y station of the saved Cp plot (the team, 2026-11-26): a data file, no image and no encoder.
CP_SWEEP = ("cp-sweep",)
# the team, 2026-12-02: the radiator's upstream face square-on from upstream, coloured by Pressure Coefficient over a fixed -1 to 1,
# the rest of the car grey and cut just behind the face plane (RADIATOR_*). One image, no encoder; a sim without a radiator skips.
RADIATOR_STILLS = ("radiator-stills-upstream-pressure",)
TARGETS = SWEEPS + STILLS + BOTTOM_STILLS + REAR_WING_STILLS + CP_SWEEP + RADIATOR_STILLS
# Highest automatic attempt (0 first, then one per operator retry); export_common.py checks the same bound.
MAX_AUTO_ATTEMPT = 9
BOUNDED_TARGETS = {"velocity-x", "velocity-y", "velocity-z", *STILLS, *BOTTOM_STILLS, *REAR_WING_STILLS, *CP_SWEEP, *RADIATOR_STILLS}
# Render allocations. Fir job 2779216 ran every media target on 128 CPUs / 480 GiB: videos used 38-48% of the CPUs
# for 7.8-18.8 min, streamline stills 12% for 4.5-5.4 min, bottom stills 1.9-2.3 min, all peaking near 100-110 GB.
# Videos (every sweep) now get 64 CPUs / 240 GiB and stills 32 CPUs / 160 GiB. Stills' time limits leave room for about
# twice the 128-CPU wall time (streamline stills up to the 100-part maximum, planned at about 20 min on 128 CPUs -> 40 min;
# bottom stills 2.3 min). Videos get 90 min: on run 5339916 (94 M cells, 64 CPUs) the LIC pressure sweeps took about
# 5.4 s a frame, so 450 frames need about 47 min with loading, and pressure-y/z hit the old 45 min limit (Fir jobs
# 5362568, 5362580); velocity-y/z took 34 min. Fir bills elapsed time, so the longer limit costs nothing on a job that
# finishes early. The billed cap, max(CPUs, GiB / 3.9) * hours, stays at or under MEDIA_JOB_CAP_CORE_HOURS
# (export_remote.py enforces it).
# The memory guard is on non-file memory (resource_usage.py), about 90% of the allocation. Manual non-bounded
# pressure/vorticity packages keep their historical whole-node allocation.
RENDER_THREADS, HELPER_RESERVE = 16, 8
MEDIA_JOB_CAP_CORE_HOURS = 96
# Encoder wall time on 2 CPUs / 8 GiB. Noise-like LIC frames took about 30 min in all on a desktop (synthetic), so a
# velocity encode gets three times the others' limit: max(2, 8 / 3.9) * 1.5 = about 3.077 core-h, unmeasured on Fir.
ENCODE_MINUTES = {"velocity": 90, "other": 30}
RENDER_ALLOCATIONS = {
    "video": {"cpus": 64, "memory_gib": 240, "minutes": 90, "runner_deadline": 90 * 60 - 60, "guard_gib": 216},
    "streamline-still": {"cpus": 32, "memory_gib": 160, "minutes": 60, "runner_deadline": 60 * 60 - 60, "guard_gib": 144},
    "bottom-still": {"cpus": 32, "memory_gib": 160, "minutes": 20, "runner_deadline": 20 * 60 - 60, "guard_gib": 144},
    # Rear wing stills are optional extras and request only what they need. On run 6430019 (94 M cells, 27.8 GB source)
    # the eight rear wing jobs (Fir 6534781-4, 6608271-8) took 2.2-2.9 min each from start to finish, copy of the source
    # included, and the full-car bottom stills 3.2-3.5 min on the same allocation. 8 min is 2.7 times the slowest rear wing
    # job and 2.3 times the full-car still, room for a sim about twice the size; a timed-out rear wing still costs only itself.
    # Billed cap: max(32, 160 / 3.9) * 8 / 60 = 5.47 core-h, against 13.68 for 20 min.
    "wing-still": {"cpus": 32, "memory_gib": 160, "minutes": 8, "runner_deadline": 8 * 60 - 60, "guard_gib": 144},
    # Cp sweep (an optional extra, after the rear wing stills). Pipeline job 6619047 on run 6430019 (94 M cells, half car,
    # 70 stations, 28 GB source): 7.2 min from start to finish on 64 CPUs, 7.64 billed core-h; peak 76 GB with file cache.
    # 15 min is about twice that. A larger source (above CP_SWEEP_LARGE_CELLS, as a 200 M cell full domain, which also
    # sweeps both sides: about twice the stations, each slower) gets 30 min, cp_sweep_allocation. Billed caps: 16 and 32.
    "cp-sweep": {"cpus": 64, "memory_gib": 240, "minutes": 15, "runner_deadline": 15 * 60 - 60, "guard_gib": 216},
    # Radiator face still (an optional extra, after the Cp sweep). The prototype opened 8063280/8067181 (94 M cells, 27.5 GB)
    # and drew five images in 35-50 s on 64 CPUs; the package also copies the source first, as the rear wing stills do (2.2-2.9
    # min on this allocation). 10 min leaves room for a sim about twice the size. Billed cap: max(32, 160 / 3.9) * 10 / 60 = 6.84.
    "radiator-still": {"cpus": 32, "memory_gib": 160, "minutes": 10, "runner_deadline": 10 * 60 - 60, "guard_gib": 144},
    "historical": {"cpus": 192, "memory_gib": 725, "minutes": 120, "runner_deadline": 6900, "guard_gib": 650}}
# Mirrors the STILLS_* constants in ExportResultSweep4K.java; tests bind the two.
STILLS_FRAMING = {
    "fit": ("raw car bounds projected on each view's screen axes fill car_width_fill of the width or car_height_fill "
            "of the height, whichever binds first; zoom out further only if the padded car box would leave frame_x/frame_y; "
            "parallel scale is half the visible height"),
    "car_width_fill": 0.58, "car_height_fill": 0.65,
    "pad_lower_m": [0.15, 0.15, 0.10], "pad_upper_m": [0.15, 0.15, 0.20],
    "padding": "stills-only padded car box, symmetric in X; the sweep crop keeps its own padding",
    "frame_x": [0.04, 0.82], "frame_y": [0.06, 0.94],
    "legend_x": 0.87, "downstream_xyz": [-1, 0, 0],
    "placement": "padded box against the upstream side of the frame so free space is downstream; centred along the flow axis"}
# Mirror the STILLS_VELOCITY_*/STILLS_*_COLOURS/STILLS_LINE_WIDTH and STILLS_LEGEND_* constants; tests bind them too.
_STILLS_COLOURING_COMMON = {
    "mode": "SCALAR",
    "field": "magnitude of each saved StreamPart's own Velocity field (must be the built-in Velocity); SI m/s",
    "range": ("fixed range_lower_factor x |Air_Speed| to range_upper_factor x |Air_Speed| (the sim's Air_Speed global, "
              "SI), each bound rounded to the nearest whole m/s (UC27 13.9 m/s: 5-20 m/s); missing, non-vector, "
              "non-velocity or non-finite Air_Speed, or an empty range, fails"),
    "range_lower_factor": 0.35, "range_upper_factor": 1.45,
    "outside_range": "not clipped; slower flow keeps the lowest colour and faster flow the top colour",
    "colourmap_kind": ("user lookup table created in the private copy (LookupTableManager.createLookupTable, "
                       "setColorMap); name, colour space and stops must read back before use"),
    "colourmap_lifetime": ("STAR saves user tables in its client settings (Places.getUserDirectory()/config); job.sh "
                           "sets that with -nbuserdir $SLURM_TMPDIR/result-sweep-client and the macro refuses to create "
                           "the table unless netbeans.user is that directory. An existing same-named table identical to "
                           "ours is replaced (replaced_stale_table), any other refuses. The table is deleted after the "
                           "last image, and in a finally on failure"),
    "colour_space": "RGB",
    "line_width_px": 4}
STILLS_COLOURING = {
    **_STILLS_COLOURING_COMMON,
    "colourmap": "Aero stills velocity blue-purple-orange",
    "colour_stops_hex": ["#0d0887", "#5402a3", "#8b0aa5", "#b83289", "#d94f5c", "#e86a14"],
    "colourmap_reason": ("plasma-like sequential map, evenly spaced stops dark blue, purple, violet, pink, coral, "
                         "orange with monotonic lightness (CIE L* 15 to 59), stopping before yellow; no near-white end, "
                         "the lightest stop keeps 3.2:1 contrast against the white background. It may share hues with "
                         "the blue-yellow-red surface pressure map; this variant accepts that")}
STILLS_VELOCITY_COLOURING = {
    **_STILLS_COLOURING_COMMON,
    "colourmap": "Aero stills velocity blue-cyan-green-yellow-red",
    "colour_stops_hex": ["#2140c8", "#0aa0c8", "#2ca02c", "#d8b400", "#d62020"],
    "colourmap_reason": ("full-spectrum map, evenly spaced stops blue, cyan, green, gold yellow, red; the car is grey "
                         "and has no legend, so the lines own every hue. Yellow is a darker gold so it still reads on "
                         "white")}
STILLS_LEGENDS = {
    "layout": ("pressure above velocity, both vertical at x = legend_x with equal bar and text sizes; each box (bar, "
               "labels right, title above) must stay inside the image and clear of the car frame, the axis triad and "
               "the other legend"),
    "x": 0.87, "pressure_y": 0.56, "velocity_y": 0.12, "height": 0.3, "bar_width": 0.025,
    "label_height": 0.018, "title_height": 0.019, "triad_box_x0_x1_y0_y1": [0, 0.13, 0, 0.24]}
STILLS_VELOCITY_LEGENDS = {
    "layout": ("one vertical velocity legend at x = legend_x, no pressure legend; its box (bar, labels right, title "
               "above) must stay inside the image and clear of the car frame and the axis triad"),
    "x": 0.87, "velocity_y": 0.35, "height": 0.3, "bar_width": 0.025,
    "label_height": 0.018, "title_height": 0.019, "triad_box_x0_x1_y0_y1": [0, 0.13, 0, 0.24]}
# Mirrors STILLS_SURFACE_GREY; streamline-stills keeps the saved pressure scalar on the car.
STILLS_SURFACE = {
    "streamline-stills": {"mode": "saved pressure scalar", "legend": True},
    "streamline-stills-velocity": {"mode": "CONSTANT", "colour_rgb": [0.78, 0.78, 0.78], "legend": False,
                                   "displayer": "new PartDisplayer, surface only, no outline or mesh, exactly the 13 car boundaries"}}
# Mirrors the SURFACE_CP_* constants, SURFACE_PRESSURE_DISPLAYER and preferredSurface in ExportResultSweep4K.java; tests bind
# the two. Shared by streamline-stills and bottom-stills-pressure (the team's post-processing setup, 2026-11-22).
SURFACE_COEFFICIENT = {
    "preferred_scene": "Streamline_and_Surface_Pressure", "preferred_displayer": "Surface Pressure",
    "field": "built-in Pressure Coefficient: function PressureCoefficient, class PressureCoefficientFunction (never Total Pressure Coefficient or a user function)",
    "rule": ("the displayer named preferred_displayer in preferred_scene picks the car surface field: built-in Pressure keeps the Pa "
             "rules unchanged; built-in Pressure Coefficient on exactly the car surfaces makes it the only candidate and colours the "
             "car by it over range, whatever range or automatic range it was saved with; any other field or displayer type, several "
             "displayers of that name, or a coefficient displayer not on exactly the car surfaces fails; another scene's displayer "
             "is never used in its place"),
    "range": [-2, 2], "units": "dimensionless", "legend_labels": 5, "legend_label_format": "%.0f",
    "legend_title": "the field's presentation name alone: STAR titles <field> (<units>) and dimensionless units have a blank name",
    "outside_range": "clip NONE: values beyond the range take the end colours, the end labels marked as for the Pa legends",
    "record": "render-config.json keeps the field, units dimensionless, range, saved_range, saved_auto_range, range_rule and the legend labels, format and title"}
STILLS_POLICY = {
    "streamline-stills": {"streamline_colouring": STILLS_COLOURING, "legends": STILLS_LEGENDS,
                          "car_surface": STILLS_SURFACE["streamline-stills"],
                          "pressure_preferred_scene": "Streamline_and_Surface_Pressure",
                          "surface_coefficient": SURFACE_COEFFICIENT},
    "streamline-stills-velocity": {"streamline_colouring": STILLS_VELOCITY_COLOURING, "legends": STILLS_VELOCITY_LEGENDS,
                                   "car_surface": STILLS_SURFACE["streamline-stills-velocity"]}}
# Mirrors the BOTTOM_* constants in ExportResultSweep4K.java; tests bind the two.
BOTTOM_FRAMING = {
    "view": "minus-z", "direction_to_camera_xyz": [0, 0, -1], "up_xyz": [0, -1, 0], "projection": "parallel",
    "screen": "+X right (nose right, as the side and top streamline views), -Y up",
    "fit": ("shown car bounds (the raw car bounds, mirrored across y=0 for a half-car model; no padding) projected on "
            "the view's screen axes fill frame_x or frame_y, whichever binds first, centred in that frame; parallel "
            "scale is half the visible height"),
    "frame_x": [0.02, 0.98], "frame_y": [0.25, 0.98]}
# Mirrors BOTTOM_MIRROR_TOLERANCE_M, BOTTOM_MIRROR_PLANE and BOTTOM_DATA_DOMAIN; tests bind them.
BOTTOM_MIRROR = {
    "rule": ("raw car bounds touching y=0 from one side (within tolerance_m) are a half-car model: the car displayer shows "
             "the simulated half and its mirror image across y=0 and the camera fits y from -max|y| to +max|y|; a car "
             "spanning y=0 is whole and is not mirrored; a car clear of y=0 fails before any image"),
    "tolerance_m": 0.005,
    "transform": ("the solver's SymmetricRepeat of the one car-region symmetry boundary lying on y=0 (bounds within "
                  "tolerance_m of y=0); with none, a new private GraphicsSymmetricRepeat, plane a,b,c,d = plane_abcd, "
                  "mode REPEAT; several y=0 symmetry repeats fail; saved transforms unchanged"),
    "plane_abcd": [0, 1, 0, 0]}
BOTTOM_DATA_DOMAIN = "simulated half-domain shown as the full car, mirrored across the y=0 symmetry plane"
BOTTOM_LEGEND = {
    "layout": ("one horizontal legend centred under the car; its estimated box (bar, labels, title) must stay inside "
               "the image, clear of the car frame and the axis triad, and below y gate_band_top so the blank-render "
               "gate never samples it"),
    "x": 0.3, "y": 0.05, "length": 0.4, "thickness": 0.025, "label_height": 0.018, "title_height": 0.019, "label_room": 0.03,
    "text_rgb": [0.12, 0.15, 0.18], "gate_band_top": 0.14, "triad_box_x0_x1_y0_y1": [0, 0.13, 0, 0.24]}
# Mirrors the WSS_CF_* constants and skinFrictionReferences in ExportResultSweep4K.java; tests bind the two. Every wall
# shear still (full car and rear wing) is coloured by it, so stills at different speeds compare (the team, 2026-11-27).
WALL_SHEAR_SKIN_FRICTION = {
    "field": "built-in Skin Friction Coefficient: function SkinFrictionCoefficient, class SkinFrictionCoefficientFunction (never a user function); none fails",
    "definition": "Cf = |tau_w| / (0.5 rho U^2)",
    "legend_title": "Skin Friction Coefficient (the field's presentation name, set to it on the private copy if renamed; dimensionless, so no units)",
    "reference_velocity": ("|Air_Speed|, the sim's global vector parameter in SI; a missing, non-vector, non-velocity, non-finite or zero "
                           "Air_Speed fails this target only, before any image"),
    "reference_density": ("the density the solver used: the constant-density material's own value, which Density on all car "
                          "surfaces (also for the rear wing stills) must match; otherwise the area average of Density on the car "
                          "surfaces; the Density reports are set to kg/m^3 and read in SI; never the saved Pressure Coefficient "
                          "reference"),
    "density_warning": ("a saved built-in Pressure Coefficient reference density more than density_tolerance (relative) from the "
                        "fluid density is recorded with a warning in render-config.json"),
    "density_tolerance": 0.005,
    "set_on": "the private copy only, never saved",
    "drawn_record": ("after the print the displayer's colouring field, colour mode, units, range, clip, legend labels, format and "
                     "title and both references are read back, must match this contract and the references set, and are written "
                     "as the stills manifest image's colour beside its SHA-256; operator acceptance and publication reject a "
                     "missing record or reference, or any disagreement with render-config"),
    "vector_range_pa": [0, 2],
    "vector_range_rule": "the LIC vector's own range is not shown (the colours are Cf); fixed so it never depends on the saved scene",
    "record": ("render-config.json keeps quantity, field, units dimensionless, range, range_rule, skin_friction (reference velocity "
               "and density with their sources, dynamic pressure, the saved references, the saved Pressure Coefficient reference "
               "density, warnings) and warnings")}
BOTTOM_SURFACE = {
    "bottom-stills-pressure": {
        "field": "built-in Pressure", "units": "Pa", "preferred_scene": "Streamline_and_Surface_Pressure",
        "selection": ("saved ScalarDisplayer of built-in Pressure on exactly the 13 car boundaries; prefer the one in "
                      "preferred_scene, else all candidates must be equivalent, else fail listing them; when the preferred "
                      "displayer shows the built-in Pressure Coefficient instead, coefficient applies"),
        "range": [-300, 300], "range_rule": "fixed -300 to 300 Pa (#216, as the saved UC27 surface pressure scenes)",
        "legend_labels": 7, "legend_label_format": "%.0f",
        "coefficient": SURFACE_COEFFICIENT},
    "bottom-stills-wall-shear-stress": {
        "field": ("the solver's built-in Wall Shear Stress vector, looked up by its internal function name "
                  "WallShearStress (never a user field function) and matched as that same object, never by presentation "
                  "name; the still draws that vector itself on a new vector displayer, whatever the saved source"),
        "units": "dimensionless", "preferred_scene": "Wall Shear Stress",
        "selection": ("saved ScalarDisplayer of the built-in vector's magnitude, or saved VectorDisplayer of the built-in vector "
                      "however coloured (the UC27 Wall Shear Stress scene is one), whose inputs include all 13 car boundaries; "
                      "prefer the one in preferred_scene, else all candidates must be equivalent, else fail listing them; none "
                      "fails before any image; it gives the colour map and LIC settings only, never the colouring or range; "
                      "among several, the one the earlier rule chose (a scalar of the magnitude, or a vector coloured by its own "
                      "magnitude) wins, else they must agree on colour map, reversal and LIC settings"),
        "shown_as": ("Line Integral Convolution (LIC) streaks of the built-in vector on the car surface, coloured by "
                     "skin_friction's field (VectorColorMode.SCALAR) over range with the saved colour map (#227); STAR batch "
                     "refusing LIC fails"),
        "skin_friction": WALL_SHEAR_SKIN_FRICTION,
        "lic": ("when the selected saved displayer is a LIC vector displayer, copy its three visual LIC settings, intensity, "
                "noise frequency and line length (wss_display_mode_source saved), capping a saved intensity above "
                "lic_intensity_max at lic_intensity_max so the surface colour does not fade; otherwise set LIC explicitly with "
                "intensity lic_intensity_explicit and STAR's own noise frequency and line length (explicit); intensity must lie "
                "strictly between 0 (no streaks) and 1 (grey LIC only), noise frequency and line length within STAR's [0, 1] "
                "bounds; with no preferred_scene candidate, candidates must also agree on display mode and every stored LIC "
                "setting; render-config.json records wss_display_mode, wss_display_mode_source, wss_lic (applied and saved "
                "intensity, noise frequency, line length, the deprecated AppendData flag) and wss_projection (the new "
                "displayer's default); the display mode property re-read after the print must still be LIC and is written to "
                "display-mode-after-print.json; only the preview image shows the streaks were drawn"),
        "lic_intensity_explicit": 0.5, "lic_intensity_max": 0.5,
        "range": [0, 0.015], "range_rule": "fixed 0 to 0.015 Skin Friction Coefficient whatever the saved range or colouring (the team, 2026-11-27)",
        "legend_labels": 4, "legend_label_format": "%-6.3g"}}
BOTTOM_IMAGE = "stills/bottom-minus-z.png"
# Mirror REAR_WING_BOUNDARIES and the REAR_WING_* frame constants in ExportResultSweep4K.java; tests bind them.
REAR_WING_FRAMING = {
    **{key: BOTTOM_FRAMING[key] for key in ("view", "direction_to_camera_xyz", "up_xyz", "projection", "screen")},
    "fit": ("shown rear wing bounds (the raw rear wing bounds, mirrored across y=0 exactly when the car is; no padding) "
            "projected on the view's screen axes fill frame_x or frame_y, whichever binds first, centred in that frame; "
            "parallel scale is half the visible height"),
    "frame_x": [0.10, 0.90], "frame_y": [0.25, 0.95]}
REAR_WING_PARTS = {
    "boundaries": ["Rear Wing"],
    "shown": "the rear wing's elements and endplates: the car region's Rear Wing boundary",
    "hidden": "every other car part, the wing mountings and swan necks included",
    "source": ("the saved displayer, field, range, colour map, legend and LIC are chosen on the whole car exactly as for the "
               "full-car still, so the two compare directly"),
    "missing": ("no Rear Wing boundary in the car region, unavailable bounds, or bounds that are not a plausible wing (an "
                "extent under min_extent_m or over max_extent_m, or outside the car bounds) fail before any image with a "
                "reason starting 'No identifiable rear wing'; the run's other media are separate targets and unaffected"),
    "min_extent_m": 0.02, "max_extent_m": 3}
# Mirrors BEHIND_VIEW, BEHIND_IMAGE, BEHIND_DIRECTION and BEHIND_UP; the frame is the bottom rear wing still's.
REAR_WING_BEHIND_FRAMING = {
    "view": "minus-x", "direction_to_camera_xyz": [-1, 0, 0], "up_xyz": [0, 0, 1], "projection": "parallel",
    "screen": "looking forward along +X from behind the wing, level: +Z up, -Y right",
    **{key: REAR_WING_FRAMING[key] for key in ("fit", "frame_x", "frame_y")}}
REAR_WING_FRAMINGS = {**{target: REAR_WING_FRAMING for target in REAR_WING_BOTTOM_STILLS},
                      **{target: REAR_WING_BEHIND_FRAMING for target in REAR_WING_REAR_STILLS}}
BEHIND_IMAGE = "stills/rear-minus-x.png"
REAR_WING_IMAGES = {**{target: BOTTOM_IMAGE for target in REAR_WING_BOTTOM_STILLS}, **{target: BEHIND_IMAGE for target in REAR_WING_REAR_STILLS}}
# Mirrors LIGHTING_SPECULAR and REAR_WING_SPECULAR; the full-car stills keep STAR's default lighting.
REAR_WING_LIGHTING = {
    "order": ["ambient", "diffuse", "specular", "specular power"], "specular": 0,
    "rule": ("the new displayer's own lighting with only its specular term set to specular, read back before any image; "
             "render-config.json records lighting_default and lighting")}
# Mirror the RADIATOR_* constants in ExportResultSweep4K.java; tests bind the two (the team approved this view on 2026-12-02).
RADIATOR_IMAGE = "stills/radiator-upstream.png"
RADIATOR_FACE = {
    "region": "every region whose name contains region_word (any case): a full-domain car has a left and a right one",
    "region_word": "radiator",
    "report": "Radiator Upstream Mass Flow",
    "boundary_word": "upstream",
    "candidates": ("the parts of the saved report named report (exact name) that have faces, read first; only when none of their faces "
                   "passes, every boundary of every radiator region whose name contains boundary_word (any case). A part needs bounds, "
                   "a plausible size, a Pressure Coefficient that varies over it (a region interface or zero-area wall reads one "
                   "constant value) and a radiator region it belongs to (core_region)"),
    "report_parts_without_faces": ("a part the report selects for which STAR has no bounds on the volume mesh has zero faces: it is no "
                                   "face from the report (recorded in render-config.json radiator report_parts_without_faces), not a "
                                   "failed read; a part that exists but cannot be read fails the job"),
    "face_table": ("STAR's face table of the part: X, Y, Z, the field, the three Area components and the three Velocity components, "
                   "found by name, all required. Every row must have every column and every one of those values finite, or the job "
                   "fails; only blank lines are ignored. A face weighs its area |Area|"),
    "area_required": "the Area field function is required (statistics, the plane and the flow check are weighted by face area); without it the job fails",
    "split": ("a part's faces are one face, or a left (centroid y < 0) and a right (centroid y > 0) face: split only when its face "
              "centroids lie on both sides of y = 0 and b - a is more than split_band times the part's y extent (its bounds), where a is "
              "the largest y the left faces reach and b the smallest y the right faces reach, from STAR's bounds of each side (the faces' "
              "own extents; a threshold of the part on Position[1] at 0). Nothing else ever splits a part, so the answer does not "
              "depend on the cells"),
    "split_band": 0.1,
    "plausible_size": ("largest extent min_span_m to max_span_m, second at least min_width_m; each face (each side of a split part) needs "
                       "at least min_faces faces"),
    "min_span_m": 0.03, "max_span_m": 1.5, "min_width_m": 0.02, "min_faces": 20,
    "plane": ("the smallest principal axis of the area-weighted face centres in closed form, whenever the centres span a plane (the "
              "middle eigenvalue of their covariance above the smallest by more than 1e-6 of the largest). Only when they do not (on a "
              "line or at one point), the area-weighted mean of the face normals (the sum of the face area vectors); when that is zero "
              "too, the job fails. Either is oriented by upstream_check, and neither depends on a starting vector"),
    "core_region": ("the radiator region the face belongs to. The boundary is the candidate itself when it is a region boundary, or "
                    "the boundary STAR assigns it to when it is a part surface (the saved report selects a part surface on the UC27 runs). "
                    "The region is that boundary's own region when that is a radiator region, else the one radiator region the boundary's "
                    "interfaces reach. Any other part, a part surface assigned to no boundary, or interfaces reaching no radiator region "
                    "or more than one, fails the job; never chosen by distance"),
    "upstream_check": ("from the solution, not the name: with the face normal pointed into the bounds centre of core_region (which must "
                       "lie more than core_side_m off the face plane), the face-area-weighted normal velocity must be at least "
                       "min_through_flow of the area-weighted speed, so flow enters the radiator core through the face; a face the flow "
                       "leaves the core through (a downstream face a stale report selects) or runs along fails"),
    "core_side_m": 0.001, "min_through_flow": 0.1,
    "choice": ("of the faces that pass, the one whose centroid has the most negative y (the side a half-car run has); render-config.json "
               "radiator records the chosen face and whether another exists"),
    "drawn": ("only the chosen face is drawn: the whole part when it was not split, else its faces on the chosen side of y = 0 (a "
              "threshold of the part on Position[1]). The area of STAR's face table of what is drawn must equal the chosen face's "
              "area within drawn_area_tolerance (relative), or the job fails"),
    "drawn_area_tolerance": 0.01,
    "skip": "no radiator face found",
    "skip_rule": ("only an affirmative absence ends the job with no image and a source-bound skip result (render-config.json result "
                  "and radiator, a stills manifest with no images and skip): no region named like region_word and no saved report "
                  "part with faces, or no candidate at all (no report part with faces and no boundary named like boundary_word in any "
                  "radiator region). A failed read, report parts with faces but no radiator region to check them against, or "
                  "candidates none of which passes fail the job instead (retryable, no skip); no coordinates are hard-coded")}
RADIATOR_FRAMING = {
    "view": "upstream", "projection": "parallel",
    "direction": ("square-on to the face plane from the side the flow comes from: against the face normal into the radiator core, "
                  "as face upstream_check found it"),
    "up": "+Z projected onto the face plane (+X when the face is within about 18 degrees of horizontal)",
    "fit": ("the face centres projected on the view's screen axes fill frame_x or frame_y, whichever binds first, centred in that "
            "frame; parallel scale is half the visible height"),
    "frame_x": [0.06, 0.80], "frame_y": [0.08, 0.90], "eye_distance_m": 1.0}
RADIATOR_SURFACE = {
    "field": "built-in Pressure Coefficient: the field of the saved Surface Pressure displayer in Streamline_and_Surface_Pressure",
    "source": SURFACE_COEFFICIENT["rule"],
    "requires": ("the saved displayer must show the built-in Pressure Coefficient on exactly the car surfaces (dimensionless, unit "
                 "conversion 1); a saved Pressure in Pa, or no such displayer, fails this target only"),
    "copied": ["colour map", "colour map reverse", "fill"],
    "range": [-1, 1], "range_rule": "fixed -1 to 1 Pressure Coefficient on every run (the team, 2026-12-02)", "units": "dimensionless",
    "outside_range": "clip NONE: values beyond the range take the end colours, the end labels marked",
    "legend_labels": 11, "legend_label_format": "%.1f"}
RADIATOR_LEGEND = {
    "layout": ("one vertical legend right of the face: bar at x, y with height and width, labels right of it, title above; its "
               "estimated box must stay inside the image, clear of the face as framed and of the axis triad"),
    "x": 0.85, "y": 0.15, "height": 0.66, "width": 0.022, "label_height": 0.022, "title_height": 0.022,
    "text_rgb": [0.12, 0.15, 0.18], "triad_box_x0_x1_y0_y1": [0, 0.13, 0, 0.24]}
RADIATOR_CONTEXT = {
    "walls": ("every wall boundary of every region that is not a region interface, not ground, symmetry or tunnel (NON_CAR_NAMES) "
              "and not one of the face parts"),
    "cut": ("a private threshold part of the walls on the signed distance from the face plane (positive towards the camera) from "
            "-depth_m to front_m, so nothing in or in front of the face plane hides it"),
    "depth_m": 0.5, "front_m": -0.002, "colour_rgb": [0.8, 0.8, 0.8], "displayer": "new PartDisplayer, surface only, no outline or mesh"}
RADIATOR_LIGHTING = {**REAR_WING_LIGHTING, "applies_to": "the new face displayer only; the grey context keeps STAR's default"}
# Mirrors DOMAIN_RULE, the DOMAIN_* tolerances, FULL_DOMAIN and the SWEEP_* layout constants in ExportResultSweep4K.java;
# tests bind them.
# The macro detects a full-domain sim from the solved sim (whole tunnel rotated for yaw, pitch or roll; the car fixed); half-car
# sims keep every historical value. Bottom stills keep their own mirror rule (a car spanning y=0 is drawn whole, not mirrored).
DOMAIN_RULE = ("full only when every symmetry boundary of the fluid regions has known extents and none lies on y=0 (both y ends "
               "within tolerance_m), the car reaches at least car_side_m to each side of y=0 and the fluid extends beyond the car by "
               "more than tolerance_m on each side in y; anything else, including a failed read, keeps the historical half-domain "
               "rendering and never fails the render")
FULL_DOMAIN_STILLS = {"data_domain": "actual simulated full domain, no mirroring", "detection": DOMAIN_RULE, "tolerance_m": 0.005,
                      "car_side_m": 0.1}
FULL_DOMAIN_SWEEP = {
    **FULL_DOMAIN_STILLS, "frame_data_domain": "actual simulated full domain", "legend_y": 0.24, "label_band_top": 0.14,
    "frame_margin": 0.02, "legend_gap": 0.02,
    "reserved_x0_x1_y0_y1": {"axis_triad": [0, 0.13, 0, 0.24], "caption": [0, 0.92, 0, 0.08], "watermark": [0, 0.245, 0.93, 1]},
    "layout_rule": ("the section (the crop box on screen) is fitted at its own aspect ratio into the largest free window of the "
                    "frame: inside frame_margin, clear of the reserved caption (two lines, the second with the longest plausible "
                    "attitude text), axis triad and watermark areas by frame_margin, and leaving room on its right for legend_gap "
                    "and the legend with its title and labels; section and legend are centred across the window and the section "
                    "in its height; the parallel scale and focal point follow from that section"),
    "legend_rule": ("the legend bar starts legend_gap plus the estimated title overhang to the right of the section, at y legend_y; "
                    "its bar, labels and title boxes must stay in the image, clear of the section and the reserved areas and above "
                    "label_band_top, or the job fails before any frame")}
# Mirrors the VELOCITY_* constants in ExportResultSweep4K.java; tests bind the two. Every velocity sweep shares it.
VELOCITY_LOOK = {
    "scene": "Velocity Planes and Surface Pressure",
    "scene_rule": "the exact name, else the one scene differing only in case or underscores; read only, never drawn",
    "displayer_rule": ("among the saved vector displayers of the built-in Velocity with a plane section normal to the sweep axis: "
                       "the one named <axis> Normal ... Plane, else the only one; a saved scene is not swept, so its settings "
                       "go on a new private vector displayer on the swept plane"),
    "shown_as": ("Line Integral Convolution (LIC) streaks of the built-in Velocity (following the copied projection), coloured by "
                 "the Velocity magnitude scalar (colour_mode), so the colour is the full magnitude whatever that projection is"),
    "colour_mode": "SCALAR",
    "copied": ["LIC intensity", "LIC noise frequency", "LIC line length", "projection", "colour map", "number of colours"],
    "colourmap": "blue-yellow-red",
    "colourmap_rule": "the saved displayer's table when it has this name, else STAR's predefined table of this name; never reversed",
    "range_rule": ("side by side from the range of the quantity that colours the saved displayer (its vector magnitude when "
                   "coloured by its vector, its colouring scalar when that is the built-in Velocity magnitude): only fixed "
                   "endpoints are read, each in SI (a typed number in any units or an expression such as 2 x Air_Speed alike); "
                   "a fixed side keeps its saved value, an automatic side takes 0 (min) or range_fallback_air_speed_factor x "
                   "|Air_Speed| (max; the sim's Air_Speed global, SI, rounded to the nearest whole m/s); a fixed endpoint that is "
                   "negative, not finite or unreadable, a result that is not increasing, a wholly automatic range, or a displayer "
                   "missing or coloured by anything else takes 0 to that max; render-config.json velocity_look records range (the "
                   "range used), range_source (saved, saved-min, saved-max or fallback), saved_range, saved_range_auto, "
                   "air_speed_si_m_s (null when Air_Speed is missing or not finite, the reason in air_speed_problem; only a "
                   "range that needs the fallback max then fails) and fallback_max_m_s, and the encoder rederives the range "
                   "from them; beyond the range values take the end colours"),
    "range_fallback_air_speed_factor": 2,
    "legend_label_rule": ("labels evenly spaced from min to max at %.<d>f, d at most the fewest decimals that keep six labels "
                          "distinct; the first d from 0 and count of 6, 5, 4 or 3 whose min and step are whole at d decimals "
                          "(round steps), else six labels at the fewest decimals (0-61.1: 0, 12, 24, 37, 49, 61); render-config.json "
                          "velocity_look records legend_labels, legend_label_format and legend_label_texts, and the full-domain "
                          "legend check uses the longest label's width"),
    "fallback": ("a missing scene or displayer, or saved settings that are not usable, fall back to the explicit values so an older "
                 "sim still renders this look; render-config.json velocity_look records path saved-scene, saved-scene-partial or "
                 "explicit, every reason and the source of each setting"),
    "failure": "STAR batch refusing LIC, or no table of colourmap's name, fails before any frame; velocity_look records why",
    "lic_intensity_explicit": 0.5, "lic_intensity_rule": "a usable saved intensity is applied unchanged and recorded",
    "unchanged": "the car stays hidden; camera, framing, frames, image size and legend position are the sweep's own",
    "frame_budget": {
        "early_check_frames": 10, "early_speedup": 6,
        "first_check_frames": 45, "window_frames": 31, "speedup": 3, "sustained_checks": 45, "margin_seconds": 150,
        "rule": ("timed from the end of the first frame, against the time left before the job end minus margin_seconds; a render "
                 "stops from early_check_frames on if the frames left, at early_speedup times the fastest frame so far, cannot "
                 "fit, or from first_check_frames on if for sustained_checks checks in a row they cannot fit at speedup times the "
                 "median of the last window_frames; the reason goes to frame-budget-stop.json")}}
# Mirrors PRESSURE_LIC_DISPLAYERS and pressureLicLook in ExportResultSweep4K.java; tests bind the two. Every pressure sweep
# shares the look; each contract names its own saved displayer (the team's post-processing setup, 2026-11-22).
PRESSURE_LIC_DISPLAYERS = {"pressure-x": "X Plane WITH LIC", "pressure-y": "Y Plane WITH LIC", "pressure-z": "Z Slice WITH LIC"}
PRESSURE_LIC_LOOK = {
    "scene": "Total Pressure Coefficient",
    "rule": ("when scene holds a displayer named lic_displayer the sweep draws its look on a new vector displayer on the swept plane; "
             "without it the scalar plane of saved_displayer is drawn exactly as before; several displayers of that name, or one "
             "that is not a vector displayer, fail"),
    "shown_as": ("Line Integral Convolution streaks of the built-in Velocity, coloured (SCALAR) by the scalar plane's own Total "
                 "Pressure Coefficient field"),
    "requires": ("LIC display mode, SCALAR colour mode, the built-in Velocity, the scalar plane's Total Pressure Coefficient field "
                 "in dimensionless units, a fixed (never automatic), finite, increasing colour range that agrees with the saved "
                 "minimum and maximum, usable LIC settings, a finite increasing vector range and one saved plane passing "
                 "saved_input_names; anything else fails before any frame and render-config.json pressure_look records why"),
    "copied": ["colour range", "colour map", "colour map reverse", "number of colours", "LIC intensity", "LIC noise frequency",
               "LIC line length", "projection", "vector units", "vector clip", "vector range", "vector automatic range mode"],
    "outside_range": "clip NONE: colours beyond the range take the end colours",
    "legend_labels": 5, "legend_label_format": "%.2f",
    "unchanged": "the car stays hidden; legend position and size, camera, framing, frames and image size are the pressure sweep's own",
    "record": ("render-config.json pressure_look: look lic (path saved-scene, every copied value) or scalar (path scalar-plane); a "
               "LIC sweep re-reads its display and colour mode after the first frame into display-mode-after-print.json instead of "
               "the Smooth Filled check")}
# Mirrors the CP_* constants in ExportResultSweep4K.java; tests bind the two.
CP_SWEEP_POLICY = {
    "stations": {"dy_m": 0.01, "edge_inset_m": 0.0005, "max_stations": 400,
                 "extent": ("Min/Max reports of Laboratory Position[1] over the sections' input parts: both sides of the car for "
                            "a full domain, the modelled side for a half car"),
                 "rule": "every multiple of dy_m strictly inside the extent by edge_inset_m, plus the saved plane y and Cp_Plot_Y when present",
                 "preview": "first, saved-plane and last stations only"},
    "parameter": {"name": "Cp_Plot_Y", "rule": "a finite scalar global parameter of this name (SI metres) is where the page starts; absent, the saved plane y"},
    "quant": {"x_m": 0.0001, "value": 0.001, "dtype": "int16le-interleaved", "overflow": "a value outside int16 at this step fails the job, never clips"},
    "outputs": {"stations": "cp-sweep-stations.json", "reference": "cp-sweep-reference.csv", "manifest": "cp-sweep-manifest.json"},
    "data_domain": "actual simulated domain, no mirroring: both sides of the car for a full domain, the modelled side for a half car"}
SOURCE_KEYS = {"job_id", "path", "sha256", "bytes", "iteration", "cells"}
TOKEN = re.compile(r"@@[A-Z_0-9]+@@")
# This list is intentionally explicit. Editing template identity sites requires
# reviewing this audit too; arbitrary text/number substitutions are forbidden.
TOKEN_COUNTS = {
    "ExportResultSweep4K.java": {"SOURCE_BYTES": 2, "SOURCE_CELLS": 3, "SOURCE_ITERATION": 5,
        "SOURCE_JOB": 3, "SOURCE_PATH": 2, "SOURCE_SHA256": 1, "TARGET": 1, "FRAME_COUNT": 1},
    "source_guard.py": {"SOURCE_BYTES": 1, "SOURCE_CELLS": 1, "SOURCE_ITERATION": 1,
        "SOURCE_JOB": 1, "SOURCE_PATH": 1, "SOURCE_SHA256": 1},
    "run_render.py": {"RUNNER_DEADLINE": 1, "MEMORY_GUARD_GIB": 1},
    "resource_usage.py": {},
    "job.sh": {"SOURCE_JOB": 1, "SOURCE_PATH": 1, "SOURCE_SHA256": 1, "TARGET": 1, "TIME_LIMIT": 1, "ALLOCATED_CPUS": 2, "MPI_RANKS": 2, "ALLOCATION_SECONDS": 1, "MEMORY_GIB": 1, "MEMORY_MIB": 1, "CORE_HOUR_CAP": 1},
    "encode.sh": {"TARGET": 1, "ENCODE_HOURS": 1, "ENCODE_CORE_HOURS": 1, "ENCODE_TIME_LIMIT": 1},
    "encode_video.py": {"SOURCE_BYTES": 1, "SOURCE_CELLS": 1, "SOURCE_ITERATION": 1,
        "SOURCE_JOB": 1, "SOURCE_PATH": 1, "SOURCE_SHA256": 1, "TARGET": 2, "FRAME_COUNT": 1},
    "manifest.json": {"SOURCE_BYTES": 1, "SOURCE_CELLS": 1, "SOURCE_ITERATION": 1,
        "SOURCE_JOB": 1, "SOURCE_PATH": 1, "SOURCE_SHA256": 1, "TARGET": 1, "RUNNER_DEADLINE": 1, "TIME_LIMIT_MINUTES": 1, "CORE_HOUR_CAP": 1, "ALLOCATED_CPUS": 1, "MPI_RANKS": 1, "MEMORY_GIB": 1, "MEMORY_GUARD_GIB": 1},
}


def validate_source(source: dict) -> dict:
    """Validate metadata only; canonical real-file proof is mandatory on Fir."""
    if type(source) is not dict or set(source) != SOURCE_KEYS:
        raise ValueError("source requires exactly job_id, path, sha256, bytes, iteration, cells")
    job = source["job_id"]
    if type(job) is not str or re.fullmatch(r"[1-9][0-9]{0,17}", job) is None:
        raise ValueError("job_id must be a positive numeric string of at most 18 digits")
    if type(source["sha256"]) is not str or re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) is None:
        raise ValueError("sha256 must be exactly 64 lowercase hexadecimal characters")
    for key, upper in (("bytes", 1024**5), ("iteration", 2**31-1), ("cells", 10**12)):
        if type(source[key]) is not int or not 1 <= source[key] <= upper:
            raise ValueError(f"{key} must be a positive bounded integer (maximum {upper})")
    raw = source["path"]
    if type(raw) is not str or len(raw) > 1024 or re.fullmatch(r"/scratch/[A-Za-z0-9_./-]+", raw) is None:
        raise ValueError("path must be an absolute Fir /scratch result path with safe characters")
    path = PurePosixPath(raw)
    if (path.as_posix() != raw or any(part in (".", "..") for part in raw.split("/")) or
            len(path.parts) < 6 or path.parts[-3:] != ("results", job, "result.sim")):
        raise ValueError("path must be canonical /scratch/.../results/<job_id>/result.sim")
    return dict(source)


# A Cp sweep source above this many cells (UC27 half cars are about 94 M, full domains about 200 M) gets the longer limit.
CP_SWEEP_LARGE_CELLS = 120_000_000
CP_SWEEP_LARGE_MINUTES = 30


def render_allocation(target: str, auto=False, cells=None) -> dict:
    """The render job's one-node allocation; MPI ranks and the billed cap are derived from it. cells sizes a Cp sweep."""
    if not (auto or target in BOUNDED_TARGETS):
        kind = "historical"
    else:
        kind = ("video" if target in SWEEPS else "wing-still" if target in REAR_WING_STILLS else "cp-sweep" if target in CP_SWEEP
                else "radiator-still" if target in RADIATOR_STILLS else "bottom-still" if target in BOTTOM_STILLS else "streamline-still")
    allocation = dict(RENDER_ALLOCATIONS[kind], kind=kind)
    if kind == "cp-sweep" and cells is not None and cells > CP_SWEEP_LARGE_CELLS:
        allocation.update(minutes=CP_SWEEP_LARGE_MINUTES, runner_deadline=CP_SWEEP_LARGE_MINUTES * 60 - 60)
    allocation["mpi_ranks"] = allocation["cpus"] - RENDER_THREADS - HELPER_RESERVE
    allocation["core_hour_cap"] = max(allocation["cpus"], allocation["memory_gib"] / 3.9) * allocation["minutes"] / 60
    if allocation["mpi_ranks"] < 1 or not allocation["guard_gib"] < allocation["memory_gib"]:
        raise ValueError("Render allocation leaves no MPI ranks or memory guard headroom")
    if kind != "historical" and allocation["core_hour_cap"] > MEDIA_JOB_CAP_CORE_HOURS:
        raise ValueError("Render allocation exceeds the media per-job cap")
    return allocation


def _runtime(source: dict, target: str, auto=False) -> dict[str, bytes]:
    contract = json.loads((TEMPLATES / f"contracts/{target}.json").read_bytes())
    frames = contract.get("frames")
    if target in SWEEPS and (type(frames) is not int or not 5 <= frames <= 1000):
        raise ValueError("Target contract differs from bounded frame policy")
    allocation = render_allocation(target, auto=auto, cells=source["cells"])
    minutes = allocation["minutes"]
    encode_minutes = ENCODE_MINUTES["velocity" if target.startswith("velocity-") else "other"]
    values = {"ENCODE_TIME_LIMIT": "%02d:%02d:00" % divmod(encode_minutes, 60), "ENCODE_HOURS": str(encode_minutes / 60),
              "ENCODE_CORE_HOURS": "%.3f" % (max(2, 8 / 3.9) * encode_minutes / 60),
              "SOURCE_JOB": source["job_id"], "SOURCE_PATH": source["path"],
              "SOURCE_SHA256": source["sha256"], "SOURCE_BYTES": str(source["bytes"]),
              "SOURCE_ITERATION": str(source["iteration"]), "SOURCE_CELLS": str(source["cells"]),
              "TARGET": target, "TIME_LIMIT": "%02d:%02d:00" % divmod(minutes, 60),
              "RUNNER_DEADLINE": str(allocation["runner_deadline"]),
              "TIME_LIMIT_MINUTES": str(minutes),
              "CORE_HOUR_CAP": (lambda cap: str(int(cap)) if cap == int(cap) else str(cap))(allocation["core_hour_cap"]),
              "ALLOCATED_CPUS": str(allocation["cpus"]),
              "MPI_RANKS": str(allocation["mpi_ranks"]),
              "ALLOCATION_SECONDS": str(minutes * 60),
              "MEMORY_GIB": str(allocation["memory_gib"]),
              "MEMORY_MIB": str(allocation["memory_gib"] * 1024),
              "MEMORY_GUARD_GIB": str(allocation["guard_gib"]),
              "FRAME_COUNT": str(frames if target in SWEEPS else 0)}
    output = {}
    for name, counts in TOKEN_COUNTS.items():
        raw = (TEMPLATES / name).read_bytes()
        if b"\r" in raw:
            raise ValueError(f"Template must use LF: {name}")
        template = raw.decode("utf-8")
        actual = {token[2:-2]: template.count(token) for token in set(TOKEN.findall(template))}
        if actual != counts:
            raise ValueError(f"Audited token sites differ in {name}: {actual}")
        rendered = TOKEN.sub(lambda match: values[match.group()[2:-2]], template)
        if "@@" in rendered:
            raise ValueError(f"Residual template token in {name}")
        output[name] = rendered.encode("utf-8")
    name = f"contracts/{target}.json"
    output[name] = (TEMPLATES / name).read_bytes()
    manifest = json.loads(output["manifest.json"])
    expected = {"job": source["job_id"], **{key: source[key] for key in SOURCE_KEYS - {"job_id"}}}
    if manifest["expected_source"] != expected or manifest["targets"] != [target]:
        raise ValueError("Rendered manifest identity does not match requested source/target")
    contract = json.loads(output[name])
    if contract["sweep_id"] != target or (target in SWEEPS and contract["sweep_direction"] != "upper coordinate to lower coordinate"):
        raise ValueError("Target contract does not match bounded field export")
    if target.startswith("velocity-"):
        axis = target[-1].upper()
        expected = {"axis": axis, "axis_index": "XYZ".index(axis), "quantity": "Velocity magnitude",
                    "velocity_root": "Velocity", "field_class_simple_name": "VectorMagnitudeFieldFunction",
                    "units": "m/s", "range": None, "body_visible": False, "width": 3840, "height": 2160,
                    "velocity_look": VELOCITY_LOOK}
        if any(contract.get(key) != value for key, value in expected.items()):
            raise ValueError("Velocity contract differs from axis/magnitude/SI/hidden-body policy")
    if target.startswith("pressure-") and (contract.get("lic_displayer") != PRESSURE_LIC_DISPLAYERS[target] or
                                           contract.get("lic_look") != PRESSURE_LIC_LOOK or contract.get("scene") != PRESSURE_LIC_LOOK["scene"]):
        raise ValueError("Pressure contract differs from the saved LIC look policy")
    if not target.startswith("pressure-") and ("lic_look" in contract or "lic_displayer" in contract):
        raise ValueError("Target contract differs from bounded field export: only pressure sweeps have the saved LIC look")
    if target in STILLS and any(contract.get(key) != value for key, value in {
            "views": ["plus-x", "minus-y", "plus-z", "isometric"], "max_parts": 100,
            "preview_parts": 2, "body_visible": True, "width": 3840, "height": 2160,
            "camera_framing": STILLS_FRAMING, **STILLS_POLICY[target]}.items()):
        raise ValueError("Streamline contract differs from bounded stills policy")
    if target in BOTTOM_STILLS and any(contract.get(key) != value for key, value in {
            "views": ["minus-z"], "body_visible": True, "width": 3840, "height": 2160,
            "camera_framing": BOTTOM_FRAMING, "legend": BOTTOM_LEGEND, "surface": BOTTOM_SURFACE[target], "image": BOTTOM_IMAGE,
            "mirror": BOTTOM_MIRROR, "data_domain": BOTTOM_DATA_DOMAIN}.items()):
        raise ValueError("Bottom stills contract differs from bounded stills policy")
    if target in REAR_WING_STILLS and any(contract.get(key) != value for key, value in {
            "views": [REAR_WING_FRAMINGS[target]["view"]], "body_visible": True, "width": 3840, "height": 2160,
            "camera_framing": REAR_WING_FRAMINGS[target], "legend": BOTTOM_LEGEND, "surface": BOTTOM_SURFACE[REAR_WING_COUNTERPART[target]],
            "image": REAR_WING_IMAGES[target], "mirror": BOTTOM_MIRROR, "data_domain": BOTTOM_DATA_DOMAIN, "shown_parts": REAR_WING_PARTS,
            "lighting": REAR_WING_LIGHTING}.items()):
        raise ValueError("Rear wing stills contract differs from bounded stills policy")
    if target not in REAR_WING_STILLS and "shown_parts" in contract:
        raise ValueError("Target contract differs from bounded field export: only rear wing stills limit the shown parts")
    if target not in REAR_WING_STILLS + RADIATOR_STILLS and "lighting" in contract:
        raise ValueError("Target contract differs from bounded field export: only rear wing and radiator stills change the lighting")
    if target in RADIATOR_STILLS and any(contract.get(key) != value for key, value in {
            "views": ["upstream"], "body_visible": True, "width": 3840, "height": 2160, "camera_framing": RADIATOR_FRAMING,
            "legend": RADIATOR_LEGEND, "surface": RADIATOR_SURFACE, "face": RADIATOR_FACE, "context": RADIATOR_CONTEXT,
            "image": RADIATOR_IMAGE, "lighting": RADIATOR_LIGHTING, "data_domain": "actual simulated domain, no mirroring"}.items()):
        raise ValueError("Radiator still contract differs from bounded stills policy")
    if target not in RADIATOR_STILLS and any(key in contract for key in ("face", "context")):
        raise ValueError("Target contract differs from bounded field export: only the radiator still has a face and context")
    if target in CP_SWEEP and any(contract.get(key) != value for key, value in CP_SWEEP_POLICY.items()):
        raise ValueError("Cp sweep contract differs from the bounded Cp sweep policy")
    expected_full = FULL_DOMAIN_SWEEP if target in SWEEPS else FULL_DOMAIN_STILLS if target in STILLS else None
    if contract.get("full_domain") != expected_full:
        raise ValueError("Target contract differs from the full-domain policy")
    if target == "streamline-stills-velocity" and "pressure_preferred_scene" in contract:
        raise ValueError("Streamline contract differs from bounded stills policy: the velocity-only variant has no pressure")
    if target in STILLS:
        del manifest["preview_indices"]
        manifest.update(preview_parts=contract["preview_parts"], max_parts=100, views=contract["views"], video_encoder=False)
    elif target in CP_SWEEP:
        del manifest["preview_indices"]
        manifest.update(outputs=contract["outputs"], video_encoder=False)
    elif target in BOTTOM_STILLS or target in REAR_WING_STILLS or target in RADIATOR_STILLS:
        del manifest["preview_indices"]
        manifest.update(views=contract["views"], images=len(contract["views"]), video_encoder=False)
    else:
        manifest["preview_indices"] = [0, frames // 4, frames // 2, 3 * frames // 4, frames - 1]
    output["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    return output


def prepare(source: dict, target: str, destination: Path, *, auto=False, auto_attempt=0) -> dict:
    """Create-only package; return the exact persisted export plan.

    An existing destination (including an incomplete package) always raises.
    Partial packages remain available for inspection and have no valid plan.
    """
    source = validate_source(source)
    if type(target) is not str or target not in TARGETS:
        raise ValueError("Unsupported field target")
    if not isinstance(destination, Path):
        raise TypeError("destination must be a pathlib.Path")
    runtime = _runtime(source, target, auto=auto)
    files = [{"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
             for name, data in sorted(runtime.items())]
    plan = {
        "schema": 1, "kind": "field", "target": target, "source": source, "files": files,
        "output_prefixes": {"preview": "preview-", "render": "render-"},
        "encoder": {"script": "encode.sh", "render_directory_env": "AERO_ENCODE_RENDER_DIR",
                    "variants": [target + "-4k.mp4", target + "-1080p.mp4"],
                    "frames": json.loads(runtime[f"contracts/{target}.json"]).get("frames"),
                    "fps": 30, "preview_encodable": False, "separate_allocation": True},
    }
    if auto:
        # Each operator retry is a new attempt with its own plan, package and Fir intents.
        if type(auto_attempt) is not int or not 0 <= auto_attempt <= MAX_AUTO_ATTEMPT:
            raise ValueError("Automatic attempt must be an integer from 0 to %d" % MAX_AUTO_ATTEMPT)
        plan["auto_accept"] = True
        plan["automatic_attempt"] = auto_attempt
    if target in STILLS or target in BOTTOM_STILLS or target in REAR_WING_STILLS or target in CP_SWEEP or target in RADIATOR_STILLS:
        plan["encoder"] = None
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "contracts").mkdir(exist_ok=False)
    for name, data in runtime.items():
        with (destination / name).open("xb") as stream:
            stream.write(data)
    with (destination / "export-plan.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(plan, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return plan
