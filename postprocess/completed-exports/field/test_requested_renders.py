"""Offline requests #181/#184/#185: generated policy and local guard fixtures."""
import colorsys
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import builder
from test_builder import SOURCE
from test_contracts import load_module
import sys

ASPECT = 3840 / 2160
STILLS_VIEWS = [('plus-x', [1, 0, 0], [0, 0, 1]), ('minus-y', [0, -1, 0], [0, 0, 1]),
                ('plus-z', [0, 0, 1], [0, 1, 0]), ('isometric', [1, -1, 1], [0, 0, 1])]
UC27_CAR = ([-1.95, -0.7, 0.0], [0.92, 1e-11, 1.18])  # invented size


def pad(lower, upper, framing=builder.STILLS_FRAMING):
    """The macro's stills padding around the raw car bounds (not the sweep crop's)."""
    return ([a - p for a, p in zip(lower, framing['pad_lower_m'])], [b + p for b, p in zip(upper, framing['pad_upper_m'])])


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def unit(a):
    norm = math.sqrt(dot(a, a))
    return [x / norm for x in a]


def stills_camera(car_lower, car_upper, lower, upper, direction, up, framing=builder.STILLS_FRAMING):
    """Independent reference for the macro's per-view stills camera."""
    to_camera = unit(direction)
    right = unit(cross(up, to_camera))
    screen_up = cross(to_camera, right)

    def projected(low, high):
        extent = [b - a for a, b in zip(low, high)]
        return [dot(extent, [abs(x) for x in right]), dot(extent, [abs(x) for x in screen_up])]

    car, box = projected(car_lower, car_upper), projected(lower, upper)
    (left, right_edge), (bottom, top) = framing['frame_x'], framing['frame_y']
    down_x, down_y = dot(framing['downstream_xyz'], right), dot(framing['downstream_xyz'], screen_up)
    room_x = right_edge - left if abs(down_x) > 1e-6 else 2 * min(0.5 - left, right_edge - 0.5)
    room_y = top - bottom if abs(down_y) > 1e-6 else 2 * min(0.5 - bottom, top - 0.5)
    fits = {'car_width': car[0] / (2 * ASPECT * framing['car_width_fill']),
            'car_height': car[1] / (2 * framing['car_height_fill']),
            'box_width': box[0] / (2 * ASPECT * room_x), 'box_height': box[1] / (2 * room_y)}
    binding = max(fits, key=fits.get)
    scale = fits[binding]
    car_fill = [car[0] / (2 * ASPECT * scale), car[1] / (2 * scale)]
    fill = [box[0] / (2 * ASPECT * scale), box[1] / (2 * scale)]
    cx = right_edge - fill[0] / 2 if down_x < -1e-6 else left + fill[0] / 2 if down_x > 1e-6 else 0.5
    cy = top - fill[1] / 2 if down_y < -1e-6 else bottom + fill[1] / 2 if down_y > 1e-6 else 0.5
    centre = [(a + b) / 2 for a, b in zip(lower, upper)]
    focal = [c - (cx - 0.5) * 2 * scale * ASPECT * r - (cy - 0.5) * 2 * scale * u
             for c, r, u in zip(centre, right, screen_up)]
    car_offset = [(a + b) / 2 - f for a, b, f in zip(car_lower, car_upper, focal)]
    car_center = [0.5 + dot(car_offset, right) / (2 * ASPECT * scale), 0.5 + dot(car_offset, screen_up) / (2 * scale)]
    return dict(parallel_scale=scale, fit_binding=binding, focal=focal, car_fill=car_fill, car_center_frame=car_center,
                box_fill=fill, box_center_frame=[cx, cy], screen_right=right, screen_up=screen_up)


# STAR 20.04 legend text as measured on the r3 velocity frames and r4 stills (title height
# .019): the title "<field> (<units>)" is centred on the bar's right edge, <= .0048 of the
# width per character, its top ~.04 above the bar; "< -300" ends .029 right of the bar.
LEGEND_TITLE_CHAR_WIDTH, LEGEND_LABEL_WIDTH, LEGEND_TITLE_ROOM, LEGEND_BELOW = 0.0052, 0.04, 0.045, 0.01
UC27_LEGEND_TITLES = ('Pressure (Pa)', 'Velocity: Magnitude (m/s)')
STILLS = ('streamline-stills', 'streamline-stills-velocity')
UC27_AIR_SPEED_SI = [-50 / 3.6, 0.0, 0.0]
# STAR 20.04 predefined "blue-yellow-red" stops (star.vis.DefaultColorMapEditor), UC27's saved surface pressure map.
BLUE_YELLOW_RED = [(0.1098, 0.1137, 0.5412), (0.0667, 0.2627, 0.5098), (0.1529, 0.4627, 0.7686), (0.4157, 0.7294, 0.8235),
                   (0.6667, 0.8353, 0.4235), (0.9882, 0.9922, 0.3451), (1.0, 0.5020, 0.2549), (0.9412, 0.2353, 0.1451),
                   (0.5333, 0.1804, 0.0627)]


def _linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(rgb):
    return 0.2126 * _linear(rgb[0]) + 0.7152 * _linear(rgb[1]) + 0.0722 * _linear(rgb[2])


def cie_lightness(rgb):
    y = _luminance(rgb)
    return 116 * y ** (1 / 3) - 16 if y > 216 / 24389 else 24389 / 27 * y


def contrast_on_white(rgb):
    return 1.05 / (_luminance(rgb) + 0.05)


def stills_legend_box(y, title, legends=builder.STILLS_LEGENDS):
    """Independent reference for the frame-fraction box [x0, x1, y0, y1] one stills legend occupies."""
    edge, half = legends['x'] + legends['bar_width'], len(title) * LEGEND_TITLE_CHAR_WIDTH / 2
    return [min(legends['x'], edge - half), max(edge + LEGEND_LABEL_WIDTH, edge + half), y - LEGEND_BELOW, y + legends['height'] + LEGEND_TITLE_ROOM]


def boxes_overlap(a, b):
    return a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]


BOTTOM = builder.BOTTOM_STILLS
# STAR 20.04 titles "<field presentation name> (<units>)"; the WSS magnitude title is the longest expected.
UC27_BOTTOM_TITLES = ('Pressure (Pa)', 'Wall Shear Stress: Magnitude (Pa)')


def bottom_camera(car_lower, car_upper, framing=builder.BOTTOM_FRAMING):
    """Independent reference for the macro's bottom-still camera: raw car bounds fill the frame, centred."""
    to_camera = unit(framing['direction_to_camera_xyz'])
    right = unit(cross(framing['up_xyz'], to_camera))
    screen_up = cross(to_camera, right)
    extent = [b - a for a, b in zip(car_lower, car_upper)]
    car = [dot(extent, [abs(x) for x in right]), dot(extent, [abs(x) for x in screen_up])]
    (left, right_edge), (bottom, top) = framing['frame_x'], framing['frame_y']
    fits = {'car_width': car[0] / (2 * ASPECT * (right_edge - left)), 'car_height': car[1] / (2 * (top - bottom))}
    binding = max(fits, key=fits.get)
    scale = fits[binding]
    cx, cy = (left + right_edge) / 2, (bottom + top) / 2
    centre = [(a + b) / 2 for a, b in zip(car_lower, car_upper)]
    focal = [c - (cx - 0.5) * 2 * scale * ASPECT * r - (cy - 0.5) * 2 * scale * u for c, r, u in zip(centre, right, screen_up)]
    fill = [car[0] / (2 * ASPECT * scale), car[1] / (2 * scale)]
    return dict(parallel_scale=scale, fit_binding=binding, focal=focal, car_fill=fill, screen_right=right, screen_up=screen_up,
                car_frame=[cx - fill[0] / 2, cx + fill[0] / 2, cy - fill[1] / 2, cy + fill[1] / 2])


def bottom_legend_box(title, legend=builder.BOTTOM_LEGEND):
    """Independent reference for the horizontal bottom-still legend box [x0, x1, y0, y1]."""
    centre = legend['x'] + legend['length'] / 2
    half = max(legend['length'] / 2 + LEGEND_LABEL_WIDTH / 2, len(title) * LEGEND_TITLE_CHAR_WIDTH / 2)
    return [centre - half, centre + half, legend['y'] - legend['label_room'], legend['y'] + legend['thickness'] + LEGEND_TITLE_ROOM]


def java_number(java, name):
    """The literal value of one macro constant, e.g. BOTTOM_LEFT=.02."""
    found = re.findall(r'\b%s=(-?[0-9.]+)[,;]' % name, java)
    assert len(found) == 1, (name, found)
    return float(found[0])


def stills_helpers(java, name, main, replacements=()):
    """Standalone class with the macro's pure stills helpers (no STAR classes) and a main body."""
    pieces = [re.search(r'  private static Map<String,Object> map\(.*\n', java).group(0),
              java[java.index('  private static String json('):java.index('  private Object named(')],
              re.search(r'  private static void finite\(.*\n', java).group(0),
              java[java.index('  // Stills framing:'):java.index('  public void execute()')]]
    body = ''.join(pieces)
    for old, new in replacements:
        assert body.count(old) == 1, old
        body = body.replace(old, new)
    return ('import java.util.*;\npublic class %s {\n  private static final int WIDTH=3840, HEIGHT=2160;\n' % name + body +
            '  public static void main(String[] args){\n' + main + '  }\n}\n')


def run_java(root, sources):
    """Compile all classes in one javac call; return each class's stdout."""
    root.mkdir(exist_ok=True)
    for name, source in sources.items():
        (root / (name + '.java')).write_text(source)
    subprocess.run(['javac', '-d', str(root)] + [str(root / (name + '.java')) for name in sources], check=True, capture_output=True)
    return {name: subprocess.run(['java', '-cp', str(root), name], check=True, capture_output=True, text=True).stdout for name in sources}


# Optional: compile the whole macro against an installed STAR-CCM+ 20.04 Java API (needs its JDK 21).
STAR_API_JARS = Path(os.environ.get('AERO_STAR_API_JARS', r'C:\Program Files\Siemens\20.04.007-R8\STAR-CCM+20.04.007-R8\star\lib\java\platform\modules\ext'))
STAR_JAVAC = Path(os.environ.get('AERO_STAR_JAVAC', r'C:\Program Files\Siemens\20.04.007-R8\jdk\win64\jdk21.0.5\bin\javac.exe'))


class RequestedRenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def package(self, target):
        destination = self.root / target
        return destination, builder.prepare(SOURCE, target, destination)

    def test_new_jobs_are_bounded_by_the_media_job_cap(self):
        # Right-sized from Fir job 2779216 (128 CPUs / 480 GiB, peak ~100-110 GB): videos 64 CPUs / 240 GiB / 90 min,
        # stills 32 CPUs / 160 GiB, 60 min streamline and 20 min bottom; MPI ranks stay derived (CPUs - 16 render
        # threads - 8 helpers).
        expected = {'video': (64, 240, 90, 216), 'streamline-still': (32, 160, 60, 144), 'bottom-still': (32, 160, 20, 144), 'wing-still': (32, 160, 8, 144),
                    'cp-sweep': (64, 240, 15, 216), 'radiator-still': (32, 160, 10, 144)}
        targets = sorted(builder.BOUNDED_TARGETS) + [(t, True) for t in builder.TARGETS]
        for item in targets:
            target, auto = item if isinstance(item, tuple) else (item, False)
            with self.subTest(target=target, auto=auto):
                destination = self.root / (target + ('-auto' if auto else ''))
                plan = builder.prepare(SOURCE, target, destination, auto=auto)
                package = destination
                shell = (package / 'job.sh').read_text()
                manifest = json.loads((package / 'manifest.json').read_text())
                resources = manifest['resources']
                kind = ('video' if target in builder.SWEEPS else 'wing-still' if target in builder.REAR_WING_STILLS else 'cp-sweep' if target in builder.CP_SWEEP else 'radiator-still' if target in builder.RADIATOR_STILLS else 'bottom-still' if target in BOTTOM
                        else 'streamline-still')
                self.assertEqual(builder.render_allocation(target, auto=auto)['kind'], kind)
                cpus, memory, minutes, guard = expected[kind]
                ranks = cpus - 16 - 8
                self.assertEqual((resources['allocated_cpus'], resources['mpi_ranks'], resources['time_limit_minutes']), (cpus, ranks, minutes))
                self.assertEqual((resources['render_threads'], resources['helper_reserve']), (16, 8))
                billed = max(cpus, memory / 3.9) * minutes / 60
                self.assertAlmostEqual(resources['core_hour_cap'], billed)
                self.assertLessEqual(resources['core_hour_cap'], 96)
                self.assertIn('#SBATCH --cpus-per-task=%d' % cpus, shell)
                self.assertIn('#SBATCH --time=%02d:%02d:00' % divmod(minutes, 60), shell)
                self.assertIn('SLURM_JOB_END_TIME - SLURM_JOB_START_TIME))" -le %d' % (minutes * 60), shell)
                self.assertIn('test "${SLURM_CPUS_PER_TASK:?}" -eq %d' % cpus, shell)
                self.assertIn('RANKS=%d\n' % ranks, shell)
                self.assertIn('data.update(mpi_ranks=%d,' % ranks, shell)
                self.assertEqual((resources['memory_GiB'], resources['memory_guard_GiB']), (memory, guard))
                self.assertIn('#SBATCH --mem=%dG' % memory, shell)
                self.assertIn('SLURM_MEM_PER_NODE:?}" -eq %d' % (memory * 1024), shell)
                self.assertIn('= %s core-equivalent-hours' % (int(billed) if billed == int(billed) else billed), shell)
                self.assertEqual(resources['runner_deadline_seconds'], minutes * 60 - 60)
                # The media worker and the Fir helper read the same request from job.sh.
                self.assertLessEqual(builder.render_allocation(target, auto=auto)['core_hour_cap'], builder.MEDIA_JOB_CAP_CORE_HOURS)
                resources_module = load_module(package / 'resource_usage.py')
                with patch.dict(sys.modules, {'resource_usage': resources_module}):
                    runner = load_module(package / 'run_render.py')
                self.assertEqual(runner.MEMORY_LIMIT_BYTES, guard * 1024**3)
                limit = guard * 1024**3
                sample = dict(available=True, current_bytes=limit, sampled_peak_bytes=limit, kernel_peak_bytes=memory * 1024**3,
                              working_bytes=limit - 1, sampled_peak_working_bytes=limit - 1)
                self.assertFalse(runner.memory_exceeded(sample))
                self.assertTrue(runner.memory_exceeded(dict(sample, working_bytes=limit, sampled_peak_working_bytes=limit)))
                for row in plan['files']:
                    self.assertNotIn(b'\r', (package / row['name']).read_bytes())
                    self.assertNotIn(b'@@', (package / row['name']).read_bytes())
        # Expected wall time at the new size: about twice the 128-CPU wall (longest video 18.75 min; streamline stills
        # 5.4 min measured, about 20.3 min planned for the 100-part maximum; bottom stills 2.3 min) fits each limit.
        self.assertLessEqual(2 * 18.75, expected['video'][2] - 5)
        self.assertLessEqual(2 * 43.31 / 128 * 60, expected['streamline-still'][2] - 5)
        self.assertLessEqual(2 * 2.3, expected['bottom-still'][2] - 5)
        historical = builder.render_allocation('pressure-x')
        self.assertEqual((historical['cpus'], historical['memory_gib'], historical['minutes'], historical['mpi_ranks'], historical['guard_gib']),
                         (192, 725, 120, 168, 650))

    def test_contract_policy_drift_refused_before_output_creation(self):
        templates = self.root / 'templates'
        shutil.copytree(builder.TEMPLATES, templates)
        for target, key, wrong in [('velocity-x', 'axis', 'Y'), ('velocity-y', 'units', 'km/h'),
                                   ('velocity-z', 'body_visible', True), ('velocity-x', 'range', [0, 40]),
                                   ('velocity-y', 'velocity_look', dict(builder.VELOCITY_LOOK, colourmap='blue-red')),
                                   ('velocity-z', 'velocity_look', dict(builder.VELOCITY_LOOK, scene='Total Pressure Coefficient')),
                                   ('velocity-x', 'velocity_look', dict(builder.VELOCITY_LOOK, range=[0, 40])),
                                   ('streamline-stills', 'max_parts', 1000),
                                   ('streamline-stills', 'views', ['plus-x']),
                                   ('streamline-stills', 'pressure_preferred_scene', 'Total Pressure Coefficient'),
                                   ('streamline-stills', 'camera_framing', dict(builder.STILLS_FRAMING, car_width_fill=0.3)),
                                   ('streamline-stills', 'streamline_colouring', dict(builder.STILLS_COLOURING, colourmap='blue-yellow-red')),
                                   ('streamline-stills', 'streamline_colouring', dict(builder.STILLS_COLOURING, mode='CONSTANT')),
                                   ('streamline-stills', 'legends', dict(builder.STILLS_LEGENDS, velocity_y=0.5)),
                                   ('streamline-stills', 'car_surface', builder.STILLS_SURFACE['streamline-stills-velocity']),
                                   ('streamline-stills', 'streamline_colouring', builder.STILLS_VELOCITY_COLOURING),
                                   ('streamline-stills-velocity', 'streamline_colouring', builder.STILLS_COLOURING),
                                   ('streamline-stills-velocity', 'streamline_colouring', dict(builder.STILLS_VELOCITY_COLOURING, range_lower_factor=0)),
                                   ('streamline-stills-velocity', 'legends', builder.STILLS_LEGENDS),
                                   ('streamline-stills-velocity', 'car_surface', dict(builder.STILLS_SURFACE['streamline-stills-velocity'], colour_rgb=[1, 1, 1])),
                                   ('streamline-stills-velocity', 'pressure_preferred_scene', 'Streamline_and_Surface_Pressure'),
                                   ('streamline-stills-velocity', 'camera_framing', dict(builder.STILLS_FRAMING, frame_x=[0.04, 0.9])),
                                   ('streamline-stills-velocity', 'views', ['plus-x']),
                                   ('bottom-stills-pressure', 'surface', dict(builder.BOTTOM_SURFACE['bottom-stills-pressure'], range=[-200, 200])),
                                   ('bottom-stills-pressure', 'surface', builder.BOTTOM_SURFACE['bottom-stills-wall-shear-stress']),
                                   ('bottom-stills-pressure', 'camera_framing', dict(builder.BOTTOM_FRAMING, frame_x=[0, 1])),
                                   ('bottom-stills-pressure', 'image', 'stills/stream-0000-plus-z.png'),
                                   ('bottom-stills-wall-shear-stress', 'views', ['plus-z']),
                                   ('bottom-stills-wall-shear-stress', 'legend', dict(builder.BOTTOM_LEGEND, y=0.3)),
                                   ('bottom-stills-wall-shear-stress', 'surface', dict(builder.BOTTOM_SURFACE['bottom-stills-wall-shear-stress'], preferred_scene='Surface Pressure')),
                                   ('bottom-stills-wall-shear-stress', 'data_domain', 'mirrored full car')]:
            path = templates / 'contracts' / (target + '.json')
            original = path.read_bytes()
            contract = json.loads(original); contract[key] = wrong
            path.write_text(json.dumps(contract), encoding='utf-8', newline='\n')
            with patch.object(builder, 'TEMPLATES', templates):
                with self.assertRaisesRegex(ValueError, 'contract differs'):
                    builder.prepare(SOURCE, target, self.root / 'refused')
            self.assertFalse((self.root / 'refused').exists())
            path.write_bytes(original)

    def test_stills_enumerate_saved_parts_without_editing_them_or_saved_scenes(self):
        for target in STILLS:
            with self.subTest(target=target):
                self.check_stills_enumeration(target)

    def check_stills_enumeration(self, target):
        package, plan = self.package(target)
        self.assertIsNone(plan['encoder'])
        manifest = json.loads((package / 'manifest.json').read_text())
        self.assertEqual((manifest['targets'], manifest['video_encoder'], manifest['max_parts']), ([target], False, 100))
        java = (package / 'ExportResultSweep4K.java').read_text()
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        for expected in ('sim.getPartManager().getObjects()', 'instanceof StreamPart',
                         'streams.sort(Comparator.comparing', 'out.resolve("streamline-inventory.json")',
                         'if(streams.isEmpty())throw', 'if(streams.size()>100)throw',
                         'line.getInputParts().setObjects(stream)', 'getObjects().size()!=1',
                         '"plus-x","minus-y","plus-z","isometric"',
                         'double[][] directions={{1,0,0},{0,-1,0},{0,0,1},{1,-1,1}}',
                         'mode.equals("preview")?Math.min(2,streams.size()):streams.size()', 'Arrays.equals(approved,configBytes)',
                         'getFunction("Pressure")', 'savedCarInputs(inputs,carSet,car)',
                         'out.resolve("stills-manifest.json")'):
            self.assertIn(expected, stills)
        self.assertLess(stills.index('if(streams.isEmpty())throw'), stills.index('createScene('))
        self.assertIsNone(re.search(r'\b(?:stream|original|saved)\.(?:set\w+|copyProperties)\s*\(', stills))
        self.assertIsNone(re.search(r'\.(?:saveState|run|step|clearSolution|initializeSolution|generateVolumeMesh)\s*\(', java))
        encoder = load_module(package / 'encode_video.py')
        with self.assertRaisesRegex(ValueError, 'no video encoder'):
            encoder._validate_contract(self.root, package)
        before = (package / 'export-plan.json').read_bytes()
        with self.assertRaises(FileExistsError):
            builder.prepare(SOURCE, target, package)
        self.assertEqual(before, (package / 'export-plan.json').read_bytes())

    def test_si_units_use_fundamental_exponents_with_one_message_per_condition(self):
        # Native STAR 20.04: Velocity/Pressure Dimensions sit in derived slots and
        # never equal a Builder().length(1).time(-1) / mass(1).length(-1).time(-2) value.
        package, _ = self.package('velocity-x')
        java = (package / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('private static void siUnits'):java.index('private static FieldFunction velocityMagnitude')]
        self.assertIn('units.getFundamental().toIntArray()', helper)
        self.assertIn('field.getDimensions().equals(units.getDimensions())', helper)
        self.assertEqual(helper.count('throw new IllegalStateException('), 5)
        self.assertEqual(helper.count('; found "+'), 4)
        magnitude = java[java.index('private static FieldFunction velocityMagnitude'):]
        magnitude = magnitude[:magnitude.index('return field;')]
        self.assertEqual(magnitude.count('throw new IllegalStateException('), 4)
        self.assertIn('siUnits("Velocity magnitude",field,units,"m/s",Dimensions.Builder().length(1).time(-1).build())', magnitude)
        self.assertIn('field=velocityMagnitude(sim,units)', java)
        self.assertIn('siUnits("Surface pressure",pressure,units,"Pa",', java)
        self.assertNotIn('Built-in velocity magnitude/SI units mismatch', java)
        self.assertNotIn('getDimensions().equals(speed)', java)
        self.assertNotIn('getDimensions().equals(pressureDimensions)', java)

    def test_surface_pressure_prefers_streamline_scene_then_equivalent_candidates(self):
        package, _ = self.package('streamline-stills')
        contract = json.loads((package / 'contracts/streamline-stills.json').read_text())
        java = (package / 'ExportResultSweep4K.java').read_text()
        self.assertIn('STREAMLINE_PRESSURE_SCENE="%s"' % contract['pressure_preferred_scene'], java)
        rule = java[java.index('private static ScalarDisplayer surfacePressure'):java.index('public void execute()')]
        preferred = rule.index('if(preferred.size()==1)return preferred.get(0);')
        self.assertLess(rule.index('if(candidates.isEmpty())throw'), preferred)
        self.assertLess(preferred, rule.index('if(preferred.size()>1)throw'))
        self.assertLess(rule.index('if(preferred.size()>1)throw'), rule.index('if(!equivalent(candidates.get(0),c))throw'))
        self.assertIn('+listed);', rule)
        same = java[java.index('private static boolean equivalent'):java.index('private static ScalarDisplayer surfacePressure')]
        for check in ('getFieldFunction().equals', 'getInputParts().getObjects()', 'getUnits().equals', 'getRangeMin()==',
                      'getRangeMax()==', 'getLookupTable().equals', 'getLutReverse()==', 'getFillModeEnum()=='):
            self.assertIn(check, same)
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        self.assertIn('original=surfacePressure(candidates)', stills)
        self.assertIn('"pressure_candidate_scenes",candidateScenes', stills)
        self.assertNotIn('candidates.size()!=1', stills)
        # The velocity-only variant needs no saved pressure scalar: selection and its checks run only for streamline-stills.
        guarded = stills[stills.index('if(!velocityOnly){'):stills.index('// Streamline colour:')]
        for check in ('original=surfacePressure(candidates)', 'representationProof(original.getRepresentation(),volume)',
                      'siUnits("Surface pressure",pressure,units,"Pa",', 'min>=max)throw'):
            self.assertIn(check, guarded)
        self.assertIn('boolean velocityOnly=stillsVelocityOnly(stillsId);', stills)
        self.assertNotIn('pressure_preferred_scene', (self.package('streamline-stills-velocity')[0] / 'contracts/streamline-stills-velocity.json').read_text())

    def test_sweep_planes_use_explicit_smooth_filled_contour_style(self):
        # #167: saved Automatic resolved to cell Filled on 65135225 and drew stepped cell edges.
        for target in builder.SWEEPS:
            package, _ = self.package(target)
            java = (package / 'ExportResultSweep4K.java').read_text()
            sweep = java[java.index('private void export()'):]
            self.assertIn('scalar.setFillMode(ScalarFillMode.NODE_FILLED);', sweep)
            self.assertIn('if(scalar.getFillModeEnum()!=ScalarFillMode.NODE_FILLED)throw', sweep)
            self.assertNotIn('scalar.setFillMode(original.getFillModeEnum())', sweep)
            self.assertLess(sweep.index('scalar.setFillMode(ScalarFillMode.NODE_FILLED);'), sweep.index('scene.initializeAndWait();'))
            self.assertIn('String shownFill=scalar==null?"none (LIC vector displayer)":scalar.getFillModeEnum().toString();', sweep)
            self.assertIn('\\"fill\\":"+q(shownFill)', sweep)
            self.assertIn('\\"saved_fill\\":"+q(original.getFillModeEnum().toString())', sweep)
            # Scene.initializeAndWait() is a no-op in STAR 20.04.007; on Fir job 2378972 the effective
            # style read right after it was a stale Filled and became Smooth Filled only after the first
            # print. So the pre-print read is diagnostic only and the check always runs after the first print.
            init = sweep.index('scene.initializeAndWait();')
            after_init = 'int effectiveFillAfterInit=scalar==null?0:scalar.getInt(ScalarDisplayer.EFFECTIVE_FILLMODE_TAG);'
            between = sweep[init + len('scene.initializeAndWait();'):sweep.index(after_init)]
            self.assertTrue(all(line.strip().startswith('//') for line in between.strip().splitlines()), between)
            self.assertLess(sweep.index(after_init), sweep.index('String config='))
            self.assertNotIn('effectiveFillAtInit', sweep)
            loop = sweep[sweep.index('for(int i:indices) {'):sweep.index('acceptedConfig(out,fingerprint);')]
            self.assertEqual(loop.count('scene.printAndWait('), 1)
            reread = 'int effectiveFill=scalar.getInt(ScalarDisplayer.EFFECTIVE_FILLMODE_TAG);'
            confirm = ('smoothFilledConfirmed(effectiveFill,effectiveFillName(effectiveFill),'
                       'ScalarFillMode.NODE_FILLED.getValue(),true);')
            order = [loop.index(text) for text in ('scene.printAndWait(', 'if(firstFrame) {', reread, confirm,
                                                   'String checked="after_first_frame";',
                                                   'Files.writeString(out.resolve("effective-fill.json")', 'firstFrame=false;',
                                                   'acceptImage(out.resolve("frames/frame-0000.png"),legendX);')]
            self.assertEqual(order, sorted(order))
            self.assertEqual(sweep.count('firstFrame=false;'), 1)
            # render-config.json is written before frames and must match the preview byte for byte.
            config = sweep[sweep.index('String config='):sweep.index('byte[] configBytes')]
            self.assertNotIn('effective_fill', config)

    def test_velocity_contracts_bind_the_macro_constants_and_no_other_target_has_the_look(self):
        look = builder.VELOCITY_LOOK
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        self.assertEqual(look['scene'], 'Velocity Planes and Surface Pressure')
        self.assertEqual((look['colourmap'], look['range_fallback_air_speed_factor']), ('blue-yellow-red', 2))
        self.assertNotIn('range', look)
        self.assertIn('VELOCITY_LOOK_SCENE="%s",VELOCITY_LOOK_COLOURMAP="%s";' % (look['scene'], look['colourmap']), java)
        self.assertIn('VELOCITY_RANGE_FALLBACK_FACTOR=%d,VELOCITY_LIC_INTENSITY=.5;' % look['range_fallback_air_speed_factor'], java)
        self.assertEqual(look['lic_intensity_explicit'], .5)
        budget = look['frame_budget']
        self.assertIn('VELOCITY_BUDGET_EARLY_FRAMES=%d,VELOCITY_BUDGET_FIRST_CHECK=%d,VELOCITY_BUDGET_WINDOW=%d,VELOCITY_BUDGET_SUSTAINED=%d,VELOCITY_BUDGET_MARGIN_S=%d;' % (
            budget['early_check_frames'], budget['first_check_frames'], budget['window_frames'], budget['sustained_checks'], budget['margin_seconds']), java)
        self.assertIn('VELOCITY_BUDGET_EARLY_SPEEDUP=%d,VELOCITY_BUDGET_SPEEDUP=%d;' % (budget['early_speedup'], budget['speedup']), java)
        self.assertEqual(look['colour_mode'], 'SCALAR')
        self.assertNotIn('legend_labels', look); self.assertNotIn('legend_label_format', look)
        self.assertIn('0, 12, 24, 37, 49, 61', look['legend_label_rule'])
        for target in builder.TARGETS:
            contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_bytes())
            with self.subTest(target=target):
                if target.startswith('velocity-'):
                    self.assertEqual(contract['velocity_look'], look)
                    self.assertIsNone(contract['range'])
                    self.assertEqual((contract['frames'], contract['width'], contract['height'], contract['fps']),
                                     (210, 3840, 2160, 30))
                    self.assertFalse(contract['body_visible'])
                    self.assertEqual(contract['scene'], 'Total Pressure Coefficient')
                else:
                    self.assertNotIn('velocity_look', contract)
        # Every sweep, LIC or not, gets the same 90 min video allocation (96 core-h cap).
        for target in builder.SWEEPS:
            allocation = builder.render_allocation(target, auto=True)
            self.assertEqual((allocation['cpus'], allocation['memory_gib'], allocation['minutes'], allocation['core_hour_cap']), (64, 240, 90, 96))
            self.assertLessEqual(allocation['core_hour_cap'], builder.MEDIA_JOB_CAP_CORE_HOURS)

    def test_velocity_sweep_draws_lic_on_the_swept_plane_and_leaves_scalar_targets_alone(self):
        package, _ = self.package('velocity-x')
        java = (package / 'ExportResultSweep4K.java').read_text()
        sweep = java[java.index('private void export()'):]
        branch = sweep[sweep.index('if(target.velocity()) {\n      lic='):sweep.index('String shownFill=')]
        velocity, scalar = branch.split('} else {\n    scalar=', 1)
        for text in ('lic=scene.getDisplayerManager().createVectorDisplayer(target.quantity());', 'lic.getInputParts().setObjects(plane);',
                     'lic.setRepresentation(volume);', 'lic.setUseIdealizations(false);',
                     'FieldFunction velocityRoot=((VectorMagnitudeFieldFunction)field).getRootFunction();',
                     'quantity.setFieldFunction(velocityRoot);', 'quantity.setAutoRange(AutoRangeMode.NONE);', 'quantity.setClip(ClipMode.NONE);',
                     'quantity.setRange(fixed);', 'look=velocityLook(sim,target,lic,velocityRoot,field,units,out);',
                     'double[] velocityRange=(double[])look.record().get("range");rangeMin=velocityRange[0];rangeMax=velocityRange[1];',
                     'pressureConfig+=",\\"velocity_look\\":"+json(look.record());'):
            self.assertIn(text, velocity)
        self.assertNotIn('Scalar', velocity)
        # Pressure and vorticity keep the scalar statements, no LIC and no extra config key.
        for text in ('scalar.getInputParts().setObjects(plane);', 'scalar.setFillMode(ScalarFillMode.NODE_FILLED);'):
            self.assertIn(text, scalar)
        self.assertNotIn('lic', scalar.lower().replace('scalar', ''))
        self.assertIn('LookupTable shownMap=look!=null?look.table():from.getLookupTable();boolean shownReverse=!target.velocity()&&from.getLutReverse();', sweep)
        self.assertIn('Legend from=look!=null&&look.levels()!=null?look.levels():original.getLegend(), legend=lic!=null?lic.getLegend():scalar.getLegend();', sweep)
        self.assertNotIn('VELOCITY_LOOK_MAX', java)
        self.assertNotIn('rangeMax=40', java)
        # The look is settled, and any failure recorded, before the config is written and before any frame.
        order = [sweep.index(text) for text in ('look=velocityLook(', 'String config=', 'render-config.json"),configBytes', 'for(int i:indices) {',
                                                'scene.printAndWait(', 'out.resolve("display-mode-after-print.json")', 'acceptImage(out.resolve("frames/frame-0000.png"),legendX);')]
        self.assertEqual(order, sorted(order))
        self.assertIn('STAR batch could not print the Line Integral Convolution velocity plane', sweep)
        # The legend layout, camera and frame loop stay the sweep's own. Velocity's six labels span its range (0, 5, ... 25 for 0-25); scalar sweeps keep theirs.
        self.assertIn('double legendX=axis==0?.64:.85;', sweep)
        self.assertIn('legend.setHeight(.62);legend.setWidth(.025);legend.setLabelHeight(.018);legend.setTitleHeight(.019);legend.setNumberOfLabels(target.velocity()?velocityLabels:5);legend.setLabelFormat(target.velocity()?velocityFormat:"%.2f");', sweep)
        self.assertIn('VELOCITY_LEGEND_LABELS=6', java); self.assertNotIn('VELOCITY_LEGEND_FORMAT', java)
        self.assertIn('view.setProjectionModeToParallel();', sweep)
        # The surface pressure displayer of the saved scene is not added: the car stays hidden.
        helper = java[java.index('private static VelocityLook velocityLook('):java.index('return new VelocityLook(look,table,source==null?null:savedLevels);')]
        self.assertNotIn('createScalarDisplayer', helper)
        for forbidden in ('saved.getDisplayerManager', 'savedScene.getDisplayerManager().create', 'source.set', 'candidate.set'):
            self.assertNotIn(forbidden, helper)
        for text in ('lookFailure(out,target,look,"STAR batch did not accept Line Integral Convolution', 'lookFailure(out,target,look,"The sim has no "',
                     'catch(RuntimeException unreadable){source=null;', 'settings.setIntensity(VELOCITY_LIC_INTENSITY);',
                     'luts.getObject(VELOCITY_LOOK_COLOURMAP)', '"path",source==null?"explicit":savedLic&&savedMap?"saved-scene":"saved-scene-partial"'):
            self.assertIn(text, helper)

    def test_velocity_colour_is_the_magnitude_scalar_whatever_projection_is_copied(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('private static VelocityLook velocityLook('):java.index('return new VelocityLook(look,table,source==null?null:savedLevels);')]
        # VectorColorMode.VECTOR would follow the projected vector, so a TANGENTIAL plane would plot in-plane speed under this legend.
        self.assertNotIn('setColorMode(VectorColorMode.VECTOR)', helper)
        order = [helper.index(text) for text in ('lic.setColorMode(VectorColorMode.SCALAR);', 'ColoringScalarDisplayQuantity colour=lic.getColoringScalar();',
                                                 'colour.setFieldFunction(magnitude);', 'colour.setUnits(units);', 'colour.setAutoRange(AutoRangeMode.NONE);',
                                                 'colour.setClip(ClipMode.NONE);', 'colour.setRange(range);', 'lic.setConstrain(savedProjection);')]
        self.assertEqual(order, sorted(order))
        self.assertIn('if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw lookFailure(', helper)
        self.assertIn('!magnitude.equals(colour.getFieldFunction())', helper)
        self.assertIn('"colour_field",magnitude.getFunctionName()', helper)
        # The re-read after the first frame guards the colour mode as well as the display mode.
        sweep = java[java.index('private void export()'):]
        self.assertIn('if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw new IllegalStateException("Velocity plane colour mode after the first frame', sweep)
        self.assertIn('"colour_mode_after_print",lic.getVectorColorModeEnum().name()', sweep)
        readme = (builder.ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('checked by eye', readme)

    def test_velocity_look_records_every_reason_and_leaves_intensity_as_saved(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('private static VelocityLook velocityLook('):java.index('return new VelocityLook(look,table,source==null?null:savedLevels);')]
        self.assertIn('List<String> reasons=new ArrayList<>();', helper)
        self.assertEqual(helper.count('reason='), 0)
        self.assertGreaterEqual(helper.count('reasons.add('), 5)
        self.assertIn('"reasons",reasons', helper)
        # A LIC that is not usable and a different colour map are both recorded, not just the first.
        self.assertNotIn('else if(source!=null&&!savedMap)', helper)
        self.assertIn('if(source!=null&&!savedMap)reasons.add(', helper)
        self.assertIn('if(chosen.reason()!=null)reasons.add(chosen.reason());', helper)
        # Saved intensity is applied unchanged and both values are recorded.
        self.assertIn('settings.setIntensity(savedSettings[0]);', helper)
        self.assertNotIn('INTENSITY_MAX', helper)
        self.assertIn('"saved_lic_settings_intensity_noise_length"', helper)

    def test_velocity_budget_stop_is_written_where_the_operator_can_fetch_it(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        sweep = java[java.index('private void export()'):]
        order = [sweep.index(text) for text in ('String stop=budget.observe(', 'Files.writeString(out.resolve("frame-budget-stop.json")', 'AERO_FRAME_BUDGET_STOP', 'throw new IllegalStateException(stop);')]
        self.assertEqual(order, sorted(order))
        self.assertIn('"render_config_sha256",fingerprint', sweep[order[0]:order[3]])
        self.assertNotIn('velocityOverBudget', java)

    def test_velocity_encodes_get_ninety_minutes_and_other_targets_keep_thirty(self):
        for target in builder.TARGETS:
            with self.subTest(target=target):
                package, _ = self.package(target)
                shell = (package / 'encode.sh').read_text()
                if target.startswith('velocity-'):
                    self.assertIn('#SBATCH --time=01:30:00', shell)
                    self.assertIn('# Separate encoding job: max(2, 8 / 3.9) * 1.5 = ~3.077 billed core-equivalent-hours.', shell)
                    self.assertAlmostEqual(max(2, 8 / 3.9) * 1.5, 3.077, places=3)
                else:
                    self.assertIn('#SBATCH --time=00:30:00', shell)
                    self.assertIn('# Separate encoding job: max(2, 8 / 3.9) * 0.5 = ~1.026 billed core-equivalent-hours.', shell)
                self.assertIn('#SBATCH --cpus-per-task=2', shell); self.assertIn('#SBATCH --mem=8G', shell)
                self.assertNotIn('@@', shell)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_velocity_plane_needs_laboratory_coordinates_and_a_true_axis_normal(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Velocity sweep look:'):java.index('  // End velocity look helpers')]
        self.assertIn('section.getCoordinateSystem() instanceof LabCoordinateSystem', java)
        cases = [('true', (1, 0, 0), 0), ('true', (-2, 0, 0), 0), ('true', (0, 1, 0), 1), ('true', (0, 0, 1), 2),
                 # A plane normal to X in a rotated frame is not normal to Laboratory X.
                 ('false', (1, 0, 0), 0), ('false', (0, 1, 0), 1),
                 ('true', (.7071, .7071, 0), 0), ('true', (1, 0, 0), 1), ('true', (0, 0, 0), 0), ('true', (float('nan'), 0, 0), 0)]
        def literal(value): return 'Double.NaN' if value != value else repr(float(value))
        main = ''.join('System.out.println(lookPlaneNormal(%s,new double[]{%s},%d));\n' % (lab, ','.join(literal(v) for v in normal), axis) for lab, normal, axis in cases)
        source = 'import java.util.*;\npublic class Plane {\n' + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-plane', {'Plane': source})['Plane'].splitlines()
        self.assertEqual(lines, ['true', 'true', 'true', 'true', 'false', 'false', 'false', 'false', 'false', 'false'])

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_frame_budget_decides_on_frame_time_sequences(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Velocity sweep look:'):java.index('  // End velocity look helpers')]
        # Each case: (frame count, seconds) runs of a 450-frame sweep with 2400 s after the first frame.
        finish = {'steady fast': [(450, 2.5)], 'steady just fits': [(450, 5.3)],
                  'one storage stall': [(46, 3), (1, 300), (403, 3)], 'stall at the first check': [(44, 4), (1, 500), (405, 3)],
                  'stall burst': [(100, 3), (20, 30), (330, 3)], 'repeated stalls': [(49, 2), (1, 120)] * 9,
                  'early slow 60': [(60, 15), (390, 3)], 'early slow 80': [(80, 12), (370, 3)], 'early slow 100': [(100, 8), (350, 3)],
                  'very slow start': [(30, 20), (420, 3.5)], 'slow middle': [(150, 2), (100, 12), (200, 2.5)],
                  'late fast': [(300, 6), (150, 2)], 'late slow': [(400, 2), (50, 20)]}
        hopeless = {'40 s per frame': ([(450, 40)], 9, 11), '20 s per frame': ([(450, 20)], 50, 60), '10 s per frame': ([(450, 10)], 170, 190)}
        cases = dict(finish, **{name: value[0] for name, value in hopeless.items()})
        for name, runs in finish.items():
            frames = sum(count for count, _ in runs); seconds = sum(count * value for count, value in runs)
            self.assertEqual(frames, 450, name); self.assertLess(seconds, 2400, name)
        main = ''.join('System.out.println(simulate(new double[][]{%s}));\n' % ','.join('{%d,%r}' % (count, float(value)) for count, value in runs) for runs in cases.values())
        # Any sweep that fits and whose frame times stay within a factor of three of each other is never stopped.
        main += ('Random random=new Random(20261108L);int stopped=0;\n'
                 'for(int run=0;run<400;run++){double[] times=new double[450];double low=.5+random.nextDouble()*4.5,sum=0;double level=1+random.nextDouble()*2;\n'
                 '  for(int i=0;i<450;i++){if(random.nextInt(40)==0)level=1+random.nextDouble()*2;times[i]=low*level;sum+=times[i];}\n'
                 '  if(sum>=2400)continue;\n'
                 '  double[][] each=new double[450][];for(int i=0;i<450;i++)each[i]=new double[]{1,times[i]};\n'
                 '  if(simulate(each)>=0)stopped++;}\n'
                 'System.out.println(stopped);\n'
                 # The last frame can never be stopped, even with no time left.
                 'FrameBudget last=new FrameBudget();for(int i=0;i<449;i++)last.observe(1,1000,1e9);System.out.println(last.observe(1000,0,-5)==null);\n')
        simulate = ('  static int simulate(double[][] runs){FrameBudget budget=new FrameBudget();int total=0,index=0;double used=0;for(double[] r:runs)total+=(int)r[0];\n'
                    '    for(double[] r:runs)for(int n=0;n<(int)r[0];n++){used+=r[1];if(budget.observe(r[1],total-1-index,2400-used)!=null)return index;index++;}\n'
                    '    return -1;}\n')
        source = 'import java.util.*;\npublic class Budget {\n' + helper + simulate + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-budget', {'Budget': source})['Budget'].splitlines()
        results = dict(zip(cases, lines))
        for name in finish:
            self.assertEqual(results[name], '-1', name + ' would finish and must not be stopped')
        for name, (_, low, high) in hopeless.items():
            self.assertTrue(low <= int(results[name]) <= high, name + ' stopped at frame ' + results[name])
        self.assertEqual(lines[len(cases):], ['0', 'true'])

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_frame_budget_lets_measured_lic_pressure_sweeps_finish_in_the_video_allocation(self):
        # Run 5339916 (94 M cells, 64 CPUs): LIC pressure frames took about 5.4 s. Pressure-y (Fir job 5362568) was at
        # frame 396 after 42 min, so loading and the first frame took about 6.4 min. With the old 45 min limit the
        # budget stopped it near frame 396; the video allocation must let the same frames finish, and still stop a
        # sweep that clearly can't.
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Velocity sweep look:'):java.index('  // End velocity look helpers')]
        margin, setup = 150, 6.4 * 60
        allocations = {'old': 45 * 60, 'video': builder.render_allocation('pressure-y', auto=True)['minutes'] * 60}
        frames = json.loads((builder.TEMPLATES / 'contracts/pressure-y.json').read_bytes())['frames']
        # The first four are the historical 450-frame sweep (449 frames after the first); the rest are today's sweep.
        cases = [('old', 449, 5.4), ('video', 449, 5.4), ('video', 449, 5.4 * 1.5), ('video', 449, 20),
                 ('video', frames - 1, 5.4 * 1.5), ('video', frames - 1, 20), ('video', frames - 1, 60)]
        simulate = ('  static int simulate(int frames,double each,double budget){FrameBudget b=new FrameBudget();double used=0;\n'
                    '    for(int i=0;i<frames;i++){used+=each;if(b.observe(each,frames-1-i,budget-used)!=null)return i;}\n'
                    '    return -1;}\n')
        main = ''.join('System.out.println(simulate(%d,%r,%r));\n' % (count, each, allocations[kind] - margin - setup) for kind, count, each in cases)
        source = 'import java.util.*;\npublic class LicBudget {\n' + helper + simulate + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        old, fits, slower, hopeless, short_slower, short_20, short_hopeless = map(
            int, run_java(self.root / 'java-lic-budget', {'LicBudget': source})['LicBudget'].split())
        self.assertTrue(360 <= old <= 400, old)  # The Fir failure: stopped with about 50 frames left.
        self.assertEqual(fits, -1)
        self.assertEqual(slower, -1)  # 1.5 times slower frames (8.1 s) still finish.
        self.assertTrue(0 <= hopeless < 449, hopeless)
        # A 210-frame sweep: 20 s frames (4180 s) fit the allocation and finish; 60 s frames can't and are stopped early.
        self.assertEqual(frames, 210)
        self.assertEqual((short_slower, short_20), (-1, -1))
        self.assertTrue(0 <= short_hopeless < frames - 1, short_hopeless)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_velocity_look_chooses_the_scene_and_axis_plane(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        marker = '  // Velocity sweep look:'
        helper = java[java.index(marker):java.index('  // End velocity look helpers')]
        # Names from the UC27 inventory: the front wing plane must never be taken for an axis plane.
        uc27 = ['Front Wing Flow Conditioning 1 Plane', 'X Normal Plane', 'Y Normal Plane', 'Z Normal Velocity PLane']
        main = ('List<String> uc27=List.of(%s);\n' % ','.join('"%s"' % name for name in uc27) +
                'List<List<String>> scenes=List.of(List.of("Wall Y+","Velocity Planes and Surface Pressure"),List.of("velocity_planes_and_surface_pressure"),'
                'List.of("velocity planes and surface pressure","Velocity Planes and Surface Pressure"),List.of("Wall Y+"),List.of(),'
                'List.of("velocity planes and surface pressure","VELOCITY_PLANES_AND_SURFACE_PRESSURE"));\n'
                'for(List<String> names:scenes)System.out.println(lookSceneIndex(names));\n'
                'for(int axis=0;axis<3;axis++)System.out.println(lookDisplayerIndex(uc27,axis));\n'
                'System.out.println(lookDisplayerIndex(List.of("Front Wing Flow Conditioning 1 Plane"),0));\n'
                'System.out.println(lookDisplayerIndex(List.of("Front Wing Flow Conditioning 1 Plane","Undertray Plane"),0));\n'
                'System.out.println(lookDisplayerIndex(List.of(),0));\n'
                'System.out.println(lookDisplayerIndex(List.of("X Normal Plane","X Normal Velocity Plane"),0));\n'
                'System.out.println(lookDisplayerIndex(List.of("Y Normal Plane","X Normal Plane"),0));\n'
                'for(double[] v:new double[][]{{.5,.5,.5},{0,.5,.5},{1,.5,.5},{.5,-.1,.5},{.5,.5,1.1},{Double.NaN,.5,.5},{.99,0,1}})System.out.println(lookLicUsable(v[0],v[1],v[2]));\n'
                # A lone plane of another purpose is not taken for the axis plane; a plainly renamed one is.
                'for(String lone:List.of("Front Wing Flow Conditioning 1 Plane","Undertray Diffuser Plane","Rear Wing Plane","Velocity X","X Plane"))System.out.println(lookDisplayerIndex(List.of(lone),0));\n')
        source = 'import java.util.*;\npublic class Look {\n' + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-look', {'Look': source})['Look'].splitlines()
        self.assertEqual(lines[:6], ['1', '0', '1', '-1', '-1', '-2'])
        self.assertEqual(lines[6:9], ['1', '2', '3'])
        self.assertEqual(lines[9:14], ['-1', '-1', '-1', '-1', '1'])
        self.assertEqual(lines[14:21], ['true', 'false', 'false', 'false', 'false', 'false', 'true'])
        self.assertEqual(lines[21:], ['-1', '-1', '-1', '0', '0'])

    # Cases shared by the Java range rule and the encoder's rederivation: (saved auto mode, saved SI endpoints, Air_Speed SI)
    # -> (min, max, source) or None. NaN marks an automatic or unreadable side.
    VELOCITY_RANGE_CASES = [
        ('NONE', [0, 2 * 110 / 3.6], [-110 / 3.6, 0, 0], (0, 2 * 110 / 3.6, 'saved')),     # 2 x Air_Speed typed as a fixed range at 110 kph
        ('MIN', [math.nan, 2 * 110 / 3.6], [-110 / 3.6, 0, 0], (0, 2 * 110 / 3.6, 'saved-max')),  # UC27 Fresh Start, job 6430019
        ('MIN', [math.nan, 2 * 110 / 3.6], None, (0, 2 * 110 / 3.6, 'saved-max')),          # its fixed max never needs Air_Speed
        ('NONE', [0, 25], [-50 / 3.6, 0, 0], (0, 25, 'saved')),                            # an old 50 kph sim saved at 0-25 keeps 0-25
        ('NONE', [0, 25], None, (0, 25, 'saved')),
        ('BOTH', [math.nan, math.nan], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),           # automatic: 0 to 2 x |Air_Speed|, whole m/s
        ('BOTH', [math.nan, math.nan], [-50 / 3.6, 0, 0], (0, 28, 'fallback')),            # 2 x 13.89 = 27.8 -> 28
        ('MAX', [5, math.nan], [-110 / 3.6, 0, 0], (5, 61, 'saved-min')),                  # fixed min kept, automatic max from Air_Speed
        (None, None, [-110 / 3.6, 0, 0], (0, 61, 'fallback')),                             # no saved displayer or another colouring
        ('NONE', [-5, 25], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),                       # a negative fixed min is never kept
        ('NONE', [5, math.inf], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),                  # an infinite fixed max discards the whole range
        ('NONE', [0, math.nan], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),                  # an unreadable fixed max likewise
        ('MIN', [math.nan, -3], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),
        ('MAX', [-1, math.nan], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),
        ('MAX', [70, math.nan], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),                  # a fixed min above the fallback max
        ('NONE', [25, 25], [-110 / 3.6, 0, 0], (0, 61, 'fallback')), ('NONE', [30, 5], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),
        ('unreadable', [math.nan, math.nan], [-110 / 3.6, 0, 0], (0, 61, 'fallback')),
        ('BOTH', [math.nan, math.nan], [0, 0, -30], (0, 60, 'fallback')),                  # direction does not matter
        ('BOTH', [math.nan, math.nan], None, None), ('NONE', [-5, 25], None, None), ('MAX', [5, math.nan], None, None),
    ]

    @staticmethod
    def java_double(value):
        return 'Double.NaN' if math.isnan(value) else ('Double.POSITIVE_INFINITY' if value == math.inf else repr(float(value)))

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_velocity_range_is_the_saved_fixed_range_else_twice_air_speed(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Velocity sweep look:'):java.index('  // End velocity look helpers')]
        lines = []
        for auto, saved, air, _ in self.VELOCITY_RANGE_CASES:
            fallback = 'Double.NaN' if air is None else 'velocityFallbackMax(new double[]{%s})' % ','.join(map(self.java_double, air))
            lines.append('{VelocityRange r=velocitySweepRange(%s,%s,%s);System.out.println(r==null?"null":r.min()+" "+r.max()+" "+r.source()+" | "+r.reason());}\n'
                         % ('null' if auto is None else '"%s"' % auto, '(double[])null' if saved is None else
                            'new double[]{%s}' % ','.join(map(self.java_double, saved)), fallback))
        lines += ['try{System.out.println(velocityFallbackMax(%s));}catch(IllegalStateException e){System.out.println("FAIL "+e.getMessage());}\n' % air
                  for air in ('(double[])null', 'new double[]{0,0,0}', 'new double[]{Double.NaN,0,0}', 'new double[]{1,2}')]
        source = 'import java.util.*;\npublic class RangeProbe {\n' + helper + '  public static void main(String[] args){\n' + ''.join(lines) + '  }\n}\n'
        out = run_java(self.root / 'java-velocity-range', {'RangeProbe': source})['RangeProbe'].splitlines()
        for line, (auto, saved, air, expected) in zip(out, self.VELOCITY_RANGE_CASES):
            with self.subTest(auto=auto, saved=saved, air=air):
                if expected is None:
                    self.assertEqual(line, 'null')
                    continue
                values, reason = line.split(' | ')
                low, high, source = values.split()
                self.assertEqual((float(low), float(high), source), (float(expected[0]), float(expected[1]), expected[2]))
                # Every range that is not wholly saved says why; a wholly saved one has nothing to explain.
                self.assertEqual(reason == 'null', source == 'saved', line)
        self.assertEqual(out[len(self.VELOCITY_RANGE_CASES)], 'FAIL Air_Speed must be a 3-component vector; found null')
        for line in out[len(self.VELOCITY_RANGE_CASES) + 1:len(self.VELOCITY_RANGE_CASES) + 3]:
            self.assertTrue(line.startswith('FAIL Air_Speed [') and line.endswith('m/s gives no positive velocity range'), line)
        self.assertEqual(out[-1], 'FAIL Air_Speed must be a 3-component vector; found [1.0, 2.0]')
        self.assertEqual(len(out), len(self.VELOCITY_RANGE_CASES) + 4)

    def test_encoder_rederives_the_velocity_range_by_the_macro_rule(self):
        package, _ = self.package('velocity-x')
        encoder = load_module(package / 'encode_video.py')
        factor = builder.VELOCITY_LOOK['range_fallback_air_speed_factor']
        for auto, saved, air, expected in self.VELOCITY_RANGE_CASES:
            with self.subTest(auto=auto, saved=saved, air=air):
                recorded = None if saved is None else [v if math.isfinite(v) else str(v) for v in saved]  # finiteOrText
                got = encoder._velocity_range(auto, recorded, encoder._velocity_fallback_max(air, factor))
                self.assertEqual(got, None if expected is None else ([float(expected[0]), float(expected[1])], expected[2]))

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_render_path_reads_fixed_endpoints_in_si_from_star_quantities(self):
        """The macro's own reading code against stand-in STAR classes: SI only, fixed sides only, never getRange()."""
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        rule = java[java.index('  // Velocity sweep look:'):java.index('  // End velocity look helpers')]
        glue = java[java.index('  // End velocity look helpers'):java.index('  // End saved velocity range')]
        stubs = {
            'star/common/ScalarPhysicalQuantity': 'package star.common;\npublic class ScalarPhysicalQuantity {\n'
            '  final double si,value;final String definition,units;final boolean unreadable;\n'
            '  public ScalarPhysicalQuantity(double si,double value,String definition,String units,boolean unreadable){this.si=si;this.value=value;this.definition=definition;this.units=units;this.unreadable=unreadable;}\n'
            '  public double getSIValue(){if(unreadable)throw new IllegalStateException("unreadable");return si;}\n'
            '  public double getValue(){return value;}\n  public String getDefinition(){return definition;}\n}\n',
            'star/vis/AutoRangeMode': 'package star.vis;\npublic enum AutoRangeMode {NONE,MIN,MAX,BOTH}\n',
            'star/vis/DisplayQuantity': 'package star.vis;\nimport star.common.ScalarPhysicalQuantity;\npublic class DisplayQuantity {\n'
            '  final AutoRangeMode auto;final ScalarPhysicalQuantity min,max;\n'
            '  public DisplayQuantity(AutoRangeMode auto,ScalarPhysicalQuantity min,ScalarPhysicalQuantity max){this.auto=auto;this.min=min;this.max=max;}\n'
            '  public AutoRangeMode getAutoRangeEnum(){return auto;}\n'
            # An automatic side is evaluated from the data when read: a reader that touches it gets a different number.
            '  public ScalarPhysicalQuantity getMinimumValue(){return min!=null?min:new ScalarPhysicalQuantity(0.37,0.37,"auto","m/s",false);}\n'
            '  public ScalarPhysicalQuantity getMaximumValue(){return max!=null?max:new ScalarPhysicalQuantity(73.9,73.9,"auto","m/s",false);}\n'
            '  public double[] getRange(){throw new UnsupportedOperationException("getRange evaluates automatic sides");}\n}\n'}
        main = ('double fb=velocityFallbackMax(new double[]{-110/3.6,0,0});\n'
                'ScalarPhysicalQuantity zero=new ScalarPhysicalQuantity(0,0,"0.0","m/s",false);\n'
                # A literal 220 typed in kph, and the team's expression, as the UC27 planes save them (min automatic).
                'DisplayQuantity literal=new DisplayQuantity(AutoRangeMode.MIN,null,new ScalarPhysicalQuantity(220/3.6,220,"220.0","kph",false));\n'
                'DisplayQuantity expression=new DisplayQuantity(AutoRangeMode.MIN,null,new ScalarPhysicalQuantity(2*110/3.6,2*110/3.6,"2*mag($${Air_Speed})","m/s",false));\n'
                'DisplayQuantity both=new DisplayQuantity(AutoRangeMode.NONE,zero,new ScalarPhysicalQuantity(220/3.6,220,"220.0","kph",false));\n'
                'DisplayQuantity old=new DisplayQuantity(AutoRangeMode.NONE,zero,new ScalarPhysicalQuantity(25,25,"25.0","m/s",false));\n'
                # A fixed min that cannot be read discards the range; an unreadable automatic side is never read at all.
                'DisplayQuantity badMin=new DisplayQuantity(AutoRangeMode.NONE,new ScalarPhysicalQuantity(0,0,"x","m/s",true),new ScalarPhysicalQuantity(25,25,"25.0","m/s",false));\n'
                'DisplayQuantity badAuto=new DisplayQuantity(AutoRangeMode.MIN,new ScalarPhysicalQuantity(0,0,"x","m/s",true),new ScalarPhysicalQuantity(25,25,"25.0","m/s",false));\n'
                'DisplayQuantity automatic=new DisplayQuantity(AutoRangeMode.BOTH,null,null);\n'
                'for(DisplayQuantity q:List.of(literal,expression,both,old,badMin,badAuto,automatic)){VelocityRange r=savedVelocityRange(q,fb);System.out.println(r.min()+" "+r.max()+" "+r.source());}\n'
                # Air_Speed not finite, or missing: a saved fixed 0-25 still renders, the speed recorded as null with its reason
                # (the record must serialise: json() refuses NaN); a range that needs the fallback max fails with a clear message.
                'VelocityAir nan=velocityAir(()->new double[]{Double.NaN,0,0});\n'
                'VelocityAir missing=velocityAir(()->{throw new IllegalStateException("Global parameter Air_Speed is missing");});\n'
                'for(VelocityAir air:List.of(nan,missing)){VelocityRange r=savedVelocityRange(old,air.fallbackMax());System.out.println(json(velocityRangeFields(r,"vector magnitude",air)));}\n'
                'DisplayQuantity autoMax=new DisplayQuantity(AutoRangeMode.MAX,zero,null);\n'
                'for(DisplayQuantity q:java.util.Arrays.asList(automatic,autoMax,null)){VelocityRange r=q==null?velocitySweepRange(null,null,nan.fallbackMax()):savedVelocityRange(q,nan.fallbackMax());'
                'System.out.println(r==null?velocityRangeFailure("vector magnitude",nan):"rendered "+r.source());}\n'
                'System.out.println(savedVelocityRange(literal,nan.fallbackMax()).source());\n')
        pieces = [re.search(r'  private static Map<String,Object> map\(.*\n', java).group(0), re.search(r'  private static Object finiteOrText\(.*\n', java).group(0),
                  java[java.index('  private static String json('):java.index('  private Object named(')]]
        source = ('import java.util.*;\nimport star.common.*;\nimport star.vis.*;\npublic class RenderPath {\n' + ''.join(pieces) + rule + glue +
                  '  public static void main(String[] args){\n' + main + '  }\n}\n')
        root = self.root / 'java-render-path'
        for name, body in stubs.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / (name + '.java')).write_text(body)
        root.mkdir(exist_ok=True)
        (root / 'RenderPath.java').write_text(source)
        subprocess.run(['javac', '-d', str(root)] + [str(root / (n + '.java')) for n in list(stubs) + ['RenderPath']], check=True, capture_output=True)
        out = subprocess.run(['java', '-cp', str(root), 'RenderPath'], check=True, capture_output=True, text=True).stdout.splitlines()
        si = 2 * 110 / 3.6  # 61.111... m/s, whichever way the limit was typed
        got = [(float(a), float(b), c) for a, b, c in (line.split() for line in out[:7])]
        self.assertEqual(got, [(0, si, 'saved-max'), (0, si, 'saved-max'), (0, si, 'saved'), (0, 25, 'saved'),
                               (0, 61, 'fallback'), (0, 25, 'saved-max'), (0, 61, 'fallback')])
        for line, problem in zip(out[7:9], ('Air_Speed [NaN, 0.0, 0.0] m/s gives no positive velocity range', 'Global parameter Air_Speed is missing')):
            record = json.loads(line)
            self.assertEqual((record['range'], record['range_source'], record['air_speed_si_m_s'], record['air_speed_problem'], record['fallback_max_m_s']),
                             ([0.0, 25.0], 'saved', None, problem, 'NaN'))
        failure = ('No velocity range: the saved range (vector magnitude) needs the 2.0 x |Air_Speed| fallback, which is unusable: '
                   'Air_Speed [NaN, 0.0, 0.0] m/s gives no positive velocity range')
        self.assertEqual(out[9:12], [failure] * 3)  # automatic max, BOTH and no saved range all need the fallback max
        self.assertEqual(out[12:], ['saved-max'])  # an automatic min takes 0, not the fallback: no speed needed

    def test_velocity_render_path_applies_the_chosen_range_unchanged(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('private static VelocityLook velocityLook('):java.index('return new VelocityLook(look,table,source==null?null:savedLevels);')]
        # The colouring quantity: the vector (VECTOR) or the colouring scalar when it is the built-in Velocity magnitude (SCALAR).
        self.assertIn('if(savedColouring==VectorColorMode.VECTOR){savedColour=candidate.getVectorDisplayQuantity();', helper)
        self.assertIn('else if(savedColouring==VectorColorMode.SCALAR&&magnitude.equals(candidate.getColoringScalar().getFieldFunction())){savedColour=candidate.getColoringScalar();', helper)
        self.assertIn('VelocityAir air=velocityAir(()->airSpeedSi(sim,units));', helper)
        self.assertIn('VelocityRange chosen=savedColour==null?velocitySweepRange(null,null,air.fallbackMax()):savedVelocityRange(savedColour,air.fallbackMax());', helper)
        self.assertIn('if(chosen==null)throw lookFailure(out,target,look,velocityRangeFailure(savedRangeQuantity,air));', helper)
        self.assertNotIn('savedRange(', helper)  # the paired getter would evaluate automatic sides
        # The chosen range goes to the plane, the colouring, the record and the legend unchanged: one assignment, no literal.
        self.assertEqual(len(re.findall(r'\brange=(?!")', helper)), 1)
        self.assertIn('double[] range={chosen.min(),chosen.max()};', helper)
        for text in ('vector.setRange(range);', 'colour.setRange(range);', 'look.putAll(velocityRangeFields(chosen,savedRangeQuantity,air));', 'legendLabels=velocityLegendLabels(range[0],range[1]);'):
            self.assertEqual(helper.count(text), 1, text)
        self.assertIn('return map("range",new double[]{chosen.min(),chosen.max()},"range_source",chosen.source(),', java)
        order = [helper.index(text) for text in ('VelocityRange chosen=', 'vector.setRange(range);', 'lic.setColorMode(VectorColorMode.SCALAR);',
                                                 'colour.setRange(range);', 'look.putAll(velocityRangeFields(')]
        self.assertEqual(order, sorted(order))
        sweep = java[java.index('private void export()'):]
        call = sweep[sweep.index('look=velocityLook(sim,target,lic,velocityRoot,field,units,out);'):sweep.index('pressureConfig+=",\\"velocity_look\\":"+json(look.record());')]
        self.assertIn('double[] velocityRange=(double[])look.record().get("range");rangeMin=velocityRange[0];rangeMax=velocityRange[1];', call)
        self.assertIn('labelWidth=sweepLabelWidth(texts);', call)
        velocity_code = helper + call + java[java.index('  // Velocity sweep look:'):java.index('  // End saved velocity range')]
        code = re.sub(r'//[^\n]*', '', velocity_code)  # comments may quote 0-25 as an example
        self.assertIsNone(re.search(r'\b25\b', code), 'a 25 m/s literal is back in the velocity range path')

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_velocity_legend_labels_are_distinct_and_round_when_the_range_allows(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Velocity sweep look:'):java.index('  // End velocity look helpers')]
        ranges = [(0, 2 * 110 / 3.6), (0, 25), (0, 28), (0, 61), (0, 1), (0, 3), (5, 20), (0, 0.5), (0, 0.001), (0, 13.9), (2.5, 61.1)]
        main = ''.join('{VelocityLegend l=velocityLegendLabels(%r,%r);System.out.println(l.labels()+" "+l.format()+" "+String.join(",",l.texts()));}\n' % r for r in ranges)
        # Many awkward ranges: the labels must always be distinct.
        main += ('int bad=0;for(int i=1;i<4000;i++){double hi=i*0.0173;double lo=(i%7)*0.003;VelocityLegend l=velocityLegendLabels(lo,lo+hi);'
                 'if(new HashSet<>(l.texts()).size()!=l.labels())bad++;}System.out.println("duplicates "+bad);\n'
                 'try{velocityLegendLabels(0,1e-9);System.out.println("accepted");}catch(IllegalStateException e){System.out.println("FAIL "+e.getMessage());}\n')
        source = 'import java.util.*;\npublic class Legend {\n' + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        out = run_java(self.root / 'java-legend', {'Legend': source})['Legend'].splitlines()
        self.assertEqual(out[:len(ranges)], [
            '6 %.0f 0,12,24,37,49,61',          # no round step divides 0-61.1: six labels, the limits rounded
            '6 %.0f 0,5,10,15,20,25', '5 %.0f 0,7,14,21,28', '6 %.0f 0,12,24,37,49,61',
            '6 %.1f 0.0,0.2,0.4,0.6,0.8,1.0',   # was 0, 0, 0, 1, 1, 1
            '4 %.0f 0,1,2,3', '6 %.0f 5,8,11,14,17,20', '6 %.1f 0.0,0.1,0.2,0.3,0.4,0.5',
            '6 %.4f 0.0000,0.0002,0.0004,0.0006,0.0008,0.0010', '6 %.0f 0,3,6,8,11,14', '6 %.0f 3,14,26,38,49,61'])
        self.assertEqual(out[len(ranges)], 'duplicates 0')
        self.assertTrue(out[-1].startswith('FAIL Velocity range 0.0 to 1.0E-9 m/s is too narrow'), out[-1])

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_full_domain_legend_check_uses_the_label_width(self):
        package, _ = self.package('streamline-stills')
        java = (package / 'ExportResultSweep4K.java').read_text()
        main = ('double[] section={.20,.60,.30,.80};\n'
                'System.out.println(sweepLabelWidth(List.of("0","12","61"))+" "+sweepLabelWidth(List.of("0.0000","0.0010")));\n'
                'System.out.println(sweepFullLayoutProblem(.62,section)+" | "+sweepFullLayoutProblem(.62,section,sweepLabelWidth(List.of("0","61"))));\n'
                'System.out.println(sweepFullLayoutProblem(.62,section,sweepLabelWidth(List.of("1234567890".repeat(8)))));\n'
                'System.out.println(json(Arrays.asList(sweepLegendBoxes(.62,.07))));\n')
        out = run_java(self.root / 'java-label-width', {'Width': stills_helpers(java, 'Width', main)})['Width'].splitlines()
        narrow, wide = map(float, out[0].split())
        self.assertEqual(narrow, .04)                      # short labels keep the historical width
        self.assertAlmostEqual(wide, 8 * .0052)            # "> 0.0010": the text plus STAR's end mark
        self.assertEqual(out[1], 'null | null')
        self.assertTrue(out[2].startswith('Sweep legend leaves the image'), out[2])
        self.assertAlmostEqual(json.loads(out[3])[0][1], .62 + .025 + .07)
        sweep = java[java.index('private void export()'):]
        self.assertIn('String legendProblem=fullDomain?sweepFullLayoutProblem(legendX,sectionFrame,labelWidth):null;', sweep)
        self.assertIn('"boxes_x0_x1_y0_y1",Arrays.asList(sweepLegendBoxes(legendX,labelWidth)),', sweep)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_saved_plane_contract_accepts_known_x_names_only(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Accepted saved-plane names per axis'):java.index('  // End saved plane contract')]
        cases = [  # (target, inputs, plane section, name, laboratory, normal, expected outcome)
            ('pressure-x', 1, True, 'X Normal Velocity Plane', True, '1,0,0', 'ok'),
            ('pressure-x', 1, True, 'X Normal Plane', True, '-1,0,0', 'ok'),
            ('velocity-x', 1, True, 'X Normal Plane', True, '1,0,0', 'ok'),
            ('vorticity-x', 1, True, 'X Normal Plane', True, '2,0,0', 'ok'),
            ('pressure-x', 1, True, 'x normal plane', True, '1,0,0', 'name'),
            ('velocity-x', 1, True, 'X Normal Plane 2', True, '1,0,0', 'name'),
            ('vorticity-x', 1, True, 'Front Wing Flow Conditioning 1 Plane', True, '1,0,0', 'name'),
            ('pressure-x', 1, True, None, True, '1,0,0', 'name'),
            ('pressure-x', 1, True, 'Y Normal Plane', True, '0,1,0', 'name'),
            ('pressure-x', 1, True, 'X Normal Plane', True, '0,1,0', 'normal'),
            ('velocity-x', 1, True, 'X Normal Plane', True, '0.7071,0.7071,0', 'normal'),
            ('vorticity-x', 1, True, 'X Normal Plane', True, '0,0,0', 'normal'),
            ('pressure-x', 1, True, 'X Normal Plane', True, 'Double.NaN,0,0', 'nonfinite'),
            ('pressure-x', 1, True, 'X Normal Plane', False, '1,0,0', 'frame'),
            ('pressure-x', 2, True, 'X Normal Plane', True, '1,0,0', 'one-plane'),
            ('velocity-x', 1, False, 'X Normal Plane', True, '1,0,0', 'one-plane'),
            # Y and Z are unchanged: one exact name each.
            ('pressure-y', 1, True, 'Y Normal Plane', True, '0,1,0', 'ok'),
            ('velocity-z', 1, True, 'Z Normal Plane', True, '0,0,1', 'ok'),
            ('pressure-y', 1, True, 'X Normal Plane', True, '0,1,0', 'name'),
            ('velocity-z', 1, True, 'Z Normal Velocity PLane', True, '0,0,1', 'name'),
        ]
        main = ''
        for target, count, section, name, lab, normal, _ in cases:
            literal = 'null' if name is None else '"%s"' % name
            main += ('System.out.println(String.valueOf(savedPlaneProblem(target("%s"),%d,%s,%s,%s,new double[]{%s})));\n'
                     % (target, count, str(section).lower(), literal, str(lab).lower(), normal))
        ids = ['pressure-x', 'pressure-y', 'pressure-z', 'velocity-x', 'velocity-y', 'velocity-z', 'vorticity-x']
        main += ''.join('System.out.println(String.join("|",target("%s").inputs()));\n' % sweep for sweep in ids)
        source = 'import java.util.*;\npublic class Plane {\n' + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-plane', {'Plane': source})['Plane'].splitlines()
        self.assertEqual(len(lines), len(cases) + len(ids))
        prefixes = {'ok': 'null', 'name': 'Saved input name differs from target contract', 'normal': 'Saved plane normal differs from declared axis',
                    'nonfinite': 'Nonfinite coordinate', 'frame': 'Saved input frame differs from target contract',
                    'one-plane': 'Saved input must be one plane'}
        for case, line in zip(cases, lines):
            with self.subTest(case=case):
                self.assertTrue(line.startswith(prefixes[case[-1]]), line)
        # The macro's names are the contract's names, so the encoder accepts exactly what the render accepts.
        for sweep, line in zip(ids, lines[len(cases):]):
            contract = json.loads((builder.TEMPLATES / 'contracts' / (sweep + '.json')).read_text())
            self.assertEqual(line.split('|'), contract.get('saved_input_names', [contract['saved_input']]), sweep)
            self.assertEqual(line.split('|')[0], contract['saved_input'], sweep)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_effective_fill_check_defers_before_print_and_fails_after_first_frame(self):
        package, _ = self.package('pressure-x')
        java = (package / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // Effective sweep contour style (#167).'):java.index('  // End effective contour style helper')]
        # STAR 20.04 values: UNKNOWN -2, MIXED -1, CELL_FILLED (Filled) 0, NODE_FILLED (Smooth Filled) 1.
        cases = [(1, 'false'), (-2, 'false'), (0, 'false'), (-1, 'false'), (1, 'true'), (-2, 'true'), (0, 'true'), (-1, 'true')]
        main = ''.join('try{System.out.println(smoothFilledConfirmed(%d,"V%d",1,%s));}'
                       'catch(IllegalStateException e){System.out.println(e.getMessage());}\n' % (value, value, after) for value, after in cases)
        source = 'public class Fill {\n' + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-fill', {'Fill': source})['Fill'].splitlines()
        prefix = 'Sweep effective contour style must be Smooth Filled; STAR reports '
        # Before the first print only Smooth Filled confirms; anything else (stale Filled, UNKNOWN, MIXED) defers.
        self.assertEqual(lines, ['true', 'false', 'false', 'false', 'true',
                                 prefix + 'V-2 after the first frame', prefix + 'V0 after the first frame', prefix + 'V-1 after the first frame'])

    def test_deadline_uses_allocation_end_with_verification_margin_and_fallback(self):
        package, _ = self.package('velocity-y')
        resources = load_module(package / 'resource_usage.py')
        with patch.dict(sys.modules, {'resource_usage': resources}):
            runner = load_module(package / 'run_render.py')
        with patch.object(runner.time, 'monotonic', return_value=91), patch.object(runner.time, 'time', return_value=1091):
            with patch.dict(os.environ, {'SLURM_JOB_END_TIME': '2380'}):
                self.assertEqual(runner.runner_deadline(), 1230)
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(runner.runner_deadline(), 91 + 90 * 60 - 60)
            with patch.dict(os.environ, {'SLURM_JOB_END_TIME': '1200', 'LM_PROJECT': 'fixture',
                                        'CDLMD_LICENSE_FILE': 'fixture', 'AERO_RENDER_OUTPUT': str(package)}), \
                    patch.object(runner, 'ResourceUsage') as sampler, patch.object(runner.subprocess, 'Popen') as child:
                sampler.return_value.sample.return_value = dict(available=True, current_bytes=1, sampled_peak_bytes=1,
                                                                working_bytes=1, sampled_peak_working_bytes=1)
                with self.assertRaisesRegex(SystemExit, 'Insufficient allocation time'):
                    runner.run(['never-start'])
                child.assert_not_called()

    def test_every_sweep_video_is_seven_seconds_spanning_the_full_extent(self):
        # the team: every slice-sweep video is 7 s at 30 fps (210 frames), with the same start, end and direction as before.
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        encoder = (builder.TEMPLATES / 'encode_video.py').read_text()
        self.assertIn('double coordinate=start+(end-start)*i/(FRAMES-1);', java)
        self.assertIn('double start=upper[axis],end=lower[axis]', java)
        self.assertIn('coordinate = config["coordinate_start_m"] + (config["coordinate_end_m"]-config["coordinate_start_m"]) * index/(FRAME_COUNT-1)', encoder)
        self.assertEqual(set(builder.SWEEPS), {'velocity-x', 'velocity-y', 'velocity-z', 'pressure-x', 'pressure-y', 'pressure-z', 'vorticity-x'})
        start, end = 1.234567, -2.345678  # upper and lower coordinate along the axis
        for target in builder.SWEEPS:
            with self.subTest(target=target):
                contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_bytes())
                self.assertEqual((contract['frames'], contract['fps'], contract['seconds']), (210, 30, 7))
                self.assertEqual((contract['width'], contract['height']), (3840, 2160))
                self.assertEqual(contract['sweep_direction'], 'upper coordinate to lower coordinate')
                self.assertEqual(contract['sweep_basis'], 'new linear physical-extent convention; not saved animation replay')
                package, plan = self.package(target)
                frames = int(re.search(r'FRAMES=(\d+),', (package / 'ExportResultSweep4K.java').read_text()).group(1))
                self.assertEqual((frames, plan['encoder']['frames'], load_module(package / 'encode_video.py').FRAME_COUNT), (210, 210, 210))
                self.assertEqual(json.loads((package / 'manifest.json').read_text())['preview_indices'], [0, 52, 105, 157, 209])
                position = lambda i, count: start + (end - start) * i / (count - 1)
                # Frame 0 and the last frame (209) sit exactly where frame 0 and frame 449 of the 15 s video did.
                for first_or_last, old in ((0, 0), (frames - 1, 449)):
                    self.assertAlmostEqual(position(first_or_last, frames), start if first_or_last == 0 else end, places=12)
                    self.assertAlmostEqual(position(first_or_last, frames), position(old, 450), places=12)

    def test_per_contract_frames_reach_macro_encoder_plan_and_preview(self):
        for target, frames in [('velocity-x', 210), ('velocity-y', 210), ('velocity-z', 210)]:
            package, plan = self.package(target)
            manifest = json.loads((package / 'manifest.json').read_text())
            contract = json.loads((package / 'contracts' / (target + '.json')).read_text())
            self.assertEqual(contract['frames'], frames)
            self.assertEqual(plan['encoder']['frames'], frames)
            self.assertEqual(manifest['preview_indices'], [0, frames//4, frames//2, 3*frames//4, frames-1])
            self.assertIn(f'FRAMES={frames},', (package / 'ExportResultSweep4K.java').read_text())
            self.assertEqual(load_module(package / 'encode_video.py').FRAME_COUNT, frames)
        templates = self.root / 'templates'
        shutil.copytree(builder.TEMPLATES, templates)
        path = templates / 'contracts/velocity-y.json'
        contract = json.loads(path.read_text()); contract['frames'] = 240
        path.write_text(json.dumps(contract), encoding='utf-8', newline='\n')
        with patch.object(builder, 'TEMPLATES', templates):
            package = self.root / 'custom-frames'
            plan = builder.prepare(SOURCE, 'velocity-y', package)
        self.assertEqual(plan['encoder']['frames'], 240)
        self.assertEqual(load_module(package / 'encode_video.py').FRAME_COUNT, 240)
        self.assertIn('FRAMES=240,', (package / 'ExportResultSweep4K.java').read_text())

    def test_stills_initialize_each_part_and_frame_only_padded_car(self):
        package, _ = self.package('streamline-stills')
        contract = json.loads((package / 'contracts/streamline-stills.json').read_text())
        self.assertEqual(contract['preview_parts'], 2)
        java = (package / 'ExportResultSweep4K.java').read_text()
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        loop = stills[stills.index('for(int i=0;i<count;i++)'):]
        self.assertLess(loop.index('line.getInputParts().setObjects(stream)'), loop.index('scene.initializeAndWait();'))
        self.assertLess(loop.index('scene.initializeAndWait();'), loop.index('scene.printAndWait('))
        self.assertNotIn('if(i==0)', loop)
        self.assertNotIn('computeBoundsForParts', loop)
        self.assertNotIn('viewParts.add(stream)', stills)
        # Stills pad their own box (symmetric in X); the sweep crop keeps +.50 ahead of the nose.
        self.assertIn('cropLower[a]=bounds.getLower(a)-STILLS_PAD_LOWER[a];cropUpper[a]=bounds.getUpper(a)+STILLS_PAD_UPPER[a];', stills)
        self.assertNotIn('+.50', stills)
        self.assertIn('upper=new double[]{bounds.getUpper(0)+.50,bounds.getUpper(1)+.15,bounds.getUpper(2)+.20};', java[java.index('private void export()'):])
        self.assertIn('"crop_lower_xyz_m",cropLower,"crop_upper_xyz_m",cropUpper', loop)
        # Each view gets its own fitted camera; the old one-size diagonal fit is gone.
        self.assertNotIn('radius/.70', java)
        self.assertIn('double[] carLower={bounds.getLower(0),bounds.getLower(1),bounds.getLower(2)},carUpper={bounds.getUpper(0),bounds.getUpper(1),bounds.getUpper(2)};', stills)
        self.assertIn('cameras.add(stillsCamera(views[v],carLower,carUpper,cropLower,cropUpper,directions[v],ups[v],radius*4))', stills)
        self.assertLess(stills.index('cameras.add(stillsCamera('), stills.index('byte[] configBytes=json(config)'))
        self.assertIn('"downstream_xyz",STILLS_DOWNSTREAM,"stills_pad_lower_m",STILLS_PAD_LOWER,"stills_pad_upper_m",STILLS_PAD_UPPER,"view_cameras",cameras,', stills)
        self.assertIn('Map<String,Object> camera=cameras.get(v)', loop)
        self.assertIn('new DoubleVector(focal),new DoubleVector(eye),new DoubleVector(ups[v]),scale,1,30.0', loop)
        self.assertIn('"camera_focal",focal,"camera_eye",eye,"camera_up",ups[v],"parallel_scale",scale', loop)

    def test_stills_framing_constants_match_contract_and_sweep_camera_is_unchanged(self):
        package, _ = self.package('streamline-stills')
        framing = json.loads((package / 'contracts/streamline-stills.json').read_text())['camera_framing']
        self.assertEqual(framing, builder.STILLS_FRAMING)
        java = (package / 'ExportResultSweep4K.java').read_text()
        constants = java[java.index('private static final double[] STILLS_DOWNSTREAM'):java.index('private static double dot(')]
        values = dict(re.findall(r'STILLS_(\w+)=([-.\d]+)', constants))
        self.assertEqual(float(values['CAR_WIDTH_FILL']), framing['car_width_fill'])
        self.assertEqual(float(values['CAR_HEIGHT_FILL']), framing['car_height_fill'])
        self.assertEqual([float(values['LEFT']), float(values['RIGHT'])], framing['frame_x'])
        self.assertEqual([float(values['BOTTOM']), float(values['TOP'])], framing['frame_y'])
        self.assertIn('STILLS_DOWNSTREAM={-1,0,0}', constants)
        pads = {name: [float(x) for x in body.split(',')] for name, body in re.findall(r'STILLS_(PAD_\w+)=\{([-.\d,]+)\}', constants)}
        self.assertEqual(pads, {'PAD_LOWER': framing['pad_lower_m'], 'PAD_UPPER': framing['pad_upper_m']})
        self.assertEqual(framing['pad_lower_m'][0], framing['pad_upper_m'][0])
        self.assertEqual(framing['downstream_xyz'], [-1, 0, 0])
        self.assertLess(framing['frame_x'][1], framing['legend_x'])
        legends = json.loads((package / 'contracts/streamline-stills.json').read_text())['legends']
        self.assertEqual(legends['x'], framing['legend_x'])
        self.assertIn('setPositionCoordinate(new DoubleVector(new double[]{STILLS_LEGEND_X,STILLS_PRESSURE_LEGEND_Y}))', java)
        self.assertIn('speedLegend.setPositionCoordinate(new DoubleVector(new double[]{STILLS_LEGEND_X,velocityLegendY}))', java)
        self.assertIn('double velocityLegendY=stillsVelocityLegendY(pressureTitle);', java)
        self.assertIn('private static double stillsVelocityLegendY(String pressureTitle){return pressureTitle==null?STILLS_SINGLE_LEGEND_Y:STILLS_VELOCITY_LEGEND_Y;}', java)
        # The velocity/pressure sweep camera keeps its approved r3 layout.
        sweep = java[java.index('private void export()'):]
        self.assertIn('double scale=.5*Math.max((upper[v]-lower[v])/.74,(upper[u]-lower[u])/(WIDTH/(double)HEIGHT*.72));', sweep)
        self.assertIn('focal[u]+=scale*(WIDTH/(double)HEIGHT)*.12;focal[v]-=scale*.10;', sweep)
        self.assertNotIn('stillsCamera', sweep)

    def test_stills_framing_fills_frame_with_car_and_leaves_wake_side_free_for_uc27(self):
        # The invented car bounds, padded as in the macro.
        car_lower, car_upper = UC27_CAR
        lower, upper = pad(car_lower, car_upper)
        self.assertAlmostEqual(car_lower[0] - lower[0], upper[0] - car_upper[0])
        cameras = {view: stills_camera(car_lower, car_upper, lower, upper, direction, up) for view, direction, up in STILLS_VIEWS}
        # (binding, car fill w/h, padded box fill w/h, box centre x/y, parallel scale, car x span)
        expected = {'plus-x': ('car_height', 0.2169, 0.65, 0.3099, 0.8153, 0.5, 0.5, 0.9077, 0.3916, 0.6084),
                    'minus-y': ('car_width', 0.58, 0.4239, 0.6406, 0.5317, 0.4997, 0.5, 1.3917, 0.2097, 0.7897),
                    'plus-z': ('car_width', 0.58, 0.2515, 0.6406, 0.3593, 0.4997, 0.5, 1.3917, 0.2097, 0.7897),
                    'isometric': ('car_height', 0.3813, 0.65, 0.4453, 0.7815, 0.5973, 0.4508, 1.8622, 0.4067, 0.788)}
        for view, (binding, *numbers) in expected.items():
            camera = cameras[view]
            self.assertEqual(camera['fit_binding'], binding, view)
            car_x = [camera['car_center_frame'][0] + sign * camera['car_fill'][0] / 2 for sign in (-1, 1)]
            for actual, wanted in zip((*camera['car_fill'], *camera['box_fill'], *camera['box_center_frame'], camera['parallel_scale'], *car_x), numbers):
                self.assertAlmostEqual(actual, wanted, places=3, msg=view)
            self.assertLessEqual(max(camera['car_fill'][0] - 0.58, camera['car_fill'][1] - 0.65), 1e-12)
            (cx, cy), (w, h) = camera['box_center_frame'], camera['box_fill']
            self.assertLessEqual(cx + w / 2, 0.82 + 1e-12)
            self.assertGreaterEqual(cx - w / 2, 0.04 - 1e-12)
            self.assertGreaterEqual(cy - h / 2, 0.06 - 1e-12)
            self.assertLessEqual(cy + h / 2, 0.94 + 1e-12)
        # Side and top views: the nose sits by the legend-clear edge and the free space is on the wake side.
        for view in ('minus-y', 'plus-z'):
            camera = cameras[view]
            nose = camera['car_center_frame'][0] + camera['car_fill'][0] / 2
            self.assertLess(0.82 - nose, 0.05, view)
            self.assertGreater(nose - camera['car_fill'][0] - 0.04, 5 * (0.82 - nose), view)
        # The old diagonal fit used one scale for every view; each new one is tighter.
        old = math.dist(lower, upper) / 2 / 0.70
        self.assertTrue(all(camera['parallel_scale'] < old for camera in cameras.values()))
        # Downstream (-X) is screen-left in minus-y/plus-z, up-left in isometric, into the screen in plus-x.
        self.assertEqual(cameras['minus-y']['screen_right'], [1, 0, 0])
        self.assertEqual(cameras['plus-z']['screen_right'], [1, 0, 0])
        self.assertEqual(cameras['plus-x']['screen_right'], [0, 1, 0])
        # Projecting the box centre through the camera reproduces its placement in the frame.
        for camera in cameras.values():
            centre = [(a + b) / 2 for a, b in zip(lower, upper)]
            offset = [c - f for c, f in zip(centre, camera['focal'])]
            x = 0.5 + dot(offset, camera['screen_right']) / (2 * camera['parallel_scale'] * ASPECT)
            y = 0.5 + dot(offset, camera['screen_up']) / (2 * camera['parallel_scale'])
            self.assertAlmostEqual(x, camera['box_center_frame'][0])
            self.assertAlmostEqual(y, camera['box_center_frame'][1])

    def test_stills_framing_zooms_out_when_the_padded_box_would_not_fit(self):
        car_lower, car_upper = UC27_CAR
        lower, upper = [a - 1.0 for a in car_lower], [b + 1.0 for b in car_upper]
        for view, direction, up in STILLS_VIEWS:
            camera = stills_camera(car_lower, car_upper, lower, upper, direction, up)
            self.assertIn(camera['fit_binding'], ('box_width', 'box_height'), view)
            self.assertLess(max(camera['car_fill'][0] / 0.58, camera['car_fill'][1] / 0.65), 1, view)
            (cx, cy), (w, h) = camera['box_center_frame'], camera['box_fill']
            self.assertTrue(cx - w / 2 >= 0.04 - 1e-12 and cx + w / 2 <= 0.82 + 1e-12, view)
            self.assertTrue(cy - h / 2 >= 0.06 - 1e-12 and cy + h / 2 <= 0.94 + 1e-12, view)
            # The binding side touches the frame: nothing more can be gained.
            edges = [cx - w / 2 - 0.04, 0.82 - cx - w / 2] if camera['fit_binding'] == 'box_width' else [cy - h / 2 - 0.06, 0.94 - cy - h / 2]
            self.assertAlmostEqual(min(edges), 0, view)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_stills_camera_matches_python_reference(self):
        package, _ = self.package('streamline-stills')
        java = (package / 'ExportResultSweep4K.java').read_text()
        car_lower, car_upper = [-1.95, -0.72, 0.0], [0.92, 0.0, 1.18]
        # The macro's padding (car fit binds) and a generous one (padded box binds).
        boxes = [pad(car_lower, car_upper), ([a - 1.0 for a in car_lower], [b + 1.0 for b in car_upper])]
        cases = [(view, direction, up, lower, upper) for lower, upper in boxes for view, direction, up in STILLS_VIEWS]
        vector = lambda values: 'new double[]{%s}' % ','.join(map(str, values))
        calls = ''.join('System.out.println(json(stillsCamera("%s",%s,%s,%s,%s,%s,%s,10)));\n'
                        % (view, vector(car_lower), vector(car_upper), vector(lower), vector(upper), vector(direction), vector(up))
                        for view, direction, up, lower, upper in cases)
        output = run_java(self.root / 'java', {'Check': stills_helpers(java, 'Check', calls)})['Check']
        self.assertEqual(len(output.splitlines()), len(cases))
        bindings = set()
        for line, (view, direction, up, lower, upper) in zip(output.splitlines(), cases):
            actual, expected = json.loads(line), stills_camera(car_lower, car_upper, lower, upper, direction, up)
            self.assertEqual(actual['view'], view)
            self.assertEqual(actual['fit_binding'], expected['fit_binding'], view)
            bindings.add(actual['fit_binding'])
            for key, ours in (('parallel_scale', 'parallel_scale'), ('camera_focal', 'focal'), ('car_fill', 'car_fill'),
                              ('car_center_frame', 'car_center_frame'), ('box_fill', 'box_fill'),
                              ('box_center_frame', 'box_center_frame'), ('screen_right_xyz', 'screen_right')):
                java_values, python_values = actual[key], expected[ours]
                if key == 'parallel_scale':
                    java_values, python_values = [java_values], [python_values]
                self.assertEqual(len(java_values), len(python_values))
                for a, b in zip(java_values, python_values):
                    self.assertAlmostEqual(a, b, places=9, msg=(view, key))
        self.assertTrue({'car_width', 'car_height'} & bindings and {'box_width', 'box_height'} & bindings)

    def test_stills_colour_streamlines_by_fixed_velocity_magnitude_from_air_speed(self):
        for target, policy in (('streamline-stills', builder.STILLS_COLOURING), ('streamline-stills-velocity', builder.STILLS_VELOCITY_COLOURING)):
            package, _ = self.package(target)
            colouring = json.loads((package / f'contracts/{target}.json').read_text())['streamline_colouring']
            self.assertEqual(colouring, policy, target)
            self.assertEqual((colouring['mode'], colouring['range_lower_factor'], colouring['range_upper_factor'], colouring['colour_space']),
                             ('SCALAR', 0.35, 1.45, 'RGB'))
        java = (package / 'ExportResultSweep4K.java').read_text()
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        self.assertNotIn('StreamColorMode.CONSTANT', java)
        self.assertNotIn('line.setDisplayerColor', stills)
        self.assertNotIn('setDataName(', stills)  # STAR 20.04 ignores it; titles are recorded as rendered
        for expected in ('Units speedUnits=(Units)sim.getUnitsManager().getObject("m/s");FieldFunction speed=velocityMagnitude(sim,speedUnits);',
                         'FieldFunction velocityRoot=((VectorMagnitudeFieldFunction)speed).getRootFunction();',
                         'for(StreamPart stream:streams)if(!velocityRoot.equals(stream.getFieldFunction()))throw',
                         'double[] airSi=airSpeedSi(sim,speedUnits),velocity=stillsVelocityRange(airSi);int velocityLabels=stillsVelocityLabels(velocity[1],velocity[2]);',
                         'String colourmapName=stillsColourmap(stillsId);', 'double[] colourValues=stillsVelocityColorValues(stillsId),alphaValues={0,1,1,1};',
                         'velocityMap=luts.createLookupTable();velocityMap.setPresentationName(colourmapName);',
                         'velocityMap.setColorMap(new ColorMap(new DoubleVector(colourValues),new DoubleVector(alphaValues),LookupTable.RGB));',
                         '!velocityMap.equals(luts.getObject(colourmapName))', 'readBack.getColorSpace()!=LookupTable.RGB',
                         '!near(readBack.getColorValues().toDoubleArray(),colourValues)', '!near(readBack.getAlphaValues().toDoubleArray(),alphaValues))',
                         'throw new IllegalStateException("Custom velocity colour map did not read back',
                         'line.setMode(StreamDisplayerMode.LINES);line.setColorMode(StreamColorMode.SCALAR);line.setLineWidth(STILLS_LINE_WIDTH);',
                         'lineSpeed.setFieldFunction(speed);lineSpeed.setUnits(speedUnits);', 'lineSpeed.setAutoRange(false);lineSpeed.setClip(ClipMode.NONE);',
                         'lineSpeed.setRangeMax(velocity[2]);lineSpeed.setRangeMin(velocity[1]);', 'lineSpeed.getClipEnum()!=ClipMode.NONE',
                         'lineSpeed.getRangeMin()!=velocity[1]||lineSpeed.getRangeMax()!=velocity[2]',
                         'if(line.getStreamColorModeEnum()!=StreamColorMode.SCALAR||!speed.equals(lineSpeed.getFieldFunction())',
                         'speedLegend.setLookupTable(velocityMap);speedLegend.setLutReverse(false);',
                         'if(!velocityMap.equals(speedLegend.getLookupTable())||speedLegend.getLutReverse())throw',
                         'speedLegend.setNumberOfLabels(velocityLabels);speedLegend.setLabelFormat("%.0f");',
                         '"sweep_id",stillsId,', '"streamline_colour_mode",line.getStreamColorModeEnum().toString(),"streamline_field",named(speed)',
                         '"air_speed_si_m_s",airSi,"freestream_m_s",velocity[0]', '"velocity_range",Arrays.asList(velocity[1],velocity[2])',
                         '"velocity_colourmap",velocityMap.getPresentationName()', '"velocity_colour_stops_hex",stillsColoursHex(stillsId)',
                         '"velocity_colour_values_position_rgb",readBack.getColorValues().toDoubleArray()',
                         '"velocity_legend_title",velocityTitle', '"line_width_px",STILLS_LINE_WIDTH,"legends",legends'):
            self.assertIn(expected, stills)
        # Everything that can refuse runs before any scene is created; the new map is built only after the pure checks.
        for early in ('airSpeedSi(sim,speedUnits)', 'luts.has(', 'stillsLegends(pressureTitle,velocityTitle)',
                      'privateClientSettings(System.getProperty("netbeans.user"),Paths.get(env("SLURM_TMPDIR")))', 'placesUserDirectory(clientSettings)'):
            self.assertLess(stills.index(early), stills.index('luts.createLookupTable()'))
        self.assertLess(stills.index('did not read back'), stills.index('createScene('))
        self.assertNotIn('deleteLookupTable', java)  # deprecated for removal in 20.04; it only calls remove()
        # One code path: the target id picks the variant, and the macro dispatches both stills targets to it.
        self.assertIn('if(env("AERO_SWEEP_ID").equals(STILLS_PRESSURE_VELOCITY)||env("AERO_SWEEP_ID").equals(STILLS_VELOCITY_ONLY))'
                      '{exportStills(sim,volume,out,mode,targetHash,iteration,originalSource,staged,env("AERO_SWEEP_ID"));return;}', java)
        self.assertEqual(java.count('private void exportStills('), 1)
        constants = java[java.index('  // Stills framing:'):java.index('  public void execute()')]
        self.assertIn('STILLS_PRESSURE_VELOCITY="streamline-stills",STILLS_VELOCITY_ONLY="streamline-stills-velocity"', constants)
        # The Java stops and names are the contracts' stops and names.
        for kind, policy in (('PLASMA', builder.STILLS_COLOURING), ('SPECTRUM', builder.STILLS_VELOCITY_COLOURING)):
            stops = re.search(r'STILLS_%s_COLOURS=\{([0-9a-fx,]+)\}' % kind, constants).group(1).split(',')
            self.assertEqual(['#' + s[2:] for s in stops], policy['colour_stops_hex'], kind)
            self.assertIn('STILLS_%s_COLOURMAP="%s"' % (kind, policy['colourmap']), constants)
        self.assertEqual([float(v) for v in re.search(r'STILLS_VELOCITY_LOWER_FACTOR=([.\d]+),STILLS_VELOCITY_UPPER_FACTOR=([.\d]+);', constants).groups()],
                         [colouring['range_lower_factor'], colouring['range_upper_factor']])
        self.assertEqual(int(re.search(r'STILLS_LINE_WIDTH=(\d+)', constants).group(1)), colouring['line_width_px'])
        self.assertNotEqual(builder.STILLS_COLOURING['colourmap'], builder.STILLS_VELOCITY_COLOURING['colourmap'])
        # A: plasma-like dark blue -> purple -> pink -> orange, monotonic lightness, no yellow or near-white end, clear on white.
        rgb = [[int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)] for h in builder.STILLS_COLOURING['colour_stops_hex']]
        lightness = [cie_lightness(c) for c in rgb]
        self.assertEqual(lightness, sorted(lightness))
        self.assertGreater(min(b - a for a, b in zip(lightness, lightness[1:])), 5)
        self.assertLess(lightness[-1], 62)
        self.assertGreaterEqual(min(contrast_on_white(c) for c in rgb), 3)
        hues = [colorsys.rgb_to_hsv(*c)[0] * 360 for c in rgb]
        self.assertTrue(220 <= hues[0] <= 250, hues)  # dark blue
        self.assertTrue(15 <= hues[-1] <= 35, hues)  # orange, stopping before yellow (~50-60 deg)
        unwrapped = [h if h >= 200 else h + 360 for h in hues]
        self.assertEqual(unwrapped, sorted(unwrapped))  # blue -> purple -> pink -> orange without turning back
        # B: full spectrum blue -> cyan -> green -> yellow -> red; every stop still distinguishable from white.
        rgb = [[int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)] for h in builder.STILLS_VELOCITY_COLOURING['colour_stops_hex']]
        hues = [colorsys.rgb_to_hsv(*c)[0] * 360 for c in rgb]
        for hue, (low, high) in zip(hues, [(215, 245), (180, 200), (100, 140), (45, 60), (0, 10)]):
            self.assertTrue(low <= hue <= high, hues)
        self.assertGreaterEqual(min(contrast_on_white(c) for c in rgb), 2)
        self.assertLess(stills.index('lineSpeed.setRangeMax('), stills.index('byte[] configBytes=json(config)'))
        air = java[java.index('private static double[] airSpeedSi'):java.index('  // Same name and exactly our RGB stops')]
        for check in ('if(!globals.has("Air_Speed"))throw', 'instanceof VectorGlobalParameter vector))throw',
                      'Dimensions.Builder().velocity(1).build()', 'vector.getQuantity().getSIVector()', 'if(si==null)throw'):
            self.assertIn(check, air)
        self.assertIsNone(re.search(r'\.set\w*\(', air))  # Air_Speed is only read
        # 3840-px stills are halved for the web: 4 px stays a 2 px line at 1920.
        self.assertGreaterEqual(colouring['line_width_px'] * 1920 / 3840, 2)

    def test_velocity_only_stills_paint_the_car_one_constant_grey_without_pressure(self):
        package, _ = self.package('streamline-stills-velocity')
        contract = json.loads((package / 'contracts/streamline-stills-velocity.json').read_text())
        self.assertEqual(contract['car_surface'], builder.STILLS_SURFACE['streamline-stills-velocity'])
        java = (package / 'ExportResultSweep4K.java').read_text()
        grey = [float(v) for v in re.search(r'STILLS_SURFACE_GREY=\{([.\d,]+)\}', java).group(1).split(',')]
        self.assertEqual(grey, contract['car_surface']['colour_rgb'])
        self.assertEqual(len(set(grey)), 1)  # neutral
        self.assertTrue(0.7 <= grey[0] <= 0.85)  # light, but visible on the white background
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        surface = stills[stills.index('if(velocityOnly){\n        PartDisplayer surface'):stills.index('} else {\n        ScalarDisplayer surface')]
        for expected in ('scene.getDisplayerManager().createPartDisplayer("Car surface grey")', 'surface.getInputParts().setObjects(car);',
                         'surface.setSurface(true);surface.setOutline(false);surface.setMesh(false);',
                         'surface.setColorMode(PartColorMode.CONSTANT);surface.setDisplayerColor(new DoubleVector(STILLS_SURFACE_GREY));',
                         'if(surface.getColorModeEnum()!=PartColorMode.CONSTANT||!near(surface.getDisplayerColor().toDoubleArray(),STILLS_SURFACE_GREY)'):
            self.assertIn(expected, surface)
        self.assertNotIn('getLegend()', surface)
        self.assertNotIn('pressure', surface.lower())
        self.assertIn('if(velocityOnly)config.putAll(map("surface_colouring","constant","surface_colour_rgb",STILLS_SURFACE_GREY,"pressure_legend",false));', stills)
        self.assertIn('else config.putAll(map("surface_colouring","pressure","saved_scene",original.getScene().getPresentationName()', stills)
        self.assertIn('String pressureTitle=velocityOnly?null:', stills)

    def test_stills_legend_constants_match_contract_and_boxes_are_clear(self):
        package, _ = self.package('streamline-stills')
        contract = json.loads((package / 'contracts/streamline-stills.json').read_text())
        legends, framing = contract['legends'], contract['camera_framing']
        self.assertEqual(legends, builder.STILLS_LEGENDS)
        single = json.loads((self.package('streamline-stills-velocity')[0] / 'contracts/streamline-stills-velocity.json').read_text())['legends']
        self.assertEqual(single, builder.STILLS_VELOCITY_LEGENDS)
        self.assertNotIn('pressure_y', single)
        java = (package / 'ExportResultSweep4K.java').read_text()
        region = java[java.index('  // Stills framing:'):java.index('  public void execute()')]
        values = {k: float(v) for k, v in re.findall(r'STILLS_(LEGEND_\w+|PRESSURE_LEGEND_Y|VELOCITY_LEGEND_Y|SINGLE_LEGEND_Y)=([-.\d]+)', region)}
        self.assertEqual(values, {'LEGEND_X': legends['x'], 'LEGEND_BAR_WIDTH': legends['bar_width'], 'LEGEND_HEIGHT': legends['height'],
                                  'LEGEND_LABEL_HEIGHT': legends['label_height'], 'LEGEND_TITLE_HEIGHT': legends['title_height'],
                                  'PRESSURE_LEGEND_Y': legends['pressure_y'], 'VELOCITY_LEGEND_Y': legends['velocity_y'],
                                  'SINGLE_LEGEND_Y': single['velocity_y'],
                                  'LEGEND_TITLE_CHAR_WIDTH': LEGEND_TITLE_CHAR_WIDTH, 'LEGEND_LABEL_WIDTH': LEGEND_LABEL_WIDTH,
                                  'LEGEND_TITLE_ROOM': LEGEND_TITLE_ROOM, 'LEGEND_BELOW': LEGEND_BELOW})
        for key in ('x', 'height', 'bar_width', 'label_height', 'title_height', 'triad_box_x0_x1_y0_y1'):
            self.assertEqual(single[key], legends[key], key)
        triad = [float(x) for x in re.search(r'STILLS_TRIAD_BOX=\{([-.\d,]+)\}', region).group(1).split(',')]
        self.assertEqual(triad, legends['triad_box_x0_x1_y0_y1'])
        # Both legends share the pressure legend's text and bar sizes (r4: .025 wide, labels .018, title .019).
        self.assertEqual((legends['bar_width'], legends['label_height'], legends['title_height']), (0.025, 0.018, 0.019))
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        for name in ('legend', 'speedLegend'):
            self.assertIn(f'{name}.setHeight(STILLS_LEGEND_HEIGHT);{name}.setWidth(STILLS_LEGEND_BAR_WIDTH);{name}.setLabelHeight(STILLS_LEGEND_LABEL_HEIGHT);{name}.setTitleHeight(STILLS_LEGEND_TITLE_HEIGHT);', stills)
            self.assertIn(f'{name}.setOrientation(LegendOrientation.LEGEND_ORIENTATION_VERTICAL)', stills)
        self.assertIn('String pressureTitle=velocityOnly?null:pressure.getPresentationName()+" ("+units.getPresentationName()+")",velocityTitle=speed.getPresentationName()+" ("+speedUnits.getPresentationName()+")"', stills)
        # Independent reference: the UC27 titles leave both boxes inside the image and clear of each other, the car frame and the triad.
        pressure = stills_legend_box(legends['pressure_y'], UC27_LEGEND_TITLES[0])
        velocity = stills_legend_box(legends['velocity_y'], UC27_LEGEND_TITLES[1])
        alone = stills_legend_box(single['velocity_y'], UC27_LEGEND_TITLES[1], single)
        frame = [*framing['frame_x'], *framing['frame_y']]
        for box in (pressure, velocity, alone):
            self.assertTrue(0 <= box[0] < box[1] <= 1 and 0 <= box[2] < box[3] <= 1, box)
            self.assertFalse(boxes_overlap(box, frame), box)
            self.assertFalse(boxes_overlap(box, legends['triad_box_x0_x1_y0_y1']), box)
        self.assertFalse(boxes_overlap(pressure, velocity))
        # The single legend is centred on the frame height.
        self.assertAlmostEqual(single['velocity_y'] + single['height'] / 2, 0.5)
        # The longer velocity title binds the column: at the old x=.85 it would reach into the car frame.
        self.assertLess(velocity[0] - framing['frame_x'][1], 0.02)
        self.assertTrue(boxes_overlap(stills_legend_box(legends['velocity_y'], UC27_LEGEND_TITLES[1], dict(legends, x=0.85)), frame))
        # The measured r4 triad (x .047-.110, y .097-.211) sits inside the padded box.
        self.assertTrue(triad[0] <= 0.047 and 0.110 <= triad[1] and triad[2] <= 0.097 and 0.211 <= triad[3])

    def test_stills_velocity_map_lives_in_private_settings_and_is_deleted_after_printing(self):
        package, _ = self.package('streamline-stills')
        java = (package / 'ExportResultSweep4K.java').read_text()
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        # STAR saves user tables under its client settings (-nbuserdir); job.sh keeps that per job in SLURM_TMPDIR.
        for target in STILLS:
            colouring = json.loads((builder.TEMPLATES / f'contracts/{target}.json').read_text())['streamline_colouring']
            self.assertIn('$SLURM_TMPDIR/result-sweep-client', colouring['colourmap_lifetime'])
        shell = (package / 'job.sh').read_text()
        launch = shell[shell.index('run_render.py" starccm+'):]
        launch = launch[:launch.index('> "$AERO_RENDER_OUTPUT/star.log"')]
        self.assertIn('-nbuserdir "$SLURM_TMPDIR/result-sweep-client"', launch)
        self.assertIn('-batch "$AERO_MACRO_SOURCE" "$AERO_STAGED_INPUT"', launch)
        self.assertEqual(shell.count('starccm+ '), 1)
        # Stale table: identical content is replaced (and recorded), different content is refused.
        same = java[java.index('private static boolean sameVelocityMap'):java.index('  // Places.getUserDirectory()')]
        for check in ('table instanceof UserLookupTable', 'map.getColorSpace()==LookupTable.RGB',
                      'near(map.getColorValues().toDoubleArray(),colours)', 'near(map.getAlphaValues().toDoubleArray(),alpha)'):
            self.assertIn(check, same)
        refuse = stills.index('if(stale!=null&&!sameVelocityMap(stale,colourValues,alphaValues))throw new IllegalStateException("Colour map "+colourmapName+" already exists with different content')
        replace = stills.index('if(replacedStale){luts.remove(stale);if(luts.has(colourmapName))throw')
        self.assertLess(stills.index('LookupTable stale=luts.has(colourmapName)?luts.getObject(colourmapName):null;'), refuse)
        self.assertLess(refuse, stills.index('privateClientSettings('))
        self.assertLess(stills.index('placesUserDirectory(clientSettings)'), replace)
        self.assertLess(replace, stills.index('luts.createLookupTable()'))
        self.assertIn('"replaced_stale_table",replacedStale,', stills)
        # The velocity legend returns to the new displayer's own default table before ours is deleted.
        self.assertIn('lineDefault=line.getLegend().getLookupTable();', stills)
        self.assertLess(stills.index('lineDefault=line.getLegend().getLookupTable();'), stills.index('speedLegend.setLookupTable(velocityMap)'))
        self.assertIn('if(lineDefault==null||velocityMap.equals(lineDefault))throw', stills)
        # Deletion: after the last image, before the manifest and completion marker, and again in a finally.
        self.assertLess(stills.rindex('scene.printAndWait('), stills.index('deleted=dropVelocityMap(luts,colourmapName,velocityMap,line.getLegend(),lineDefault)'))
        self.assertLess(stills.index('deleted=dropVelocityMap('), stills.index('if(!deleted)throw new IllegalStateException("Custom velocity colour map'))
        self.assertLess(stills.index('if(!deleted)throw'), stills.index('out.resolve("stills-manifest.json")'))
        self.assertLess(stills.index('try {'), stills.index('luts.createLookupTable()'))
        tail = stills[stills.index('} catch(Throwable error) {failure=error;throw error;}'):]
        self.assertIn('finally {', tail)
        self.assertIn('if(!deleted)try{dropVelocityMap(luts,colourmapName,velocityMap,line==null?null:line.getLegend(),lineDefault);}', tail)
        self.assertIn('failure.addSuppressed(error)', tail)
        self.assertIn('"velocity_colourmap_deleted",deleted', stills)
        drop = java[java.index('private static boolean dropVelocityMap'):java.index('  // Saved UC27 sims repeat')]
        self.assertLess(drop.index('legend.setLookupTable(fallback)'), drop.index('luts.remove(table)'))
        self.assertIn('return !luts.has(name)&&', drop)
        # Machine paths go to the manifest only: render-config must stay byte-identical between preview and render jobs.
        config = stills[stills.index('Map<String,Object> config=map('):stills.index('byte[] configBytes')]
        self.assertNotIn('clientSettings', config)
        self.assertIn('"client_settings_directory",clientSettings.toString()', stills)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_private_client_settings_check(self):
        package, _ = self.package('streamline-stills')
        java = (package / 'ExportResultSweep4K.java').read_text()
        root = self.root / 'slurm-tmp'
        good, other, nested, outside = root / 'result-sweep-client', root / 'other', root / 'x' / 'result-sweep-client', self.root / 'result-sweep-client'
        for path in (good, other, nested, outside):
            path.mkdir(parents=True)
        cases = [str(good), str(other), str(nested), str(outside), str(root), '', None, str(root / 'missing')]
        main = ''.join('try{System.out.println(privateClientSettings(%s,java.nio.file.Paths.get(%s)).getFileName());}'
                       'catch(Exception e){System.out.println(e.getClass().getSimpleName()+": "+e.getMessage());}\n'
                       % ('null' if case is None else json.dumps(case), json.dumps(str(root))) for case in cases)
        lines = run_java(self.root / 'java', {'Settings': stills_helpers(java, 'Settings', main)})['Settings'].splitlines()
        self.assertEqual(lines[0], 'result-sweep-client')
        self.assertTrue(all(line.startswith('IllegalStateException: STAR client settings directory') for line in lines[1:7]), lines)
        self.assertTrue(lines[7].startswith('NoSuchFileException'), lines)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_private_client_settings_resolves_a_symlinked_slurm_tmpdir(self):
        # A SLURM_TMPDIR reached through a symlink (common on POSIX/WSL nodes) must be
        # resolved on both sides; a client directory that symlinks out of it must not pass.
        real, elsewhere = self.root / 'node-local' / 'job', self.root / 'elsewhere' / 'result-sweep-client'
        (real / 'result-sweep-client').mkdir(parents=True)
        (real / 'escape').mkdir()
        elsewhere.mkdir(parents=True)
        link = self.root / 'slurm-tmp-link'
        try:
            link.symlink_to(real, target_is_directory=True)
            (real / 'escape' / 'result-sweep-client').symlink_to(elsewhere, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'symlinks unavailable here: {error}')
        package, _ = self.package('streamline-stills')
        java = (package / 'ExportResultSweep4K.java').read_text()
        cases = [(link / 'result-sweep-client', link),  # both through the link
                 (real / 'result-sweep-client', link),  # settings real, root via the link
                 (link / 'result-sweep-client', real),  # settings via the link, root real
                 (link / 'escape' / 'result-sweep-client', link)]  # resolves outside the root
        main = ''.join('try{System.out.println(privateClientSettings(%s,java.nio.file.Paths.get(%s)));}'
                       'catch(Exception e){System.out.println(e.getClass().getSimpleName()+": "+e.getMessage());}\n'
                       % (json.dumps(str(settings)), json.dumps(str(root))) for settings, root in cases)
        lines = run_java(self.root / 'java', {'Settings': stills_helpers(java, 'Settings', main)})['Settings'].splitlines()
        resolved = str((real / 'result-sweep-client').resolve())
        self.assertEqual(lines[:3], [resolved] * 3)
        self.assertTrue(lines[3].startswith('IllegalStateException: STAR client settings directory'), lines)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_velocity_range_and_legend_layout_match_python_reference(self):
        package, _ = self.package('streamline-stills')
        java = (package / 'ExportResultSweep4K.java').read_text()
        legends, single = builder.STILLS_LEGENDS, builder.STILLS_VELOCITY_LEGENDS
        probe = ('System.out.println(json(map("range",stillsVelocityRange(new double[]{-50/3.6,0,0}),"kph80",stillsVelocityRange(new double[]{-80/3.6,0,0}),'
                 '"slow",stillsVelocityRange(new double[]{-0.5,0,0}),"fast",stillsVelocityRange(new double[]{-300,0,0}),'
                 '"half",stillsVelocityRange(new double[]{0,10,0}))));\n'
                 'for(double[] r:new double[][]{{5,20},{0,21},{0,20},{0,24},{0,34},{0,23},{0,1},{8,32}})System.out.println((int)r[0]+"-"+(int)r[1]+" "+stillsVelocityLabels(r[0],r[1]));\n'
                 'for(double[] bad:new double[][]{null,{Double.NaN,0,0},{Double.POSITIVE_INFINITY,0,0},{0,0,0},{-1,0},{1e-12,0,0},{1e200,1e200,0},{0.3,0,0}})'
                 '{try{stillsVelocityRange(bad);System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}}\n'
                 'for(double[] r:new double[][]{{0,20.5},{5,5},{6,5},{-1,5}}){try{stillsVelocityLabels(r[0],r[1]);System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}}\n'
                 'System.out.println(json(stillsVelocityColorValues("streamline-stills")));\n'
                 'System.out.println(json(stillsVelocityColorValues("streamline-stills-velocity")));\n'
                 'System.out.println(json(map("a",stillsColoursHex("streamline-stills"),"b",stillsColoursHex("streamline-stills-velocity"),'
                 '"names",Arrays.asList(stillsColourmap("streamline-stills"),stillsColourmap("streamline-stills-velocity")),'
                 '"only",Arrays.asList(stillsVelocityOnly("streamline-stills"),stillsVelocityOnly("streamline-stills-velocity")))));\n'
                 'try{stillsVelocityOnly("velocity-x");System.out.println("accepted");}catch(IllegalArgumentException e){System.out.println(e.getMessage());}\n'
                 'double[] a={.1,.2};System.out.println(near(a,new double[]{.1+5e-7,.2})+" "+near(a,new double[]{.1+1e-5,.2})+" "+near(a,null)+" "+near(a,new double[]{.1}));\n'
                 'System.out.println(json(stillsLegends("%s","%s")));\n'
                 'System.out.println(json(stillsLegends(null,"%s")));\n'
                 'System.out.println(stillsLegendStart("%s","%s")+" "+stillsLegendStart(null,"%s"));\n'
                 % (*UC27_LEGEND_TITLES, UC27_LEGEND_TITLES[1], *UC27_LEGEND_TITLES, UC27_LEGEND_TITLES[1]))
        refuse = 'try{stillsLegends("%s","%s");System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n' % UC27_LEGEND_TITLES
        refuse_single = 'try{stillsLegends(null,"%s");System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n' % UC27_LEGEND_TITLES[1]
        # Each layout fault must stop the job before rendering.
        faults = {'Overlap': (refuse, ('STILLS_VELOCITY_LEGEND_Y=.12', 'STILLS_VELOCITY_LEGEND_Y=.50')),
                  'Frame': (refuse, ('STILLS_LEGEND_X=.87', 'STILLS_LEGEND_X=.85')),
                  'Triad': (refuse, ('STILLS_TRIAD_BOX={0,.13,0,.24}', 'STILLS_TRIAD_BOX={0,.95,0,.24}')),
                  'Image': (refuse, ('STILLS_PRESSURE_LEGEND_Y=.56', 'STILLS_PRESSURE_LEGEND_Y=.70')),
                  'SingleFrame': (refuse_single, ('STILLS_LEGEND_X=.87', 'STILLS_LEGEND_X=.85')),
                  'SingleTriad': (refuse_single, ('STILLS_TRIAD_BOX={0,.13,0,.24}', 'STILLS_TRIAD_BOX={0,.95,0,.50}')),
                  'SingleImage': (refuse_single, ('STILLS_SINGLE_LEGEND_Y=.35', 'STILLS_SINGLE_LEGEND_Y=.70')),
                  # The single legend ignores the pressure slot: a pressure-only fault leaves it valid.
                  'SingleIgnoresPressure': (refuse_single, ('STILLS_PRESSURE_LEGEND_Y=.56', 'STILLS_PRESSURE_LEGEND_Y=.70'))}
        sources = {'Probe': stills_helpers(java, 'Probe', probe)}
        sources.update({name: stills_helpers(java, name, main, [change]) for name, (main, change) in faults.items()})
        output = run_java(self.root / 'java', sources)
        lines = output['Probe'].splitlines()
        ranges = json.loads(lines[0])
        speed = math.hypot(*UC27_AIR_SPEED_SI)
        self.assertAlmostEqual(ranges['range'][0], speed, places=12)
        self.assertEqual(ranges['range'][1:], [math.floor(0.35 * speed + 0.5), math.floor(1.45 * speed + 0.5)])
        self.assertEqual(ranges['range'][1:], [5, 20])  # 0.35 x 13.89 = 4.86 m/s, 1.45 x 13.89 = 20.14 m/s
        self.assertEqual(ranges['kph80'][1:], [8, 32])  # 7.78 and 32.2 m/s
        self.assertEqual(ranges['slow'], [0.5, 0, 1])  # 0.175 rounds to 0, 0.725 to 1
        self.assertEqual(ranges['fast'], [300.0, 105, 435])  # no upper speed bound
        self.assertEqual(ranges['half'], [10.0, 4, 15])  # 3.5 rounds half up to 4, 14.5 to 15
        self.assertEqual(lines[1:9], ['5-20 6', '0-21 4', '0-20 6', '0-24 5', '0-34 3', '0-23 2', '0-1 2', '8-32 5'])
        self.assertEqual(lines[9:17], ['Air_Speed must be a 3-component vector; found null',
                                       'Air_Speed must be finite; found [NaN, 0.0, 0.0] m/s',
                                       'Air_Speed must be finite; found [Infinity, 0.0, 0.0] m/s',
                                       'Air_Speed magnitude 0.0 m/s gives no positive velocity range',
                                       'Air_Speed must be a 3-component vector; found [-1.0, 0.0]',
                                       'Air_Speed magnitude 1.0E-12 m/s gives no positive velocity range',
                                       'Air_Speed magnitude Infinity m/s gives no positive velocity range',
                                       'Air_Speed magnitude 0.3 m/s gives no positive velocity range'])  # 0.105 and 0.435 both round to 0
        self.assertEqual(lines[17:21], ['Velocity range bounds must be whole m/s with lower < upper; found 0.0,20.5',
                                        'Velocity range bounds must be whole m/s with lower < upper; found 5.0,5.0',
                                        'Velocity range bounds must be whole m/s with lower < upper; found 6.0,5.0',
                                        'Velocity range bounds must be whole m/s with lower < upper; found -1.0,5.0'])
        for line, policy in ((lines[21], builder.STILLS_COLOURING), (lines[22], builder.STILLS_VELOCITY_COLOURING)):
            stops = policy['colour_stops_hex']
            expected = [v for i, h in enumerate(stops) for v in (i / (len(stops) - 1), *(int(h[k:k + 2], 16) / 255 for k in (1, 3, 5)))]
            for a, b in zip(json.loads(line), expected, strict=True):
                self.assertAlmostEqual(a, b, places=15)
        variants = json.loads(lines[23])
        self.assertEqual((variants['a'], variants['b']), (builder.STILLS_COLOURING['colour_stops_hex'], builder.STILLS_VELOCITY_COLOURING['colour_stops_hex']))
        self.assertEqual(variants['names'], [builder.STILLS_COLOURING['colourmap'], builder.STILLS_VELOCITY_COLOURING['colourmap']])
        self.assertEqual(variants['only'], [False, True])
        self.assertEqual(lines[24], 'Unsupported stills variant velocity-x')
        self.assertEqual(lines[25], 'true false false false')
        layout = json.loads(lines[26])
        self.assertEqual(layout['legend_count'], 2)
        self.assertEqual(layout['pressure_position'], [legends['x'], legends['pressure_y']])
        self.assertEqual(layout['velocity_position'], [legends['x'], legends['velocity_y']])
        self.assertEqual((layout['pressure_title'], layout['velocity_title']), UC27_LEGEND_TITLES)
        for key, y, title in (('pressure_box_x0_x1_y0_y1', legends['pressure_y'], UC27_LEGEND_TITLES[0]),
                              ('velocity_box_x0_x1_y0_y1', legends['velocity_y'], UC27_LEGEND_TITLES[1])):
            for a, b in zip(layout[key], stills_legend_box(y, title)):
                self.assertAlmostEqual(a, b, places=12, msg=key)
        self.assertEqual(layout['triad_box_x0_x1_y0_y1'], legends['triad_box_x0_x1_y0_y1'])
        alone = json.loads(lines[27])
        self.assertEqual(alone['legend_count'], 1)
        self.assertFalse({'pressure_position', 'pressure_title', 'pressure_box_x0_x1_y0_y1'} & set(alone))
        self.assertEqual(alone['velocity_position'], [single['x'], single['velocity_y']])
        for a, b in zip(alone['velocity_box_x0_x1_y0_y1'], stills_legend_box(single['velocity_y'], UC27_LEGEND_TITLES[1], single)):
            self.assertAlmostEqual(a, b, places=12)
        both, one = map(float, lines[28].split())
        self.assertAlmostEqual(both, stills_legend_box(legends['velocity_y'], UC27_LEGEND_TITLES[1])[0], places=12)
        self.assertAlmostEqual(one, alone['velocity_box_x0_x1_y0_y1'][0], places=12)
        self.assertTrue(output['Overlap'].startswith('Stills legends overlap'))
        self.assertTrue(output['Frame'].startswith('Stills legend overlaps the car frame'))
        self.assertTrue(output['Triad'].startswith('Stills legend overlaps the axis triad'))
        self.assertTrue(output['Image'].startswith('Stills legend leaves the image'))
        self.assertTrue(output['SingleFrame'].startswith('Stills legend overlaps the car frame'))
        self.assertTrue(output['SingleTriad'].startswith('Stills legend overlaps the axis triad'))
        self.assertTrue(output['SingleImage'].startswith('Stills legend leaves the image'))
        self.assertEqual(output['SingleIgnoresPressure'].strip(), 'accepted')

    @unittest.skipUnless(STAR_JAVAC.is_file() and STAR_API_JARS.is_dir(), 'STAR-CCM+ 20.04 Java API not installed')
    def test_macro_compiles_against_installed_star_api(self):
        # Proves every STAR call (StreamColorMode.SCALAR, getScalarDisplayQuantity, ClipMode.NONE,
        # LookupTableManager.createLookupTable, ColorMap, VectorGlobalParameter.getSIVector, ...) exists in the installed release.
        # PartDisplayer/PartColorMode.CONSTANT/setDisplayerColor for the grey car in streamline-stills-velocity too.
        # The bottom stills add AutoRangeMode.NONE, the horizontal legend and the Wall Shear Stress selection.
        # The velocity sweeps add the LIC vector displayer on the plane, SceneManager.getScenes and PlaneSection.getOrientation.
        for target in STILLS + BOTTOM + builder.REAR_WING_STILLS + ('velocity-x', 'pressure-x'):
            package, _ = self.package(target)
            classes = self.root / ('classes-' + target)
            result = subprocess.run([str(STAR_JAVAC), '-d', str(classes), '-cp', str(STAR_API_JARS / '*'),
                                     str(package / 'ExportResultSweep4K.java')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-3000:])
            self.assertTrue((classes / 'ExportResultSweep4K.class').is_file())

    def test_bottom_stills_contracts_bind_the_macro_constants_and_have_no_encoder(self):
        for target in BOTTOM:
            with self.subTest(target=target):
                package, plan = self.package(target)
                self.assertIsNone(plan['encoder'])
                manifest = json.loads((package / 'manifest.json').read_text())
                self.assertEqual((manifest['targets'], manifest['views'], manifest['images'], manifest['video_encoder']),
                                 ([target], ['minus-z'], 1, False))
                self.assertNotIn('preview_indices', manifest)
                contract = json.loads((package / ('contracts/%s.json' % target)).read_text())
                self.assertEqual((contract['camera_framing'], contract['legend'], contract['surface'], contract['image']),
                                 (builder.BOTTOM_FRAMING, builder.BOTTOM_LEGEND, builder.BOTTOM_SURFACE[target], builder.BOTTOM_IMAGE))
                encoder = load_module(package / 'encode_video.py')
                with self.assertRaisesRegex(ValueError, 'no video encoder'):
                    encoder._validate_contract(self.root, package)
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        framing, legend = builder.BOTTOM_FRAMING, builder.BOTTOM_LEGEND
        self.assertEqual([java_number(java, n) for n in ('BOTTOM_LEFT', 'BOTTOM_RIGHT')], framing['frame_x'])
        self.assertEqual([java_number(java, n) for n in ('BOTTOM_BOTTOM', 'BOTTOM_TOP')], framing['frame_y'])
        self.assertIn('BOTTOM_DIRECTION={0,0,-1},BOTTOM_UP={0,-1,0}', java)
        self.assertEqual((framing['direction_to_camera_xyz'], framing['up_xyz'], framing['view']), ([0, 0, -1], [0, -1, 0], 'minus-z'))
        for key, name in (('x', 'BOTTOM_LEGEND_X'), ('y', 'BOTTOM_LEGEND_Y'), ('length', 'BOTTOM_LEGEND_LENGTH'),
                          ('thickness', 'BOTTOM_LEGEND_THICKNESS'), ('label_height', 'BOTTOM_LEGEND_LABEL_HEIGHT'),
                          ('title_height', 'BOTTOM_LEGEND_TITLE_HEIGHT'), ('label_room', 'BOTTOM_LEGEND_LABEL_ROOM'),
                          ('gate_band_top', 'BOTTOM_GATE_BAND_TOP')):
            self.assertEqual(java_number(java, name), legend[key], name)
        self.assertIn('BOTTOM_TEXT={.12,.15,.18}', java)
        self.assertEqual(legend['text_rgb'], [0.12, 0.15, 0.18])
        self.assertEqual(legend['triad_box_x0_x1_y0_y1'], builder.STILLS_LEGENDS['triad_box_x0_x1_y0_y1'])
        pressure, shear = builder.BOTTOM_SURFACE['bottom-stills-pressure'], builder.BOTTOM_SURFACE['bottom-stills-wall-shear-stress']
        self.assertEqual([java_number(java, 'BOTTOM_PRESSURE_MIN'), java_number(java, 'BOTTOM_PRESSURE_MAX')], pressure['range'])
        self.assertEqual(pressure['range'], [-300, 300])
        self.assertEqual(java_number(java, 'BOTTOM_PRESSURE_LABELS'), pressure['legend_labels'])
        self.assertIn('BOTTOM_PRESSURE_FORMAT="%s"' % pressure['legend_label_format'], java)
        self.assertIn('STREAMLINE_PRESSURE_SCENE="%s"' % pressure['preferred_scene'], java)
        self.assertIn('BOTTOM_WALL_SHEAR_SCENE="%s",WALL_SHEAR_FUNCTION="WallShearStress"' % shear['preferred_scene'], java)
        self.assertEqual(java_number(java, 'WSS_LIC_INTENSITY'), shear['lic_intensity_explicit'])
        self.assertTrue(0 < shear['lic_intensity_explicit'] < 1)
        self.assertEqual(java_number(java, 'WSS_LIC_INTENSITY_MAX'), shear['lic_intensity_max'])
        self.assertLessEqual(shear['lic_intensity_explicit'], shear['lic_intensity_max'])
        self.assertIn('Line Integral Convolution', shear['shown_as'])
        # Skin friction coefficient (the team, 2026-11-27): the fixed colouring and its references mirror the WSS_CF_* constants.
        friction = builder.WALL_SHEAR_SKIN_FRICTION
        self.assertIs(shear['skin_friction'], friction)
        self.assertEqual([java_number(java, 'WSS_CF_MIN'), java_number(java, 'WSS_CF_MAX')], shear['range'])
        self.assertEqual(shear['range'], [0, 0.015])
        self.assertEqual((java_number(java, 'WSS_CF_LABELS'), shear['legend_labels'], shear['units']), (4, 4, 'dimensionless'))
        self.assertIn('WSS_CF_FORMAT="%s",WSS_CF_FUNCTION="SkinFrictionCoefficient",WSS_CF_TITLE="Skin Friction Coefficient"' % shear['legend_label_format'], java)
        self.assertEqual(java_number(java, 'WSS_CF_DENSITY_TOLERANCE'), friction['density_tolerance'])
        self.assertIn('WSS_VECTOR_RANGE={%s}' % ','.join('%g' % v for v in friction['vector_range_pa']), java)
        self.assertIn('Skin Friction Coefficient', friction['legend_title'])
        # One shared definition (re-check of 215ea5f): the publisher reads postprocess/shared/skin-friction-still.json; it must equal
        # this contract (what the operator checks) and the macro's WSS_CF_* constants, so the gates cannot drift apart.
        shared = json.loads((builder.ROOT.parents[1] / 'shared' / 'skin-friction-still.json').read_text(encoding='utf-8'))
        self.assertEqual((shared['range'], shared['legend_labels'], shared['legend_label_format'], shared['units']),
                         (shear['range'], shear['legend_labels'], shear['legend_label_format'], shear['units']))
        self.assertEqual((shared['field'], shared['legend_title'], shared['field_function'], shared['colour_mode']),
                         ('Skin Friction Coefficient', 'Skin Friction Coefficient', 'SkinFrictionCoefficient', 'SCALAR'))
        self.assertIn('WSS_CF_FORMAT="%s",WSS_CF_FUNCTION="%s",WSS_CF_TITLE="%s"' % (shared['legend_label_format'], shared['field_function'], shared['legend_title']), java)
        self.assertIn('if(lic.getVectorColorModeEnum()!=VectorColorMode.%s)throw' % shared['colour_mode'], java)
        self.assertEqual([java_number(java, 'WSS_CF_MIN'), java_number(java, 'WSS_CF_MAX'), java_number(java, 'WSS_CF_LABELS')], shared['range'] + [shared['legend_labels']])
        self.assertIn('BOTTOM_IMAGE="%s"' % builder.BOTTOM_IMAGE, java)
        self.assertIn('BOTTOM_PRESSURE="bottom-stills-pressure",BOTTOM_WALL_SHEAR="bottom-stills-wall-shear-stress"', java)
        self.assertEqual(builder.BOTTOM_STILLS, ('bottom-stills-pressure', 'bottom-stills-wall-shear-stress'))

    def test_bottom_stills_select_saved_scalars_read_only_and_fail_before_any_scene(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        bottom = java[java.index('private void exportBottom'):java.index('private void exportStills')]
        # Inventory first, then selection and every check, and only then the new private scene.
        order = ['out.resolve("saved-scene-metadata.txt")', 'original=wallShear?savedWallShear(candidates,builtInWallShear):surfacePressure(scalars)',
                 'representationProof(original.getRepresentation(),volume)', 'siUnits(quantityName,field,units,"Pa",',
                 'Map<String,Object> friction=wallShear?skinFrictionReferences(sim,volume,carRegion,car,cf):null;', 'bottomLegend(boxTitle,labels,format)',
                 'createScene("Private bottom still "+id)', 'Arrays.equals(approved,configBytes)', 'scene.printAndWait(',
                 'out.resolve("stills-manifest.json")', 'mode+"-complete"']
        positions = [bottom.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        # Pressure: a saved scalar on exactly the 13 car boundaries, as streamline-stills; wall shear: a scalar or a
        # magnitude-coloured vector displayer showing every car boundary, maybe more.
        self.assertIn('wallShear?wallShearSource(shown,builtInWallShear)&&inputs.containsAll(carSet):shown instanceof ScalarDisplayer&&field.equals(builtInPressure)&&savedCarInputs(inputs,carSet,car)', bottom)
        self.assertIn('if(!(display instanceof ScalarDisplayer)&&!(display instanceof VectorDisplayer))continue;', bottom)
        self.assertIn('"vector_display_mode",String.valueOf(vector.getDisplayModeEnum())', bottom)
        self.assertIn('if(original instanceof ScalarDisplayer scalar&&pressureSurface!=null)pressureSurface.setFillMode(scalar.getFillModeEnum());', bottom)
        # #227: wall shear is a new vector displayer of the built-in vector itself (identity-checked after it is set), drawn as
        # LIC and coloured by the built-in Skin Friction Coefficient over the fixed range (read back); mode, settings and the
        # Cf references go into render-config before it is written, and the
        # display mode property re-read after the print goes to display-mode-after-print.json before the gate and the manifest.
        lic = ['createScene("Private bottom still "+id)', 'createVectorDisplayer("Car surface "+quantityName.toLowerCase(Locale.ROOT))',
               'FieldFunction shownField=wallShear?builtInWallShear:field;', 'quantity.setFieldFunction(shownField)',
               'if(!shownField.equals(quantity.getFieldFunction())', 'lic.setColorMode(VectorColorMode.SCALAR);lic.setDisplayMode(VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC);',
               'if(lic.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw new IllegalStateException("STAR batch did not accept Line Integral Convolution',
               'if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw', 'colour.setFieldFunction(cf);colour.setAutoRange(AutoRangeMode.NONE);colour.setClip(ClipMode.NONE);colour.setRange(new double[]{min,max});',
               'dimensionless("Skin friction coefficient",cf,colour.getUnits());', 'colourRange[0]!=min||colourRange[1]!=max)', 'licConfig=wallShearLic(original,lic.getLICSettings());',
               'legend.setLookupTable(savedMap)', 'config.putAll(licConfig);', '"skin_friction",friction,"warnings",friction.get("warnings")', 'Files.write(out.resolve("render-config.json"),configBytes)',
               'Arrays.equals(approved,configBytes)', 'scene.initializeAndWait();', 'scene.printAndWait(', 'STAR batch could not print the Line Integral Convolution',
               'String modeAfterPrint=licAfterPrint(lic.getDisplayModeEnum());', 'out.resolve("display-mode-after-print.json")',
               'acceptImage(image,BOTTOM_GATE_LEGEND_X)', 'out.resolve("stills-manifest.json")']
        positions = [bottom.index(item) for item in lic]
        self.assertEqual(positions, sorted(positions))
        # STAR has no effective vector display mode, so nothing claims one: the re-read is named for what it is.
        self.assertIn('json(map("display_mode_after_print",modeAfterPrint,', bottom)
        self.assertIn('sim.println("AERO_DISPLAY_MODE_AFTER_PRINT="+modeAfterPrint);', bottom)
        self.assertIn('not proof that streaks were drawn', bottom)
        self.assertNotIn('effective_display_mode', java)
        self.assertNotIn('EFFECTIVE_DISPLAY_MODE', java)
        self.assertIn('"render_config_sha256",fingerprint', bottom)
        self.assertNotIn('display_mode_after_print', bottom[:bottom.index('Files.write(out.resolve("render-config.json")')])
        # The legend title is the colouring field's: Skin Friction Coefficient alone for wall shear (dimensionless); pressure
        # keeps its own title and layout untouched.
        self.assertIn('String title=field.getPresentationName()+" ("+units.getPresentationName()+")",magnitudeTitle=title;', bottom)
        self.assertIn('if(wallShear)title=magnitudeTitle=WSS_CF_TITLE;', bottom)
        # The record names the Cf field and its dimensionless units, for the config and the stills manifest alike.
        self.assertIn('"field",named(wallShear?cf:field),"field_function",(wallShear?cf:field).getFunctionName()', bottom)
        self.assertIn('"units",coefficient!=null||wallShear?"dimensionless":units.getPresentationName()', bottom)
        self.assertIn('"field",named(wallShear?cf:field),"units",wallShear?"dimensionless":units.getPresentationName(),"range",Arrays.asList(min,max)', bottom)
        self.assertIn('double[] shownRange=wallShear?WSS_VECTOR_RANGE.clone():new double[]{min,max};', bottom)
        self.assertIn('String boxTitle=magnitudeTitle.length()>title.length()?magnitudeTitle:title;', bottom)
        self.assertIn('if(wallShear)legendLayout.putAll(map("title",title,', bottom)
        self.assertIn('"wss_projection_rule","new vector displayer default, not set"', bottom)
        self.assertIn('"fill",!wallShear&&original instanceof ScalarDisplayer scalar?scalar.getFillModeEnum().toString():"none (LIC vector displayer)"', bottom)
        helpers = java[java.index('private static DisplayQuantity savedQuantity'):java.index('private static Displayer savedWallShear')]
        # The saved range comes from the shared DisplayQuantity.getRange() and is recorded only; STAR 20.04.007's
        # VectorDisplayQuantity.getMaxMagnitude() returns the minimum, so it is never read. A saved vector displayer counts
        # however it is coloured (the team's own Skin Friction Coefficient scene included).
        for check in ('return d instanceof VectorDisplayer?field.getMagnitudeFunction():field;', 'try {range=savedQuantity(d).getRange();} catch(RuntimeException unreadable){range=null;}',
                      'private static double savedMin(Displayer d){return savedRange(d)[0];}', 'private static double savedMax(Displayer d){return savedRange(d)[1];}',
                      'return d instanceof VectorDisplayer vector&&builtIn.equals(vector.getVectorDisplayQuantity().getFieldFunction());',
                      'return d instanceof ScalarDisplayer||d instanceof VectorDisplayer vector&&vector.getVectorColorModeEnum()==VectorColorMode.VECTOR;'):
            self.assertIn(check, helpers)
        self.assertIsNone(re.search(r'\.get(?:Min|Max)Magnitude\(', java))
        self.assertNotIn('wallShearRange', java)
        self.assertIn('min=BOTTOM_PRESSURE_MIN;max=BOTTOM_PRESSURE_MAX;', bottom)
        self.assertIn('min=WSS_CF_MIN;max=WSS_CF_MAX;labels=WSS_CF_LABELS;format=WSS_CF_FORMAT;', bottom)
        for check in ('surface.getInputParts().setObjects(rearWing?wing:car)', 'quantity.setAutoRange(AutoRangeMode.NONE)', 'quantity.setClip(ClipMode.NONE)',
                      'LegendOrientation.LEGEND_ORIENTATION_HORIZONTAL', 'new DoubleVector(viewUp),scale,1,30.0', 'double[] viewDirection=stillDirection(id),viewUp=stillUp(id);',
                      'setProjectionModeToParallel()', 'acceptImage(image,BOTTOM_GATE_LEGEND_X)', '"Solution changed"'):
            self.assertIn(check, bottom)
        self.assertIsNone(re.search(r'\b(?:original|saved|savedQuantity|scalar|display)\.(?:set\w+|copyProperties)\s*\(', bottom))
        self.assertIsNone(re.search(r'\.(?:saveState|run|step|clearSolution|initializeSolution|generateVolumeMesh)\s*\(', java))
        rule = java[java.index('private static Displayer savedWallShear'):java.index('private static Object finiteOrText')]
        steps = ['if(builtIn==null)throw', 'if(candidates.isEmpty())throw', 'List<Displayer> pool=preferred.isEmpty()?candidates:preferred',
                 'if(magnitudeColoured(c))earlier.add(c);', 'List<Displayer> chosen=earlier.isEmpty()?pool:earlier;', 'if(chosen.size()==1)return chosen.get(0);',
                 'if(!sameWallShearLook(chosen.get(0),c))throw']
        self.assertEqual([rule.index(s) for s in steps], sorted(rule.index(s) for s in steps))
        self.assertIn('saved-scene-metadata.txt lists every saved scene', rule)
        # Only what the still copies is compared: colour map, reversal and LIC settings.
        look = java[java.index('  private static boolean sameWallShearLook('):java.index('  private static boolean magnitudeColoured(')]
        self.assertIn('getLookupTable().equals(', look); self.assertIn('getLutReverse()==', look); self.assertIn('equivalentLic(a,b)', look)
        for unused in ('savedMin', 'savedMax', 'getUnits', 'surfaceField', 'getInputParts', 'getFillModeEnum'):
            self.assertNotIn(unused, look)
        self.assertNotIn('equivalentSurface', java)
        # The wall shear field is the solver's built-in vector found by its internal function name and matched as that
        # object; no presentation name is read when deciding, so a look-alike named field cannot pass.
        match = java[java.index('private static FieldFunction builtInWallShear('):java.index('private static String describeSurface')]
        for check in ('getFieldFunctionManager().getFunction(WALL_SHEAR_FUNCTION)', 'root instanceof UserFieldFunction',
                      '!WALL_SHEAR_FUNCTION.equals(root.getFunctionName())', 'builtIn.equals(magnitude.getRootFunction())'):
            self.assertIn(check, match)
        self.assertNotIn('getPresentationName', match)
        self.assertNotIn('BOTTOM_WALL_SHEAR_SCENE', match)
        self.assertIn('builtInWallShear=wallShear?builtInWallShear(sim):null;', bottom)
        self.assertIn('"built_in_wall_shear",builtInWallShear==null?null:', bottom)
        self.assertIn('if(env("AERO_SWEEP_ID").equals(BOTTOM_PRESSURE)||env("AERO_SWEEP_ID").equals(BOTTOM_WALL_SHEAR)||', java)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_skin_friction_references_take_air_speed_and_the_fluid_density(self):
        # The STAR-free part of the skin friction colouring (the team, 2026-11-27), compiled from the macro itself: |Air_Speed|
        # as the reference speed (anything but a finite positive 3-vector fails this target), the fluid density on the car
        # as the reference density (one value when constant, else the area average) and the Pressure Coefficient warning.
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helpers = java[java.index('  // Skin friction coefficient (the team, 2026-11-27)'):java.index('  // End skin friction STAR-free helpers')]
        dot = re.search(r'  private static double dot\(.*\n', java).group(0)
        main = r"""
  static String speed(double[] v){try{return String.valueOf(skinFrictionSpeed(v));}catch(IllegalStateException e){return "FAIL "+e.getMessage();}}
  static String density(double m,double a,double b,double c){try{return Arrays.toString(skinFrictionDensity(m,a,b,c));}catch(IllegalStateException e){return "FAIL "+e.getMessage();}}
  public static void main(String[] args){
    System.out.println(speed(new double[]{-110/3.6,0,0}));
    System.out.println(speed(new double[]{-50/3.6,0,0}));
    System.out.println(speed(new double[]{3,4,0}));
    System.out.println(speed(null));
    System.out.println(speed(new double[]{-1,0}));
    System.out.println(speed(new double[]{Double.NaN,0,0}));
    System.out.println(speed(new double[]{0,0,0}));
    System.out.println(density(Double.NaN,1.225,1.225,1.22500000000008));
    System.out.println(density(Double.NaN,1.1,1.3,1.2));
    System.out.println(density(Double.NaN,0,1.225,1.2));
    System.out.println(density(Double.NaN,1.225,Double.NaN,1.225));
    // Review of #297: a sim with imperial preferred units reports Density in lb/ft^3 (1 lb/ft^3 = 16.018463 kg/m^3).
    Units lbft3=new Units("lb/ft^3",16.018463373960138);
    double lb=1.225/16.018463373960138;
    System.out.println(density(1.225,reportSi("Density",lb,lbft3),reportSi("Density",lb,lbft3),reportSi("Density",lb,lbft3)));
    System.out.println(density(1.225,lb,lb,lb));
    System.out.println(density(Double.NaN,reportSi("Density",lb,lbft3),reportSi("Density",lb,lbft3),reportSi("Density",lb,lbft3)));
    try{reportSi("Density",1,null);}catch(IllegalStateException e){System.out.println("FAIL "+e.getMessage());}
    System.out.println(skinFrictionDensityWarning(1.225,1.225));
    System.out.println(skinFrictionDensityWarning(1.23,1.225));
    System.out.println(skinFrictionDensityWarning(1.0,1.225));
    System.out.println(skinFrictionDensityWarning(Double.NaN,1.225));
  }
"""
        units = ('class Units { final String name; final double conversion; Units(String name,double conversion){this.name=name;this.conversion=conversion;}\n'
                 '  double convertInput(double value){return value*conversion;} String getPresentationName(){return name;} }\n')
        source = 'import java.util.*;\n' + units + 'public class SkinFriction {\n' + helpers + dot + main + '}\n'
        lines = run_java(self.root / 'skin-friction', {'SkinFriction': source})['SkinFriction'].splitlines()
        self.assertAlmostEqual(float(lines[0]), 30.555555555555557, places=12)
        self.assertAlmostEqual(float(lines[1]), 13.88888888888889, places=12)
        self.assertEqual(lines[2:7], ['5.0', 'FAIL Skin friction coefficient needs Air_Speed as a 3-component vector; found null',
                                      'FAIL Skin friction coefficient needs Air_Speed as a 3-component vector; found [-1.0, 0.0]',
                                      'FAIL Skin friction coefficient needs a finite Air_Speed; found [NaN, 0.0, 0.0] m/s',
                                      'FAIL Skin friction coefficient needs a positive |Air_Speed|; found 0.0 m/s'])
        self.assertEqual(lines[7], '[1.225, Density on the car surfaces is one value (material not read as constant-density)]')
        self.assertEqual(lines[8], '[1.2, density not constant: area average of Density on the car surfaces (1.1 to 1.3 kg/m^3)]')
        self.assertTrue(lines[9].startswith('FAIL Density on the car surfaces must be finite and positive') and lines[10].startswith('FAIL Density'))
        # lb/ft^3 reports converted to SI agree with the constant-density material; unconverted (the 54bd476 bug, Cf about 16x
        # too high) they are refused against the material, and without a material they still come out in kg/m^3.
        self.assertTrue(lines[11].startswith('[1.225, constant-density material value (Density on the car surfaces agrees: 1.22'), lines[11])
        self.assertTrue(lines[12].startswith('FAIL Constant-density material 1.225 kg/m^3 disagrees with Density on the car surfaces (0.0764'), lines[12])
        self.assertAlmostEqual(float(lines[13][1:lines[13].index(',')]), 1.225, places=12)
        self.assertEqual(lines[14], 'FAIL Density report has no units')
        self.assertEqual(lines[15:17], ['null', 'null'])
        self.assertEqual(lines[17], 'saved Pressure Coefficient reference density 1.0 kg/m^3 differs from the fluid density 1.225 kg/m^3 by more '
                                    'than 0.5%; the skin friction coefficient uses the fluid density')
        self.assertTrue(lines[18].startswith('saved Pressure Coefficient reference density NaN kg/m^3 differs'))
        # Reports are set to kg/m^3 before they are evaluated and read in SI through their own units; the constant density is
        # read from the material itself.
        report = java[java.index('  private static double carReport('):java.index('  private static double materialDensity(')]
        order = ['report.setUnits(kgm3);', 'if(!kgm3.equals(report.getUnits()))throw', 'return reportSi("Density",report.getReportMonitorValue(),report.getUnits());']
        self.assertEqual([report.index(t) for t in order], sorted(report.index(t) for t in order))
        material = java[java.index('  private static double materialDensity('):java.index('  // Sets the built-in Skin Friction Coefficient')]
        for check in ('hasModel(star.material.SingleComponentGasModel.class)', 'getMaterialProperty(star.flow.ConstantDensityProperty.class)',
                      'instanceof star.material.ConstantMaterialPropertyMethod constant?constant.getQuantity().getSIValue():Double.NaN'):
            self.assertIn(check, material)
        # The STAR side: Air_Speed read in SI and any failure named for the skin friction coefficient, the references set
        # on the private copy and read back, the density from Density on all car surfaces (rear wing stills too), the
        # saved Pressure Coefficient reference only compared, never used.
        star = java[java.index('  private static Map<String,Object> skinFrictionReferences('):java.index('  private static star.flow.SkinFrictionCoefficientFunction builtInSkinFriction(')]
        for check in ('catch(RuntimeException missing){throw new IllegalStateException("Skin friction coefficient needs the global parameter Air_Speed: "+missing.getMessage(),missing);}',
                      'double speed=skinFrictionSpeed(air);', 'getFunction("Density")', 'double material=materialDensity(carRegion);',
                      'skinFrictionDensity(material,carReport(sim,volume,star.base.report.MinReport.class,density,car)', '"material_density_kg_m3",finiteOrText(material)',
                      'carReport(sim,volume,star.base.report.AreaAverageReport.class,density,car)',
                      'cf.getReferenceDensity().setValueAndUnits(rho,', 'cf.getReferenceVelocity().setValueAndUnits(speed,',
                      'Skin Friction Coefficient references did not take', 'skinFrictionDensityWarning(savedCp,rho)'):
            self.assertIn(check, star)
        self.assertNotIn('savedCp,', star[:star.index('double rho=')])
        bottom = java[java.index('private void exportBottom'):java.index('private void exportStills')]
        self.assertIn('Map<String,Object> friction=wallShear?skinFrictionReferences(sim,volume,carRegion,car,cf):null;', bottom)
        self.assertLess(bottom.index('skinFrictionReferences(sim,volume,carRegion,car,cf)'), bottom.index('createScene("Private bottom still "+id)'))
        # Review of #297: after the print, what the displayer drew is read back and checked, then written beside the image's
        # SHA-256 in the stills manifest (the operator and the publisher check it against render-config).
        order = ['scene.printAndWait(', 'drawnColour=drawnSkinFriction(lic,cf,friction);', 'acceptImage(image,BOTTOM_GATE_LEGEND_X)',
                 '"sha256",sha(Files.readAllBytes(image)),"colour",drawnColour)', 'out.resolve("stills-manifest.json")']
        self.assertEqual([bottom.index(t) for t in order], sorted(bottom.index(t) for t in order))
        drawn = java[java.index('  private Map<String,Object> drawnSkinFriction('):java.index('  private static star.flow.SkinFrictionCoefficientFunction builtInSkinFriction(')]
        for check in ('ColoringScalarDisplayQuantity colour=lic.getColoringScalar();Legend legend=lic.getLegend();FieldFunction field=colour.getFieldFunction();',
                      'dimensionless("Drawn skin friction coefficient",field,colour.getUnits());', 'lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR||!cf.equals(field)',
                      'range[0]!=WSS_CF_MIN||range[1]!=WSS_CF_MAX', 'colour.getClipEnum()!=ClipMode.NONE', 'legend.getNumberOfLabels()!=WSS_CF_LABELS',
                      '!WSS_CF_FORMAT.equals(legend.getLabelFormat())', '!WSS_CF_TITLE.equals(field.getPresentationName())',
                      'cf.getReferenceDensity().getSIValue()!=(Double)friction.get("reference_density_kg_m3")',
                      'cf.getReferenceVelocity().getSIValue()!=(Double)friction.get("reference_velocity_m_s")',
                      'throw new IllegalStateException("The printed wall shear still is not the Skin Friction Coefficient the render config records: "'):
            self.assertIn(check, drawn)
        lookup = java[java.index('  private static star.flow.SkinFrictionCoefficientFunction builtInSkinFriction('):]
        self.assertIn('field.getClass()!=star.flow.SkinFrictionCoefficientFunction.class||!WSS_CF_FUNCTION.equals(field.getFunctionName())', lookup[:lookup.index('\n  }\n')])

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_wall_shear_selection_rejects_look_alike_named_fields_and_draws_lic(self):
        # The macro's own selection helpers, compiled against minimal stand-ins for the STAR classes they touch (identity
        # equals, as STAR objects): only the solver's built-in WallShearStress vector, or its magnitude, passes; a vector
        # displayer of it passes however it is coloured, since the still always colours by the Skin Friction Coefficient.
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        constant = re.search(r'  private static final String BOTTOM_WALL_SHEAR_SCENE=.*\n', java).group(0)
        helpers = (java[java.index('  private static FieldFunction builtInWallShear('):java.index('  // A saved scalar or vector displayer read as one')] +
                   java[java.index('  private static DisplayQuantity savedQuantity('):java.index('  private static boolean wallShearSource(')] +
                   java[java.index('  private static boolean wallShearSource('):java.index('  // End wall shear LIC helpers')] +
                   re.search(r'  private static Map<String,Object> map\(.*\n', java).group(0))
        stubs = '''
class FieldFunction { final String function, name; FieldFunction magnitude;
  FieldFunction(String function,String name){this.function=function;this.name=name;}
  String getFunctionName(){return function;} String getPresentationName(){return name;}
  FieldFunction getMagnitudeFunction(){if(magnitude==null)throw new RuntimeException("not a vector");return magnitude;} }
class UserFieldFunction extends FieldFunction { UserFieldFunction(String function,String name){super(function,name);} }
class VectorMagnitudeFieldFunction extends FieldFunction { final FieldFunction root;
  VectorMagnitudeFieldFunction(FieldFunction root){super(root.getFunctionName()+"::Magnitude",root.getPresentationName()+": Magnitude");this.root=root;root.magnitude=this;}
  FieldFunction getRootFunction(){return root;} }
class FieldFunctionManager { final Map<String,FieldFunction> functions=new HashMap<>(); final boolean nullWhenMissing;
  FieldFunctionManager(boolean nullWhenMissing){this.nullWhenMissing=nullWhenMissing;}
  FieldFunction getFunction(String function){FieldFunction f=functions.get(function);if(f==null&&!nullWhenMissing)throw new RuntimeException("no "+function);return f;} }
class Simulation { final FieldFunctionManager manager; Simulation(FieldFunctionManager manager){this.manager=manager;} FieldFunctionManager getFieldFunctionManager(){return manager;} }
enum VectorColorMode {VECTOR,SCALAR}
enum AutoRangeMode {NONE,BOTH,MIN,MAX}
// Selection stand-ins: shared units and colour map objects (identity equals, as STAR), so candidates differ only where a case says.
class Units { String getPresentationName(){return "Pa";} static final Units PA=new Units(); }
class LookupTable { String getPresentationName(){return "blue-red";} static final LookupTable MAP=new LookupTable(); }
class Legend { LookupTable getLookupTable(){return LookupTable.MAP;} boolean getLutReverse(){return false;} }
class Scene { final String name; Scene(String name){this.name=name;} String getPresentationName(){return name;} }
class PartGroup { final List<Object> objects; PartGroup(List<Object> objects){this.objects=objects;} List<Object> getObjects(){return objects;} }
enum ScalarFillMode {NODE_FILLED,CELL_FILLED}
class Displayer { Scene scene=new Scene("Other");String name="D";final Legend legend=new Legend();final PartGroup parts=new PartGroup(List.of("car"));
  Scene getScene(){return scene;} String getPresentationName(){return name;} PartGroup getInputParts(){return parts;} Legend getLegend(){return legend;}
  Displayer in(String scene,String name){this.scene=new Scene(scene);this.name=name;return this;} }
class ScalarPhysicalQuantity { final double si; ScalarPhysicalQuantity(double si){this.si=si;} double getSIValue(){return si;} }
abstract class DisplayQuantity { final FieldFunction field; ScalarPhysicalQuantity min=new ScalarPhysicalQuantity(0),max=new ScalarPhysicalQuantity(2);
  AutoRangeMode auto=AutoRangeMode.NONE; boolean overridden; double[] override;
  DisplayQuantity(FieldFunction field){this.field=field;} FieldFunction getFieldFunction(){return field;} AutoRangeMode getAutoRangeEnum(){return auto;}
  Units getUnits(){return Units.PA;}
  ScalarPhysicalQuantity getMinimumValue(){return min;} ScalarPhysicalQuantity getMaximumValue(){return max;}
  // As STAR 20.04.007: the SI values of the saved minimum and maximum, unless a case makes it disagree.
  double[] getRange(){return overridden?override:new double[]{min.getSIValue(),max.getSIValue()};} }
class ScalarDisplayQuantity extends DisplayQuantity { ScalarDisplayQuantity(FieldFunction field){super(field);}
  double getRangeMin(){return min.getSIValue();} double getRangeMax(){return max.getSIValue();} }
// STAR 20.04.007 bytecode: getMinMagnitude() and getMaxMagnitude() both read getMinimumValue().
class VectorDisplayQuantity extends DisplayQuantity { VectorDisplayQuantity(FieldFunction field){super(field);}
  double getMinMagnitude(){return min.getSIValue();} double getMaxMagnitude(){return min.getSIValue();} }
class ScalarDisplayer extends Displayer { final ScalarDisplayQuantity q; ScalarDisplayer(FieldFunction f){q=new ScalarDisplayQuantity(f);} ScalarDisplayQuantity getScalarDisplayQuantity(){return q;}
  ScalarFillMode getFillModeEnum(){return ScalarFillMode.NODE_FILLED;} }
enum VectorDisplayMode {VECTOR_DISPLAY_MODE_GLYPH,VECTOR_DISPLAY_MODE_LIC}
// STAR 20.04.007 LICSettings (javap): three visual settings, each declared StarBeanBounded [0, 1] (Intensity, NoiseFrequency,
// LineLength), plus the deprecated stored AppendData flag; the other getters are constants. The no-argument defaults are
// in-bounds stand-in values, not STAR's (its server defaults are not in the jar). A frozen one ignores sets.
class LICSettings { double intensity=1,noise=.5,length=.5; boolean append,frozen;
  LICSettings(){} LICSettings(double intensity,double noise,double length){this.intensity=intensity;this.noise=noise;this.length=length;}
  LICSettings(double intensity,double noise,double length,boolean append){this(intensity,noise,length);this.append=append;}
  boolean getAppendData(){return append;}
  double getIntensity(){return intensity;} void setIntensity(double v){if(!frozen)intensity=v;}
  double getNoiseFrequency(){return noise;} void setNoiseFrequency(double v){if(!frozen)noise=v;}
  double getLineLength(){return length;} void setLineLength(double v){if(!frozen)length=v;} }
class VectorDisplayer extends Displayer { final VectorDisplayQuantity q; final VectorColorMode mode;
  VectorDisplayMode display=VectorDisplayMode.VECTOR_DISPLAY_MODE_GLYPH; LICSettings lic=new LICSettings();
  VectorDisplayer(FieldFunction f,VectorColorMode mode){q=new VectorDisplayQuantity(f);this.mode=mode;}
  VectorDisplayer(FieldFunction f,VectorDisplayMode display,LICSettings lic){this(f,VectorColorMode.VECTOR);this.display=display;this.lic=lic;}
  VectorDisplayer(FieldFunction f,VectorColorMode mode,VectorDisplayMode display,LICSettings lic){this(f,mode);this.display=display;this.lic=lic;}
  VectorDisplayQuantity getVectorDisplayQuantity(){return q;} VectorColorMode getVectorColorModeEnum(){return mode;}
  VectorDisplayMode getDisplayModeEnum(){return display;} LICSettings getLICSettings(){return lic;} }
'''
        main = '''
    FieldFunctionManager m=new FieldFunctionManager(false);
    FieldFunction wss=new FieldFunction("WallShearStress","Wall Shear Stress");new VectorMagnitudeFieldFunction(wss);
    // Look-alikes: a pressure-derived user scalar and a user vector, both presented as "Wall Shear Stress" (Pa).
    FieldFunction scalarLike=new UserFieldFunction("UserWallShear","Wall Shear Stress");
    FieldFunction vectorLike=new UserFieldFunction("UserWallShearVector","Wall Shear Stress");new VectorMagnitudeFieldFunction(vectorLike);
    m.functions.put("WallShearStress",wss);m.functions.put("UserWallShear",scalarLike);m.functions.put("UserWallShearVector",vectorLike);
    FieldFunction builtIn=builtInWallShear(new Simulation(m));
    System.out.println("builtin "+(builtIn==wss));
    Object[][] cases={{"scalar of built-in magnitude",new ScalarDisplayer(wss.getMagnitudeFunction())},
      {"vector of built-in coloured by magnitude",new VectorDisplayer(wss,VectorColorMode.VECTOR)},
      {"vector of built-in coloured by a scalar",new VectorDisplayer(wss,VectorColorMode.SCALAR)},
      {"scalar of built-in vector itself",new ScalarDisplayer(wss)},
      {"look-alike named scalar",new ScalarDisplayer(scalarLike)},
      {"look-alike named vector",new VectorDisplayer(vectorLike,VectorColorMode.VECTOR)},
      {"look-alike vector magnitude",new ScalarDisplayer(vectorLike.getMagnitudeFunction())}};
    for(Object[] c:cases)System.out.println(c[0]+"="+wallShearSource((Displayer)c[1],builtIn));
    // A user field function that claims the internal name, a sim without it (thrown or null), and a scalar built-in.
    FieldFunctionManager claimed=new FieldFunctionManager(false);claimed.functions.put("WallShearStress",new UserFieldFunction("WallShearStress","Wall Shear Stress"));
    FieldFunctionManager scalar=new FieldFunctionManager(false);scalar.functions.put("WallShearStress",new FieldFunction("WallShearStress","Wall Shear Stress"));
    for(FieldFunctionManager none:new FieldFunctionManager[]{claimed,new FieldFunctionManager(false),new FieldFunctionManager(true),scalar})
      System.out.println("absent "+(builtInWallShear(new Simulation(none))==null)+" "+wallShearSource(new ScalarDisplayer(scalarLike),builtInWallShear(new Simulation(none))));
    // #227 LIC: copy a saved LIC displayer's three visual settings (a saved intensity above 0.5 capped there), else set
    // LIC explicitly; every value checked against STAR's declared [0, 1] bounds; then the mode re-read after the print.
    LICSettings frozen=new LICSettings();frozen.frozen=true;
    LICSettings outOfBounds=new LICSettings(1,2,.5);
    VectorDisplayMode LIC=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC,GLYPH=VectorDisplayMode.VECTOR_DISPLAY_MODE_GLYPH;
    Object[][] lics={{"saved LIC",new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,.6)),new LICSettings()},
      {"saved LIC at the cap",new VectorDisplayer(wss,LIC,new LICSettings(.5,.4,.6)),new LICSettings()},
      {"saved LIC above the cap",new VectorDisplayer(wss,LIC,new LICSettings(.7,.4,.6,true)),new LICSettings()},
      {"saved LIC zero noise and length",new VectorDisplayer(wss,LIC,new LICSettings(.3,0,0)),new LICSettings()},
      {"saved LIC unit noise and length",new VectorDisplayer(wss,LIC,new LICSettings(.3,1,1)),new LICSettings()},
      {"saved glyphs",new VectorDisplayer(wss,GLYPH,new LICSettings(.3,.4,.6)),new LICSettings()},
      {"saved scalar",new ScalarDisplayer(wss.getMagnitudeFunction()),new LICSettings()},
      {"saved LIC grey only",new VectorDisplayer(wss,LIC,new LICSettings(1,.4,.6)),new LICSettings()},
      {"saved LIC no streaks",new VectorDisplayer(wss,LIC,new LICSettings(0,.4,.6)),new LICSettings()},
      {"saved LIC noise above 1",new VectorDisplayer(wss,LIC,new LICSettings(.3,1.5,.6)),new LICSettings()},
      {"saved LIC negative length",new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,-.1)),new LICSettings()},
      {"saved LIC NaN noise",new VectorDisplayer(wss,LIC,new LICSettings(.3,Double.NaN,.6)),new LICSettings()},
      {"explicit with out-of-bounds STAR noise",new VectorDisplayer(wss,GLYPH,new LICSettings()),outOfBounds},
      {"saved LIC copy ignored",new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,.6)),frozen},
      {"explicit intensity ignored",new VectorDisplayer(wss,GLYPH,new LICSettings()),frozen}};
    for(Object[] c:lics){
      String result;
      try {result=wallShearLic((Displayer)c[1],(LICSettings)c[2]).toString();}
      catch(IllegalStateException e){String why=e.getMessage();result="rejected "+(why.contains("strictly between 0")?why.substring(0,why.indexOf(' '))+" intensity":why.contains("within STAR's [0, 1] bounds")?why.substring(0,why.indexOf(' '))+" noise or length":why.contains("did not copy")?"not copied":why.contains("did not take")?"not taken":why);}
      System.out.println(c[0]+"="+result);
    }
    // #227 selection with no candidate in the Wall Shear Stress scene (Sol's counterexample): candidates equal in every
    // colouring property but not in display mode or a stored LIC setting are ambiguous in either order, and the error
    // lists each with those values; glyph candidates are equivalent whatever their unused LIC settings.
    Displayer lic3=new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,.6)).in("Surface A","LIC 0.3"),lic7=new VectorDisplayer(wss,LIC,new LICSettings(.7,.4,.6)).in("Surface B","LIC 0.7");
    Displayer lic3again=new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,.6)).in("Surface C","LIC 0.3 again");
    Displayer noise=new VectorDisplayer(wss,LIC,new LICSettings(.3,.9,.6)).in("Surface D","noise .9"),length=new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,.2)).in("Surface E","length .2");
    Displayer append=new VectorDisplayer(wss,LIC,new LICSettings(.3,.4,.6,true)).in("Surface F","append");
    Displayer glyph3=new VectorDisplayer(wss,GLYPH,new LICSettings(.3,.4,.6)).in("Surface G","glyphs"),glyph7=new VectorDisplayer(wss,GLYPH,new LICSettings(.7,.4,.6)).in("Surface H","glyphs again");
    Displayer preferred=new VectorDisplayer(wss,LIC,new LICSettings(.7,.4,.6)).in(BOTTOM_WALL_SHEAR_SCENE,"preferred");
    // Review of #297: the saved scene keeps its magnitude-coloured displayer beside a Cf-coloured copy (other LIC settings).
    // The earlier source wins, in either order; only candidates of one kind must agree on what the still copies.
    Displayer magnitude=new VectorDisplayer(wss,LIC,new LICSettings(.25,.5,.5)).in(BOTTOM_WALL_SHEAR_SCENE,"Vector 1");
    Displayer cfCopy=new VectorDisplayer(wss,VectorColorMode.SCALAR,LIC,new LICSettings(.4,.5,.5)).in(BOTTOM_WALL_SHEAR_SCENE,"Cf copy");
    Displayer cfCopyAgain=new VectorDisplayer(wss,VectorColorMode.SCALAR,LIC,new LICSettings(.4,.5,.5)).in(BOTTOM_WALL_SHEAR_SCENE,"Cf copy again");
    Displayer cfCopyOther=new VectorDisplayer(wss,VectorColorMode.SCALAR,LIC,new LICSettings(.2,.5,.5)).in(BOTTOM_WALL_SHEAR_SCENE,"Cf copy other");
    Object[][] selections={{"intensity 0.3 then 0.7",List.of(lic3,lic7)},{"intensity 0.7 then 0.3",List.of(lic7,lic3)},
      {"noise differs",List.of(lic3,noise)},{"length differs",List.of(length,lic3)},{"append differs",List.of(lic3,append)},
      {"LIC then glyphs",List.of(lic3,glyph3)},{"glyphs then LIC",List.of(glyph3,lic3)},
      {"equal LIC",List.of(lic3,lic3again)},{"glyphs with unused LIC settings",List.of(glyph3,glyph7)},{"preferred scene",List.of(lic3,preferred,lic7)},
      {"magnitude beside a Cf copy",List.of(magnitude,cfCopy)},{"Cf copy beside magnitude",List.of(cfCopy,magnitude)},{"only a Cf copy",List.of(cfCopy)},
      {"two Cf copies alike",List.of(cfCopy,cfCopyAgain)},{"two Cf copies differ",List.of(cfCopy,cfCopyOther)}};
    for(Object[] c:selections){
      @SuppressWarnings("unchecked") List<Displayer> list=(List<Displayer>)c[1];String result;
      try {result="selected "+savedWallShear(list,wss).getPresentationName();}
      catch(IllegalStateException e){String why=e.getMessage();result=why.startsWith("No "+BOTTOM_WALL_SHEAR_SCENE+" scene and saved Wall Shear Stress displayers differ: ")?"rejected ambiguous":
        why.startsWith("Several Wall Shear Stress displayers in "+BOTTOM_WALL_SHEAR_SCENE+" differ: ")?"rejected several differ":why;}
      System.out.println(c[0]+"="+result);
    }
    try {savedWallShear(List.of(lic3,lic7),wss);} catch(IllegalStateException e){System.out.println(e.getMessage());}
    for(VectorDisplayMode printed:new VectorDisplayMode[]{LIC,GLYPH,null}){
      String result;
      try {result=licAfterPrint(printed);} catch(IllegalStateException e){result="rejected "+e.getMessage();}
      System.out.println("after print "+printed+"="+result);
    }
'''
        source = ('import java.util.*;\n' + stubs + 'public class WallShear {\n' + constant + helpers +
                  '  public static void main(String[] args){' + main + '  }\n}\n')
        lines = run_java(self.root / 'wall-shear', {'WallShear': source})['WallShear'].splitlines()

        def saved_lic(applied, saved, capped, noise, length, append):
            rule = ('copied from the saved LIC displayer' if capped == 'false' else
                    'copied from the saved LIC displayer, except its intensity %r, capped to 0.5 so the surface colour does not fade' % saved)
            return ('{wss_display_mode=VECTOR_DISPLAY_MODE_LIC, wss_display_mode_source=saved, wss_lic={intensity=%r, saved_intensity=%r, '
                    'intensity_capped=%s, intensity_max=0.5, noise_frequency=%r, line_length=%r, append_data=false, saved_append_data=%s, '
                    'set=[intensity, noise_frequency, line_length], rule=%s}}' % (applied, saved, capped, noise, length, append, rule))
        explicit = ('{wss_display_mode=VECTOR_DISPLAY_MODE_LIC, wss_display_mode_source=explicit, wss_lic={intensity=0.5, saved_intensity=null, '
                    'intensity_capped=false, intensity_max=0.5, noise_frequency=0.5, line_length=0.5, append_data=false, saved_append_data=null, '
                    "set=[intensity], rule=LIC set explicitly; intensity 0.5, STAR's own noise frequency and line length}}")
        self.assertEqual(lines, ['builtin true',
                                 'scalar of built-in magnitude=true', 'vector of built-in coloured by magnitude=true',
                                 'vector of built-in coloured by a scalar=true', 'scalar of built-in vector itself=false',
                                 'look-alike named scalar=false', 'look-alike named vector=false', 'look-alike vector magnitude=false'] +
                         ['absent true false'] * 4 +
                         [*[name + '=' + lic for name, lic in (
                              ('saved LIC', saved_lic(0.3, 0.3, 'false', 0.4, 0.6, 'false')),
                              ('saved LIC at the cap', saved_lic(0.5, 0.5, 'false', 0.4, 0.6, 'false')),
                              ('saved LIC above the cap', saved_lic(0.5, 0.7, 'true', 0.4, 0.6, 'true')),
                              ('saved LIC zero noise and length', saved_lic(0.3, 0.3, 'false', 0.0, 0.0, 'false')),
                              ('saved LIC unit noise and length', saved_lic(0.3, 0.3, 'false', 1.0, 1.0, 'false')),
                              ('saved glyphs', explicit), ('saved scalar', explicit))],
                          'saved LIC grey only=rejected Saved intensity', 'saved LIC no streaks=rejected Saved intensity',
                          'saved LIC noise above 1=rejected Saved noise or length', 'saved LIC negative length=rejected Saved noise or length',
                          'saved LIC NaN noise=rejected Saved noise or length',
                          'explicit with out-of-bounds STAR noise=rejected Applied noise or length',
                          'saved LIC copy ignored=rejected not copied', 'explicit intensity ignored=rejected not taken',
                          'intensity 0.3 then 0.7=rejected ambiguous', 'intensity 0.7 then 0.3=rejected ambiguous',
                          'noise differs=rejected ambiguous', 'length differs=rejected ambiguous', 'append differs=rejected ambiguous',
                          'LIC then glyphs=rejected ambiguous', 'glyphs then LIC=rejected ambiguous',
                          'equal LIC=selected LIC 0.3', 'glyphs with unused LIC settings=selected glyphs', 'preferred scene=selected preferred',
                          'magnitude beside a Cf copy=selected Vector 1', 'Cf copy beside magnitude=selected Vector 1', 'only a Cf copy=selected Cf copy',
                          'two Cf copies alike=selected Cf copy', 'two Cf copies differ=rejected several differ',
                          'No Wall Shear Stress scene and saved Wall Shear Stress displayers differ: ['
                          'Surface A/LIC 0.3 [VectorDisplayer] units=Pa range=0.0,2.0 auto=NONE colourmap=blue-red reverse=false '
                          'display=VECTOR_DISPLAY_MODE_LIC lic intensity=0.3 noise=0.4 length=0.6 append=false, '
                          'Surface B/LIC 0.7 [VectorDisplayer] units=Pa range=0.0,2.0 auto=NONE colourmap=blue-red reverse=false '
                          'display=VECTOR_DISPLAY_MODE_LIC lic intensity=0.7 noise=0.4 length=0.6 append=false]',
                          'after print VECTOR_DISPLAY_MODE_LIC=VECTOR_DISPLAY_MODE_LIC',
                          'after print VECTOR_DISPLAY_MODE_GLYPH=rejected Wall shear still display mode after the print is VECTOR_DISPLAY_MODE_GLYPH, not Line Integral Convolution (#227)',
                          'after print null=rejected Wall shear still display mode after the print is null, not Line Integral Convolution (#227)'])

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_bottom_camera_and_legend_match_python_reference(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        lower, upper = UC27_CAR
        car = 'new double[]{%r,%r,%r},new double[]{%r,%r,%r}' % (*lower, *upper)
        main = ('    System.out.println(json(bottomCamera(%s,10)));\n' % car +
                ''.join('    System.out.println(json(bottomLegend("%s",7,"%%.0f")));\n' % t for t in UC27_BOTTOM_TITLES) +
                '    try{bottomLegend("%s",7,"%%.0f");System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n' % ('W' * 200) +
                '    try{bottomWallShear("streamline-stills");System.out.println("accepted");}catch(IllegalArgumentException e){System.out.println(e.getMessage());}\n')
        failing = '    try{bottomLegend("Pressure (Pa)",7,"%.0f");System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n'
        output = run_java(self.root / 'bottom', {
            'Bottom': stills_helpers(java, 'Bottom', main),
            'HighLegend': stills_helpers(java, 'HighLegend', failing, [('BOTTOM_LEGEND_Y=.05', 'BOTTOM_LEGEND_Y=.10')]),
            'LowFrame': stills_helpers(java, 'LowFrame', failing, [('BOTTOM_BOTTOM=.25', 'BOTTOM_BOTTOM=.10')]),
            'TriadLegend': stills_helpers(java, 'TriadLegend', failing, [('BOTTOM_LEGEND_X=.30', 'BOTTOM_LEGEND_X=.05')])})
        lines = output['Bottom'].splitlines()
        camera, expected = json.loads(lines[0]), bottom_camera(lower, upper)
        for key in ('parallel_scale', 'focal', 'car_fill', 'screen_right', 'screen_up', 'car_frame'):
            actual = camera[{'focal': 'camera_focal', 'screen_right': 'screen_right_xyz', 'screen_up': 'screen_up_xyz',
                             'car_frame': 'car_frame_x0_x1_y0_y1'}.get(key, key)]
            for a, b in zip(actual if isinstance(actual, list) else [actual], expected[key] if isinstance(expected[key], list) else [expected[key]]):
                self.assertAlmostEqual(a, b, places=9, msg=key)
        # UC27 from below: nose (+X) right, outer side (-Y) up; the car's length binds and fills 96% of the width.
        self.assertEqual((camera['fit_binding'], expected['fit_binding']), ('car_width', 'car_width'))
        self.assertEqual(camera['screen_right_xyz'], [1.0, 0.0, 0.0])
        self.assertEqual(camera['screen_up_xyz'], [0.0, -1.0, 0.0])
        self.assertAlmostEqual(camera['car_fill'][0], 0.96, places=12)
        self.assertGreater(camera['car_fill'][1], 0.4)
        frame = camera['car_frame_x0_x1_y0_y1']
        self.assertAlmostEqual(frame[0], 0.02, places=12); self.assertAlmostEqual(frame[1], 0.98, places=12)
        self.assertGreater(frame[2], builder.BOTTOM_FRAMING['frame_y'][0]); self.assertLess(frame[3], builder.BOTTOM_FRAMING['frame_y'][1])
        self.assertEqual(camera['camera_up'], [0.0, -1.0, 0.0])
        self.assertAlmostEqual(camera['camera_eye'][2], camera['camera_focal'][2] - 10, places=9)
        for line, title in zip(lines[1:3], UC27_BOTTOM_TITLES):
            layout = json.loads(line)
            for a, b in zip(layout['box_x0_x1_y0_y1'], bottom_legend_box(title)):
                self.assertAlmostEqual(a, b, places=12)
            box = layout['box_x0_x1_y0_y1']
            self.assertLessEqual(box[3], builder.BOTTOM_LEGEND['gate_band_top'])
            self.assertFalse(boxes_overlap(box, builder.BOTTOM_LEGEND['triad_box_x0_x1_y0_y1']))
            self.assertFalse(boxes_overlap(box, builder.BOTTOM_FRAMING['frame_x'] + builder.BOTTOM_FRAMING['frame_y']))
            self.assertEqual((layout['orientation'], layout['title'], layout['labels']), ('horizontal', title, 7))
        self.assertTrue(lines[3].startswith('Bottom still legend leaves the image'))
        self.assertTrue(lines[4].startswith('Unsupported bottom stills target'))
        self.assertTrue(output['HighLegend'].startswith('Bottom still legend reaches the sampled scene'))
        self.assertTrue(output['LowFrame'].startswith('Bottom still legend overlaps the car frame'))
        self.assertTrue(output['TriadLegend'].startswith('Bottom still legend overlaps the axis triad'))

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_bottom_stills_mirror_a_half_car_and_frame_both_halves(self):
        # UC27 is a half-car model: its raw car bounds stop at y=0 (upper y ~1e-11), so the bottom stills showed one half
        # only. The macro's own helper decides the shown extent; the camera then fits both halves.
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        lower, upper = UC27_CAR
        def car(lo, hi):
            return 'new double[]{%r,%r,%r},new double[]{%r,%r,%r}' % (*lo, *hi)
        cases = [(lower, upper), ([-1.9, 0.0, 0.0], [0.9, 0.7, 1.2]), ([-1.9, -0.004, 0.0], [0.9, 0.7, 1.2]),
                 ([-1.9, -0.7, 0.0], [0.9, 0.7, 1.2]), ([-1.9, 0.1, 0.0], [0.9, 0.8, 1.2]), ([-1.9, -0.8, 0.0], [0.9, -0.1, 1.2])]
        main = ''.join('    try{System.out.println(json(bottomShownCar(%s)));}catch(IllegalStateException e){System.out.println(e.getMessage());}\n'
                       % car(lo, hi) for lo, hi in cases)
        main += ('    Map<String,Object> shown=bottomShownCar(%s);\n' % car(lower, upper) +
                 '    System.out.println(json(bottomCamera((double[])shown.get("shown_lower_xyz_m"),(double[])shown.get("shown_upper_xyz_m"),10)));\n')
        lines = run_java(self.root / 'mirror', {'Mirror': stills_helpers(java, 'Mirror', main)})['Mirror'].splitlines()
        uc27 = json.loads(lines[0])
        reach = abs(lower[1])
        self.assertTrue(uc27['mirrored'])
        self.assertEqual(uc27['domain'], 'half car mirrored across y=0')
        self.assertEqual(uc27['shown_lower_xyz_m'], [lower[0], -reach, lower[2]])
        self.assertEqual(uc27['shown_upper_xyz_m'], [upper[0], reach, upper[2]])
        self.assertEqual(uc27['simulated_y_m'], [lower[1], upper[1]])
        self.assertEqual(uc27['tolerance_m'], builder.BOTTOM_MIRROR['tolerance_m'])
        plus = json.loads(lines[1])
        self.assertTrue(plus['mirrored'])
        self.assertEqual((plus['shown_lower_xyz_m'][1], plus['shown_upper_xyz_m'][1]), (-0.7, 0.7))
        self.assertTrue(json.loads(lines[2])['mirrored'])  # 4 mm past y=0 is within the 5 mm tolerance
        whole = json.loads(lines[3])
        self.assertFalse(whole['mirrored'])
        self.assertEqual((whole['shown_lower_xyz_m'], whole['shown_upper_xyz_m']), ([-1.9, -0.7, 0.0], [0.9, 0.7, 1.2]))
        self.assertTrue(lines[4].startswith('Bottom still car neither touches nor spans the y=0 symmetry plane'))
        self.assertTrue(lines[5].startswith('Bottom still car neither touches nor spans the y=0 symmetry plane'))
        # Both halves fill the frame: the mirrored width (now the height on screen) binds, centred in y 0.25-0.98, and
        # the frame is symmetric about the centreline, so y=0 sits at the frame's centre.
        camera, expected = json.loads(lines[6]), bottom_camera([lower[0], -reach, lower[2]], [upper[0], reach, upper[2]])
        for key in ('parallel_scale', 'focal', 'car_fill', 'car_frame'):
            actual = camera[{'focal': 'camera_focal', 'car_frame': 'car_frame_x0_x1_y0_y1'}.get(key, key)]
            for a, b in zip(actual if isinstance(actual, list) else [actual], expected[key] if isinstance(expected[key], list) else [expected[key]]):
                self.assertAlmostEqual(a, b, places=9, msg=key)
        self.assertEqual(camera['fit_binding'], 'car_height')
        frame = camera['car_frame_x0_x1_y0_y1']
        self.assertAlmostEqual(frame[2], builder.BOTTOM_FRAMING['frame_y'][0], places=12)
        self.assertAlmostEqual(frame[3], builder.BOTTOM_FRAMING['frame_y'][1], places=12)
        self.assertGreater(frame[0], builder.BOTTOM_FRAMING['frame_x'][0]); self.assertLess(frame[1], builder.BOTTOM_FRAMING['frame_x'][1])
        # y=0 (the car's centreline) projects to the centre of the frame's y band.
        self.assertAlmostEqual(camera['camera_focal'][1], (sum(builder.BOTTOM_FRAMING['frame_y']) / 2 - 0.5) * 2 * camera['parallel_scale'], places=9)

    def test_bottom_stills_mirror_policy_binds_the_macro_and_reaches_every_displayer(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        mirror = builder.BOTTOM_MIRROR
        self.assertEqual(java_number(java, 'BOTTOM_MIRROR_TOLERANCE_M'), mirror['tolerance_m'])
        self.assertIn('BOTTOM_MIRROR_PLANE={%s};' % ','.join(str(v) for v in mirror['plane_abcd']), java)
        self.assertEqual(mirror['plane_abcd'], [0, 1, 0, 0])
        self.assertIn('BOTTOM_DATA_DOMAIN="%s"' % builder.BOTTOM_DATA_DOMAIN, java)
        for target in BOTTOM:
            contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_text())
            self.assertEqual((contract['mirror'], contract['data_domain'], contract['camera_framing']['fit']),
                             (mirror, builder.BOTTOM_DATA_DOMAIN, builder.BOTTOM_FRAMING['fit']))
        # Other targets keep their views and half-domain data.
        for target in builder.SWEEPS + builder.STILLS:
            contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_text())
            self.assertEqual(contract['data_domain'], 'actual simulated half-domain, no mirroring')
            self.assertNotIn('mirror', contract)
        bottom = java[java.index('private void exportBottom'):java.index('private void exportStills')]
        # The bottom still has one car displayer (pressure scalar or wall shear LIC vector); the mirror goes on it after
        # the raw bounds are read and before the camera, render-config and print.
        self.assertEqual(bottom.count('createScalarDisplayer('), 1)
        self.assertEqual(bottom.count('createVectorDisplayer('), 1)
        self.assertEqual(len(re.findall(r'\bcreate\w*Displayer\(', bottom)), 2)
        self.assertIn('Displayer surface=wallShear?lic:pressureSurface;', bottom)
        order = ['Bounds3D bounds=scene.computeBoundsForParts(car);', 'Map<String,Object> shownCar=bottomShownCar(carLower,carUpper);',
                 'VisTransform mirror=bottomMirror(sim,scene,carRegion,shownCar);', 'surface.setVisTransform(mirror);',
                 'if(!mirror.equals(surface.getVisTransform()))throw', 'bottomCamera(shownLower,shownUpper,',
                 '"shown_car",shownCar', 'Files.write(out.resolve("render-config.json"),configBytes)', 'scene.printAndWait(']
        positions = [bottom.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('bottomCamera(carLower,carUpper', bottom)
        self.assertIn('"data_domain",Boolean.TRUE.equals(shownCar.get("mirrored"))?BOTTOM_DATA_DOMAIN:"whole car simulated, no mirroring"', bottom)
        rule = java[java.index('private static VisTransform bottomMirror('):java.index('private void exportBottom')]
        for check in ('sim.getTransformManager().getTransforms()', 'transform instanceof SymmetricRepeat repeat', 'repeat.getBoundary()',
                      'region.equals(boundary.getRegion())&&boundary.getBoundaryType() instanceof SymmetryBoundary',
                      'Math.abs(extent.getLower(1))<=BOTTOM_MIRROR_TOLERANCE_M&&Math.abs(extent.getUpper(1))<=BOTTOM_MIRROR_TOLERANCE_M',
                      'record.put("symmetric_repeats",seen);', 'if(centre.size()>1)throw', 'createGraphicsSymmetricRepeat("Private bottom still mirror y=0")',
                      'made.setPlane(new DoubleVector(BOTTOM_MIRROR_PLANE));made.setSymmetryMode(SymmetryMode.REPEAT);',
                      'made.getSymmetryModeEnum()!=SymmetryMode.REPEAT)throw'):
            self.assertIn(check, rule)
        steps = ['if(centre.size()>1)throw', 'if(centre.size()==1){', 'createGraphicsSymmetricRepeat(']
        self.assertEqual([rule.index(s) for s in steps], sorted(rule.index(s) for s in steps))
        # Saved transforms are only read.
        self.assertIsNone(re.search(r'\b(?:transform|repeat|centre\.get\(0\))\.set\w+\(', rule))

    def test_new_jobs_reject_source_alias_and_output_escape(self):
        for target in sorted(builder.BOUNDED_TARGETS):
            package, _ = self.package(target)
            guard = load_module(package / 'source_guard.py')
            temporary = self.root / ('temporary-' + target); temporary.mkdir()
            private = temporary / 'result-sweep-session-123'; private.mkdir()
            source = self.root / ('source-' + target + '.sim'); source.write_bytes(b'fixture')
            copy = private / 'input.sim'; copy.write_bytes(source.read_bytes())
            output = package / 'preview-123'; output.mkdir()
            env = dict(SLURM_TMPDIR=str(temporary), AERO_PRIVATE_SESSION=str(private), SLURM_JOB_ID='123',
                       SLURM_SUBMIT_DIR=str(package), AERO_EXPORT_MODE='preview')
            with patch.dict(os.environ, env), patch.object(guard, 'SOURCE', source):
                self.assertEqual(guard.private_copy_path(copy), copy)
                self.assertEqual(guard.output_path(output), output)
                for wrong in (package, self.root, private):
                    with self.assertRaisesRegex(SystemExit, 'new job results'):
                        guard.output_path(wrong)
                copy.unlink(); os.link(source, copy)
                with self.assertRaisesRegex(SystemExit, 'private Slurm'):
                    guard.private_copy_path(copy)
                copy.unlink(); copy.write_bytes(b'fixture')
                with patch.object(guard, 'SOURCE', copy):
                    with self.assertRaisesRegex(SystemExit, 'private Slurm'):
                        guard.private_copy_path(copy)

    # the team's post-processing setup (2026-11-22): surface stills in Pressure Coefficient, pressure sweeps with the saved LIC look.
    def test_surface_coefficient_policy_binds_the_macro_and_both_surface_targets(self):
        policy = builder.SURFACE_COEFFICIENT
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        self.assertEqual((policy['range'], policy['units'], policy['legend_labels'], policy['legend_label_format']), ([-2, 2], 'dimensionless', 5, '%.0f'))
        self.assertEqual([java_number(java, 'SURFACE_CP_MIN'), java_number(java, 'SURFACE_CP_MAX')], policy['range'])
        self.assertEqual(java_number(java, 'SURFACE_CP_LABELS'), policy['legend_labels'])
        self.assertIn('SURFACE_CP_FORMAT="%s";' % policy['legend_label_format'], java)
        self.assertIn('SURFACE_PRESSURE_DISPLAYER="%s",CP_FUNCTION="PressureCoefficient";' % policy['preferred_displayer'], java)
        self.assertIn('STREAMLINE_PRESSURE_SCENE="%s"' % policy['preferred_scene'], java)
        # Five labels over -2..2 fall on whole numbers.
        self.assertEqual([policy['range'][0] + i * (policy['range'][1] - policy['range'][0]) / (policy['legend_labels'] - 1) for i in range(5)], [-2, -1, 0, 1, 2])
        stills = json.loads((builder.TEMPLATES / 'contracts/streamline-stills.json').read_bytes())
        bottom = json.loads((builder.TEMPLATES / 'contracts/bottom-stills-pressure.json').read_bytes())
        self.assertEqual(stills['surface_coefficient'], policy)
        self.assertEqual(bottom['surface']['coefficient'], policy)
        self.assertEqual(policy['preferred_scene'], stills['pressure_preferred_scene'])
        self.assertEqual(policy['preferred_scene'], bottom['surface']['preferred_scene'])
        for target in builder.TARGETS:
            contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_bytes())
            if target in ('bottom-stills-rear-wing-pressure', 'rear-stills-rear-wing-pressure'):
                self.assertEqual(contract['surface']['coefficient'], policy, target)  # the full-car still's surface, unchanged
            elif target not in ('streamline-stills', 'bottom-stills-pressure'):
                self.assertNotIn('surface_coefficient', contract, target)
                self.assertNotIn('coefficient', contract.get('surface', {}), target)
        templates = self.root / 'templates'
        shutil.copytree(builder.TEMPLATES, templates)
        for target, edit in (('streamline-stills', lambda c: c['surface_coefficient'].update(range=[-3, 3])),
                             ('streamline-stills', lambda c: c.pop('surface_coefficient')),
                             ('bottom-stills-pressure', lambda c: c['surface']['coefficient'].update(legend_labels=7)),
                             ('bottom-stills-pressure', lambda c: c['surface'].pop('coefficient'))):
            path = templates / 'contracts' / (target + '.json')
            original = path.read_bytes()
            contract = json.loads(original); edit(contract)
            path.write_text(json.dumps(contract), encoding='utf-8', newline='\n')
            with patch.object(builder, 'TEMPLATES', templates):
                with self.assertRaisesRegex(ValueError, 'contract differs'):
                    builder.prepare(SOURCE, target, self.root / 'refused')
            self.assertFalse((self.root / 'refused').exists())
            path.write_bytes(original)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_surface_coefficient_selection_never_falls_back_to_another_scene(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        constant = re.search(r'  private static final String STREAMLINE_PRESSURE_SCENE=.*\n', java).group(0)
        helper = java[java.index('  // Surface Pressure Coefficient (the team'):java.index('  private static FieldFunction builtInCoefficient(')]
        cases = [(0, 'false', 'false', 'false', 'false'), (1, 'true', 'true', 'false', 'true'), (1, 'true', 'true', 'false', 'false'),
                 (1, 'true', 'false', 'true', 'true'), (1, 'true', 'false', 'true', 'false'), (1, 'true', 'false', 'false', 'true'),
                 (1, 'false', 'false', 'false', 'false'), (2, 'true', 'false', 'true', 'true')]
        main = ''.join('try{System.out.println(preferredSurface(%d,%s,%s,%s,%s,"S/Surface Pressure"));}catch(IllegalStateException e){System.out.println("FAIL "+e.getMessage());}\n' % case
                       for case in cases)
        main += 'System.out.println(legendTitle("Pressure Coefficient",""));System.out.println(legendTitle("Pressure Coefficient",null));System.out.println(legendTitle("Pressure","Pa"));\n'
        source = 'import java.util.*;\npublic class Surface {\n' + constant + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-surface', {'Surface': source})['Surface'].splitlines()
        # No preferred displayer, or one showing Pressure (whatever its inputs), keeps the Pa rules exactly as before.
        self.assertEqual(lines[:3], ['none', 'pressure', 'pressure'])
        self.assertEqual(lines[3], 'coefficient')
        self.assertTrue(lines[4].startswith('FAIL ') and 'not exactly the car surfaces' in lines[4] and 'refusing to fall back' in lines[4], lines[4])
        for line in lines[5:7]:
            self.assertTrue(line.startswith('FAIL ') and 'neither the built-in Pressure nor the built-in Pressure Coefficient' in line and 'refusing to fall back' in line, line)
        self.assertTrue(lines[7].startswith('FAIL 2 displayers named Surface Pressure'), lines[7])
        self.assertEqual(lines[8:], ['Pressure Coefficient', 'Pressure Coefficient', 'Pressure (Pa)'])

    def test_surface_coefficient_stills_take_the_fixed_range_and_a_dimensionless_legend(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        lookup = java[java.index('  private static FieldFunction builtInCoefficient('):java.index('  // The coefficient\'s field and units are dimensionless')]
        # The built-in coefficient only: looked up by function name, exact class (Total Pressure Coefficient is a subclass), never set.
        for check in ('getFunction(CP_FUNCTION)', 'field.getClass()==star.flow.PressureCoefficientFunction.class', 'CP_FUNCTION.equals(field.getFunctionName())',
                      'scene.getPresentationName().equals(STREAMLINE_PRESSURE_SCENE)', 'd.getPresentationName().equals(SURFACE_PRESSURE_DISPLAYER)',
                      'field.equals(sim.getFieldFunctionManager().getFunction("Pressure"))', 'field.equals(coefficient)', 'savedCarInputs(inputs,carSet,car)',
                      'return kind.equals("coefficient")?scalar:null;'):
            self.assertIn(check, lookup)
        self.assertIsNone(re.search(r'\.set\w*\(', lookup))
        units = java[java.index('  private static void dimensionless('):java.index('  private static Map<String,Object> coefficientRecord(')]
        for check in ('field.getDimensions().isDimensionless()', 'units.getDimensions().isDimensionless()', 'units.getConversion()!=1', 'units.getOffset()!=0'):
            self.assertIn(check, units)
        stills = java[java.index('private void exportStills'):java.index('private void export()')]
        order = ['out.resolve("saved-scene-metadata.txt")', 'ScalarDisplayer coefficient=velocityOnly?null:surfaceCoefficient(sim,carSet,car);',
                 'if(coefficient!=null){candidates.clear();candidates.add(coefficient);}', 'original=surfacePressure(candidates)',
                 'representationProof(original.getRepresentation(),volume)',
                 'if(coefficient!=null){dimensionless("Surface pressure coefficient",pressure,units);min=SURFACE_CP_MIN;max=SURFACE_CP_MAX;}',
                 'else siUnits("Surface pressure",pressure,units,"Pa",', 'min>=max)throw',
                 'if(coefficient!=null)pressureTitle=legendTitle(pressure.getPresentationName(),units.getPresentationName());',
                 'Map<String,Object> legends=stillsLegends(pressureTitle,velocityTitle);', 'createScene(',
                 'surface.getScalarDisplayQuantity().setRangeMin(min);surface.getScalarDisplayQuantity().setRangeMax(max);',
                 'if(coefficient!=null){legend.setNumberOfLabels(SURFACE_CP_LABELS);legend.setLabelFormat(SURFACE_CP_FORMAT);}',
                 '"pressure_units",coefficient!=null?"dimensionless":"Pa"', 'if(coefficient!=null)config.putAll(coefficientRecord(coefficient,coefficient.getScalarDisplayQuantity(),pressureTitle));',
                 'byte[] configBytes=json(config)']
        self.assertEqual([stills.index(s) for s in order], sorted(stills.index(s) for s in order))
        # No clipping: beyond -2..2 the car takes the end colours, as the Pa still does.
        self.assertIn('surface.getScalarDisplayQuantity().setAutoRange(false);surface.getScalarDisplayQuantity().setClip(false);', stills)
        bottom = java[java.index('private void exportBottom'):java.index('private void exportStills')]
        order = ['out.resolve("saved-scene-metadata.txt")', 'ScalarDisplayer coefficient=wallShear?null:surfaceCoefficient(sim,carSet,car);',
                 'if(coefficient!=null){candidates.clear();candidates.add(coefficient);scalars.clear();scalars.add(coefficient);}',
                 'original=wallShear?savedWallShear(candidates,builtInWallShear):surfacePressure(scalars)',
                 'if(coefficient!=null)dimensionless("Surface pressure coefficient",field,units);', 'else siUnits(quantityName,field,units,"Pa",',
                 '} else if(coefficient!=null){min=SURFACE_CP_MIN;max=SURFACE_CP_MAX;labels=SURFACE_CP_LABELS;format=SURFACE_CP_FORMAT;',
                 'min=BOTTOM_PRESSURE_MIN;max=BOTTOM_PRESSURE_MAX;',
                 'if(coefficient!=null)title=magnitudeTitle=legendTitle(field.getPresentationName(),units.getPresentationName());',
                 'bottomLegend(boxTitle,labels,format)', 'quantity.setRange(shownRange);', 'legend.setNumberOfLabels(labels);legend.setLabelFormat(format);',
                 '"units",coefficient!=null||wallShear?"dimensionless":units.getPresentationName()', 'if(coefficient!=null)config.putAll(coefficientRecord(coefficient,savedQuantity,title));',
                 'byte[] configBytes=json(config)']
        self.assertEqual([bottom.index(s) for s in order], sorted(bottom.index(s) for s in order))
        record = java[java.index('  private static Map<String,Object> coefficientRecord('):java.index('  // End surface Pressure Coefficient helpers')]
        for key in ('"surface_field"', '"saved_range"', '"saved_auto_range"', '"range_rule"', '"legend_labels"', '"legend_label_format"', '"legend_title"'):
            self.assertIn(key, record)
        # The Cp title is shorter than the velocity title and its "< -2" labels narrower than "< -300": both legends still fit.
        legends, framing = builder.STILLS_LEGENDS, builder.STILLS_FRAMING
        pressure = stills_legend_box(legends['pressure_y'], 'Pressure Coefficient')
        velocity = stills_legend_box(legends['velocity_y'], UC27_LEGEND_TITLES[1])
        for box in (pressure, velocity):
            self.assertTrue(0 <= box[0] < box[1] <= 1 and 0 <= box[2] < box[3] <= 1, box)
            self.assertFalse(boxes_overlap(box, [*framing['frame_x'], *framing['frame_y']]), box)
            self.assertFalse(boxes_overlap(box, legends['triad_box_x0_x1_y0_y1']), box)
        self.assertFalse(boxes_overlap(pressure, velocity))
        box = bottom_legend_box('Pressure Coefficient')
        self.assertTrue(0 <= box[0] < box[1] <= 1 and box[3] <= builder.BOTTOM_LEGEND['gate_band_top'], box)

    def test_pressure_lic_policy_binds_the_macro_and_only_pressure_contracts(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        names = builder.PRESSURE_LIC_DISPLAYERS
        self.assertIn('PRESSURE_LIC_DISPLAYERS={%s};' % ','.join('"%s"' % names['pressure-' + a] for a in 'xyz'), java)
        self.assertEqual(names, {'pressure-x': 'X Plane WITH LIC', 'pressure-y': 'Y Plane WITH LIC', 'pressure-z': 'Z Slice WITH LIC'})
        look = builder.PRESSURE_LIC_LOOK
        for target in builder.TARGETS:
            contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_bytes())
            with self.subTest(target=target):
                if target in names:
                    self.assertEqual((contract['lic_displayer'], contract['lic_look'], contract['scene']), (names[target], look, look['scene']))
                    self.assertEqual(contract['range'], [-1, 1])  # the scalar plane's range is unchanged
                else:
                    self.assertNotIn('lic_look', contract)
                    self.assertNotIn('lic_displayer', contract)
        # The LIC legend keeps the scalar sweep's labels: five, two decimals.
        sweep = java[java.index('private void export()'):]
        self.assertEqual((look['legend_labels'], look['legend_label_format']), (5, '%.2f'))
        self.assertIn('legend.setNumberOfLabels(target.velocity()?velocityLabels:%d);legend.setLabelFormat(target.velocity()?velocityFormat:"%s");'
                      % (look['legend_labels'], look['legend_label_format']), sweep)
        templates = self.root / 'templates'
        shutil.copytree(builder.TEMPLATES, templates)
        for target, edit in (('pressure-x', lambda c: c.update(lic_displayer='Y Plane WITH LIC')),
                             ('pressure-y', lambda c: c.update(lic_look=dict(look, scene='Velocity Planes and Surface Pressure'))),
                             ('pressure-z', lambda c: c.pop('lic_look')),
                             ('vorticity-x', lambda c: c.update(lic_look=look)),
                             ('velocity-x', lambda c: c.update(lic_displayer='X Plane WITH LIC'))):
            path = templates / 'contracts' / (target + '.json')
            original = path.read_bytes()
            contract = json.loads(original); edit(contract)
            path.write_text(json.dumps(contract), encoding='utf-8', newline='\n')
            with patch.object(builder, 'TEMPLATES', templates):
                with self.assertRaisesRegex(ValueError, 'contract differs'):
                    builder.prepare(SOURCE, target, self.root / 'refused')
            self.assertFalse((self.root / 'refused').exists())
            path.write_bytes(original)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK not installed')
    def test_java_pressure_lic_choice_and_fixed_range_refusals(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        helper = java[java.index('  // STAR-free: which look a pressure sweep takes'):java.index('  // Failing before any frame leaves the reason in render-config.json, as the velocity look does.')]
        main = ('for(List<String> c:List.of(List.<String>of(),List.of("VectorDisplayer"),List.of("ScalarDisplayer"),List.of("VectorDisplayer","VectorDisplayer")))'
                'try{System.out.println(pressureLookChoice(c,"X Plane WITH LIC"));}catch(IllegalStateException e){System.out.println("FAIL "+e.getMessage());}\n'
                'System.out.println(pressureLicRangeProblem("L","NONE",new double[]{-1,1},-1,1));\n'
                'for(String auto:List.of("MIN","MAX","BOTH"))System.out.println(pressureLicRangeProblem("L",auto,new double[]{-1,1},-1,1));\n'
                'System.out.println(pressureLicRangeProblem("L","NONE",new double[]{-1,1},-1,2));\n'
                'System.out.println(pressureLicRangeProblem("L","NONE",new double[]{1,-1},1,-1));\n'
                'System.out.println(pressureLicRangeProblem("L","NONE",new double[]{Double.NaN,1},Double.NaN,1));\n'
                'System.out.println(pressureLicRangeProblem("L","NONE",null,-1,1));\n')
        source = 'import java.util.*;\npublic class PressureLook {\n' + helper + '  public static void main(String[] args){\n' + main + '  }\n}\n'
        lines = run_java(self.root / 'java-pressure-look', {'PressureLook': source})['PressureLook'].splitlines()
        self.assertEqual(lines[:2], ['scalar', 'lic'])
        self.assertEqual(lines[2], 'FAIL Saved X Plane WITH LIC is a ScalarDisplayer, not the vector displayer a pressure LIC look needs')
        self.assertTrue(lines[3].startswith('FAIL 2 saved displayers named X Plane WITH LIC'), lines[3])
        self.assertEqual(lines[4], 'null')
        for line, auto in zip(lines[5:8], ('MIN', 'MAX', 'BOTH')):
            self.assertIn('automatic range (%s)' % auto, line)
        self.assertIn('differs from its saved minimum and maximum', lines[8])
        self.assertIn('finite and increasing', lines[9])
        # NaN never equals itself, so a NaN range already fails the agreement check.
        self.assertIn('differs from its saved minimum and maximum', lines[10])
        self.assertIn('differs from its saved minimum and maximum', lines[11])

    def test_pressure_sweep_takes_the_saved_lic_look_or_keeps_its_scalar_plane(self):
        java = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
        sweep = java[java.index('private void export()'):]
        # Only pressure sweeps look for the LIC displayer, and the scene metadata is written before the choice can refuse.
        order = ['String licName=target.velocity()||target.vorticity()?null:PRESSURE_LIC_DISPLAYERS[target.axis()];',
                 'Files.writeString(out.resolve("saved-scene-metadata.txt"),sceneMetadata);',
                 'VectorDisplayer pressureLic=licName!=null&&pressureLookChoice(licClasses,licName).equals("lic")?(VectorDisplayer)licSaved.get(0):null;',
                 'ScalarDisplayer original=(ScalarDisplayer)saved.getDisplayerManager().getDisplayer(target.displayer());',
                 '} else if(pressureLic!=null) {', 'look=pressureLicLook(sim,target,pressureLic,lic,field,out);', 'rangeMin=(Double)cpRange.get(0);rangeMax=(Double)cpRange.get(1);',
                 'pressureConfig+=",\\"pressure_look\\":"+json(look.record());', '} else {\n    scalar=',
                 'if(licName!=null&&pressureLic==null)pressureConfig+=",\\"pressure_look\\":"+json(map("look","scalar","path","scalar-plane"',
                 'String config=', 'render-config.json"),configBytes', 'for(int i:indices) {']
        self.assertEqual([sweep.index(s) for s in order], sorted(sweep.index(s) for s in order))
        branch = sweep[sweep.index('} else if(pressureLic!=null) {'):sweep.index('} else {\n    scalar=')]
        for text in ('lic=scene.getDisplayerManager().createVectorDisplayer(target.quantity());',
                     'lic.setRepresentation(volume);lic.getInputParts().setObjects(plane);lic.setUseIdealizations(false);',
                     'instanceof IdentityTransform))throw new IllegalStateException("New displayer transformed");'):
            self.assertIn(text, branch)
        # The scalar plane is still required and its field identity check still runs for every pressure sweep (mappings, scalar branch).
        self.assertIn('if(!field.getPresentationName().equals("Total Pressure Coefficient")||!field.getClass().getSimpleName().equals("TotalPressureCoefficientFunction")', sweep)
        self.assertLess(sweep.index('Saved pressure coefficient identity/units mismatch'), sweep.index('look=pressureLicLook('))
        # The LIC legend takes the saved table, reverse and number of colours; velocity stays unreversed; the re-read compares both.
        self.assertIn('if(lic!=null&&(!shownMap.equals(legend.getLookupTable())||legend.getLutReverse()!=shownReverse))throw', sweep)
        # Any LIC sweep (pressure too) re-reads its display and colour mode after the first frame and has no fill check.
        loop = sweep[sweep.index('for(int i:indices) {'):sweep.index('acceptedConfig(out,fingerprint);')]
        self.assertIn('if(firstFrame) {\n        if(lic!=null) {', loop)
        helper = java[java.index('  private static VelocityLook pressureLicLook('):java.index('  // End pressure LIC look helpers')]
        # Every saved-displayer check fails into render-config.json before the new displayer is touched.
        first_set = helper.index('lic.setColorMode(VectorColorMode.SCALAR);')
        for check in ('getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw pressureLookFailure(', 'getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw pressureLookFailure(',
                      '!velocity.equals(savedVector.getFieldFunction()))throw pressureLookFailure(', '!coefficient.equals(savedColour.getFieldFunction()))throw pressureLookFailure(',
                      'if(rangeProblem!=null)throw pressureLookFailure(', 'if(!lookLicUsable(settings[0],settings[1],settings[2]))throw pressureLookFailure(',
                      'if(planeProblem!=null)throw pressureLookFailure('):
            self.assertLess(helper.index(check), first_set, check)
        for text in ('vector.setRange(vectorRange);vector.setAutoRange(vectorAuto);',
                     'colour.setFieldFunction(coefficient);colour.setUnits(colourUnits);colour.setAutoRange(AutoRangeMode.NONE);colour.setClip(ClipMode.NONE);colour.setRange(colourRange);',
                     'applied.setIntensity(settings[0]);applied.setNoiseFrequency(settings[1]);applied.setLineLength(settings[2]);lic.setConstrain(source.getConstrainEnum());',
                     'return new VelocityLook(look,table,savedLegend);', '"path","saved-scene"', '"look","lic"'):
            self.assertIn(text, helper)
        # The saved displayer and its parts are only read.
        self.assertIsNone(re.search(r'\b(?:source|savedVector|savedColour|savedLic|savedLegend|plane)\.set\w*\(', helper))



if __name__ == '__main__':
    unittest.main()
