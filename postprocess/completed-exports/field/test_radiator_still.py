"""Radiator face still (the team, 2026-12-02): the radiator's upstream face seen square-on from upstream, coloured by the built-in
Pressure Coefficient over a fixed -1 to 1, the rest of the car grey and cut 2 mm behind the face. These tests run the macro's
STAR-free radiator helpers in a plain JDK and check the STAR-only path structurally."""
import json
import math
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import builder
from test_builder import SOURCE
from test_requested_renders import run_java, stills_helpers

JAVA = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
RADIATOR = JAVA[JAVA.index('  private void exportRadiator('):JAVA.index('  private static void faceTable(')]
SKIP = JAVA[JAVA.index('  private void radiatorSkip('):JAVA.index('  private static List<NamedObject> reportParts(')]
OWNER = JAVA[JAVA.index('  private static Map<String,Object> radiatorOwnerOf(') if 'radiatorOwnerOf(' in JAVA else 0:JAVA.index('  // Radiator face still (the RADIATOR_* helpers')]
TARGET = 'radiator-stills-upstream-pressure'
# An invented radiator face.
FACE_X = -0.65
FACE_Y = (-0.52, -0.34)
FACE_Z = (0.06, 0.35)
CORE = [-0.68, -0.43, 0.205]


def constant(name):
    match = re.search(r'\b%s=([^,;]+)[,;]' % re.escape(name), JAVA)
    return match.group(1)


def jlist(values):
    return 'new double[]{%s}' % ','.join(repr(float(v)) for v in values)


def grid_rows(nu=12, nv=18, tilt=0.0, x=FACE_X, y=FACE_Y, z=FACE_Z, value=lambda i, j: 0.01 * i - 0.02 * j, area=1e-4):
    """Face centres of a flat face spanning y and z at x (optionally tilted about z by `tilt` radians), as Java row literals."""
    rows = []
    for i in range(nu):
        for j in range(nv):
            yy = y[0] + (y[1] - y[0]) * i / (nu - 1)
            zz = z[0] + (z[1] - z[0]) * j / (nv - 1)
            xx = x + (yy - sum(y) / 2) * math.tan(tilt)
            rows.append([xx, yy, zz, value(i, j), area])
    return rows


def rows_java(rows):
    return 'List<double[]> rows=new ArrayList<>();\n' + ''.join('    rows.add(%s);\n' % jlist(r) for r in rows)


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required for the STAR-free radiator helpers')
class RadiatorStillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def java(self, main, name='Radiator'):
        return run_java(self.root / name, {name: stills_helpers(JAVA, name, main)})[name]

    # --- Target, contract and allocation -------------------------------------------------------------------------------
    def test_target_is_an_optional_bounded_single_still_with_its_own_contract(self):
        self.assertEqual(builder.RADIATOR_STILLS, (TARGET,))
        self.assertEqual(builder.TARGETS[-1], TARGET)
        self.assertIn(TARGET, builder.BOUNDED_TARGETS)
        allocation = builder.render_allocation(TARGET, auto=True)
        self.assertEqual((allocation['kind'], allocation['cpus'], allocation['memory_gib'], allocation['minutes']), ('radiator-still', 32, 160, 10))
        contract = json.loads((builder.TEMPLATES / 'contracts' / (TARGET + '.json')).read_text())
        self.assertEqual(contract['image'], 'stills/radiator-upstream.png')
        self.assertEqual(contract['surface']['range'], [-1, 1])
        self.assertEqual(contract['lighting'], builder.RADIATOR_LIGHTING)
        with tempfile.TemporaryDirectory() as tmp:
            plan = builder.prepare(SOURCE, TARGET, Path(tmp) / 'p', auto=True)
            self.assertIsNone(plan.get('encoder'))
            self.assertIn('--time=00:10:00', (Path(tmp) / 'p' / 'job.sh').read_text())

    def test_builder_policy_binds_the_macro_constants(self):
        self.assertEqual(constant('RADIATOR_STILL'), '"%s"' % TARGET)
        self.assertEqual(constant('RADIATOR_IMAGE'), '"%s"' % builder.RADIATOR_IMAGE)
        self.assertEqual(constant('RADIATOR_REPORT'), '"Radiator Upstream Mass Flow"')
        self.assertEqual([float(constant('RADIATOR_CP_MIN')), float(constant('RADIATOR_CP_MAX'))], builder.RADIATOR_SURFACE['range'])
        self.assertEqual(int(constant('RADIATOR_CP_LABELS')), builder.RADIATOR_SURFACE['legend_labels'])
        self.assertEqual(constant('RADIATOR_CP_FORMAT'), '"%s"' % builder.RADIATOR_SURFACE['legend_label_format'])
        self.assertEqual([float(constant(n)) for n in ('RADIATOR_LEFT', 'RADIATOR_RIGHT')], builder.RADIATOR_FRAMING['frame_x'])
        self.assertEqual([float(constant(n)) for n in ('RADIATOR_BOTTOM', 'RADIATOR_TOP')], builder.RADIATOR_FRAMING['frame_y'])
        self.assertEqual(float(constant('RADIATOR_EYE_DISTANCE_M')), builder.RADIATOR_FRAMING['eye_distance_m'])
        self.assertEqual(float(constant('RADIATOR_CONTEXT_DEPTH_M')), builder.RADIATOR_CONTEXT['depth_m'])
        self.assertEqual(float(constant('RADIATOR_CONTEXT_FRONT_M')), builder.RADIATOR_CONTEXT['front_m'])
        self.assertEqual(builder.RADIATOR_CONTEXT['front_m'], -0.002, 'cut 2 mm behind the face plane')
        for key, java in (('x', 'RADIATOR_LEGEND_X'), ('y', 'RADIATOR_LEGEND_Y'), ('height', 'RADIATOR_LEGEND_HEIGHT'), ('width', 'RADIATOR_LEGEND_WIDTH')):
            self.assertEqual(float(constant(java)), builder.RADIATOR_LEGEND[key], key)
        face = builder.RADIATOR_FACE
        for key, java in (('min_span_m', 'RADIATOR_FACE_MIN_SPAN_M'), ('max_span_m', 'RADIATOR_FACE_MAX_SPAN_M'), ('min_width_m', 'RADIATOR_FACE_MIN_WIDTH_M'),
                          ('min_faces', 'RADIATOR_MIN_FACES'), ('split_band', 'RADIATOR_SPLIT_BAND'), ('drawn_area_tolerance', 'RADIATOR_DRAWN_AREA_TOLERANCE'),
                          ('core_side_m', 'RADIATOR_CORE_SIDE_M'), ('min_through_flow', 'RADIATOR_MIN_THROUGH_FLOW')):
            self.assertEqual(float(constant(java)), face[key], key)
        self.assertEqual((constant('RADIATOR_REGION_WORD'), constant('RADIATOR_BOUNDARY_WORD'), constant('RADIATOR_SKIP')),
                         ('"%s"' % face['region_word'], '"%s"' % face['boundary_word'], '"%s"' % face['skip']))
        # The contract the package carries states the same policy.
        contract = json.loads((builder.TEMPLATES / 'contracts' / (TARGET + '.json')).read_text())
        self.assertEqual(contract['face'], builder.RADIATOR_FACE)
        self.assertEqual(contract['camera_framing'], builder.RADIATOR_FRAMING)

    # --- Fixed range, colours and lighting (STAR-only path, read structurally) -----------------------------------------
    def test_the_face_is_drawn_over_the_fixed_range_with_the_saved_colours_and_specular_off(self):
        self.assertIn('double[] shownRange={RADIATOR_CP_MIN,RADIATOR_CP_MAX};', RADIATOR)
        self.assertIn('quantity.setAutoRange(AutoRangeMode.NONE);quantity.setClip(ClipMode.NONE);quantity.setRange(shownRange);', RADIATOR)
        # The range is read back and refused unless it took; nothing about it depends on the run.
        self.assertIn('usedRange[0]!=shownRange[0]||usedRange[1]!=shownRange[1]', RADIATOR)
        self.assertNotRegex(RADIATOR, r'quantity\.setRange\((?!shownRange)')
        # Colour map, reversal and fill come from the saved Surface Pressure displayer; the field is the built-in Pressure Coefficient.
        self.assertIn('ScalarDisplayer saved=surfaceCoefficient(sim,new HashSet<>(parts.canonical),parts.surfaces);', RADIATOR)
        self.assertIn('legend.setLookupTable(savedMap);legend.setLutReverse(savedLegend.getLutReverse());', RADIATOR)
        self.assertIn('faceShown.setFillMode(saved.getFillModeEnum());', RADIATOR)
        self.assertIn('dimensionless("Radiator face pressure coefficient",field,units);', RADIATOR)
        self.assertIn('faceShown.setLighting(new DoubleVector(lightingApplied));', RADIATOR)
        self.assertIn('lightingApplied=specularOff(lightingBefore)', RADIATOR)
        # Legend on the right, vertical, fixed label count and format.
        self.assertIn('legend.setOrientation(LegendOrientation.LEGEND_ORIENTATION_VERTICAL);', RADIATOR)
        self.assertIn('legend.setNumberOfLabels(RADIATOR_CP_LABELS);legend.setLabelFormat(RADIATOR_CP_FORMAT);', RADIATOR)
        # No caption: the still carries no text band of its own (the approved image dropped the bottom caption line).
        self.assertNotRegex(RADIATOR, r'caption|createAnnotation|SimpleAnnotation')
        # Saved objects are only read: no saved displayer, scene or report is changed.
        self.assertNotRegex(RADIATOR, r'\bsaved\w*\.set[A-Z]')
        self.assertIn('"range",Arrays.asList(RADIATOR_CP_MIN,RADIATOR_CP_MAX),"range_rule"', RADIATOR)

    def test_the_context_is_every_other_car_wall_cut_to_a_slab_behind_the_face_in_grey(self):
        self.assertIn('if(wallBoundary(boundary)&&!regionInterface(boundary)&&!NON_CAR_NAMES.contains(boundary.getPresentationName())&&!faceSet.contains(boundary))walls.add(boundary);', RADIATOR)
        self.assertIn('cut.setMode(ThresholdMode.BETWEEN_TAG);', RADIATOR)
        self.assertIn('cut.setRange(new DoubleVector(new double[]{-RADIATOR_CONTEXT_DEPTH_M,RADIATOR_CONTEXT_FRONT_M}));', RADIATOR)
        self.assertIn('context.setColorMode(PartColorMode.CONSTANT);context.setDisplayerColor(new DoubleVector(RADIATOR_CONTEXT_GREY));', RADIATOR)
        self.assertIn('String distanceDefinition=radiatorPlaneDistance(normal,centroid);', RADIATOR)

    # --- Skip -----------------------------------------------------------------------------------------------------------
    def test_only_no_radiator_region_or_no_face_candidate_at_all_ends_as_a_source_bound_skip_with_no_image(self):
        # Review round 1 of PR #307, items 3 and 4: a skip is final for the source, so it is written only when the sim affirmatively
        # has nothing to show; d9a9d98 also skipped on two radiator regions and on a field read that threw.
        dispatch = 'if(env("AERO_SWEEP_ID").equals(RADIATOR_STILL)){exportRadiator(sim,volume,out,mode,targetHash,iteration,originalSource,staged);return;}'
        self.assertEqual(JAVA.count(dispatch), 1)
        skips = [m.start() for m in re.finditer(r'radiatorSkip\(out,mode,targetHash,iteration,source,staged,volume,', RADIATOR)]
        self.assertEqual(len(skips), 2, 'exactly two skip paths')
        # 1. No radiator region and no saved report selecting a face, on the names alone, before the strict car checks; the saved
        #    report is read first, and parts it selects with no radiator region to check them against fail the job instead.
        report = RADIATOR.index('if(report.getPresentationName().equals(RADIATOR_REPORT))')
        none = RADIATOR.index('if(radiators.isEmpty()){')
        self.assertLess(report, none)
        self.assertLess(none, RADIATOR.index('if(!reportFaces.isEmpty())throw new IllegalStateException('))
        self.assertLess(RADIATOR.index('if(!reportFaces.isEmpty())throw new IllegalStateException('), skips[0])
        self.assertIn('radiatorMissing(regionNames),map("regions",boundedNames(regionNames),"saved_report_found",reportFound,"report_parts_without_faces",', RADIATOR[skips[0]:skips[0] + 240])
        # 2. No candidate at all: no report parts and no upstream-named boundary in any radiator region.
        self.assertLess(RADIATOR.index('if(reportFaces.isEmpty()&&namedFaces.isEmpty()){'), skips[1])
        self.assertLess(skips[1], RADIATOR.index('CarParts parts=carParts(regions);'))
        # Nothing after that can skip: no exception is caught (a failed read fails the job), and no passing candidate is a failure.
        rest = RADIATOR[skips[1]:]
        self.assertNotIn('catch', RADIATOR)
        self.assertNotIn('radiatorSkip', rest[rest.index('return;'):])
        self.assertIn('if(passed.isEmpty())throw new IllegalStateException("No radiator upstream face passed among', RADIATOR)
        self.assertLess(RADIATOR.index('if(passed.isEmpty())throw'), RADIATOR.index('Files.createDirectory(out.resolve("stills"));'))
        # Reading the saved report's parts: a report type with no part list has none; any other failure throws.
        parts = JAVA[JAVA.index('  private static List<NamedObject> reportParts('):JAVA.index('  private static double[] fieldRange(')]
        self.assertIn('catch(NoSuchMethodException none){return parts;}', parts)
        self.assertIn('catch(ReflectiveOperationException unreadable){throw new IllegalStateException(', parts)
        self.assertNotIn('RuntimeException', parts)
        # The skip result: bound to the source like any render config, no images, the skip named, completion written.
        self.assertIn('"result",RADIATOR_SKIP,"radiator",radiator', SKIP)
        self.assertIn('Map<String,Object> radiator=map("found",false,"reason",reason);', SKIP)
        self.assertIn('json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"images",List.of(),"skip",RADIATOR_SKIP))', SKIP)
        self.assertIn('acceptedConfig(out,fingerprint);', SKIP)
        self.assertIn('Files.writeString(out.resolve(mode+"-complete"),', SKIP)
        self.assertNotIn('printAndWait', SKIP)
        self.assertEqual(constant('RADIATOR_SKIP'), '"no radiator face found"')

    def test_every_region_named_like_radiator_is_kept_and_only_none_is_missing(self):
        # Item 4: a full-domain car has a left and a right radiator region; d9a9d98 skipped it as "2 regions are named like".
        main = ''.join('    System.out.println(String.valueOf(radiatorMissing(Arrays.asList(%s))));\n' % ','.join('"%s"' % n for n in names)
                       for names in ([], ['Fluid'], ['Fluid', 'Radiator'], ['Fluid', 'Rad Core RADIATOR', 'Radiator 2'], ['Fluid', 'Fan']))
        main += '    System.out.println(radiatorRegions(Arrays.asList("Fluid","Radiator Left","Fan","Radiator Right")));\n'
        main += '    System.out.println(radiatorRegions(Arrays.asList("Fluid")));\n'
        main += '    System.out.println(radiatorUpstreamBoundary("Radiator Upstream")+" "+radiatorUpstreamBoundary("Cooling System.Rad.Radiator Upstream")+" "+radiatorUpstreamBoundary("Radiator Downstream"));\n'
        lines = self.java(main).splitlines()
        self.assertEqual(lines[0], 'the sim has no region named like "radiator"')
        self.assertEqual(lines[1], 'the sim has no region named like "radiator"')
        self.assertEqual(lines[2], 'null')
        self.assertEqual(lines[3], 'null', 'two radiator regions are not missing')
        self.assertEqual(lines[4], 'the sim has no region named like "radiator"')
        self.assertEqual(lines[5], '[1, 3]')
        self.assertEqual(lines[6], '[]')
        self.assertEqual(lines[7], 'true true false')
        self.assertNotIn('radiatorRegion(', JAVA, 'no single-region selection is left')

    def test_a_face_candidate_needs_plausible_bounds_and_a_varying_pressure_coefficient(self):
        good_lo, good_hi = [FACE_X, FACE_Y[0], FACE_Z[0]], [FACE_X, FACE_Y[1], FACE_Z[1]]
        cases = [
            ('null', 'null,null,-0.1,0.6'),
            ('nan', '%s,%s,-0.1,0.6' % (jlist([float('nan'), 0, 0]).replace('nan', 'Double.NaN'), jlist([0, 0.2, 0.3]))),
            ('tiny', '%s,%s,-0.1,0.6' % (jlist([0, 0, 0]), jlist([0, 0.01, 0.01]))),
            ('sliver', '%s,%s,-0.1,0.6' % (jlist([0, 0, 0]), jlist([0, 0.3, 0.005]))),
            ('huge', '%s,%s,-0.1,0.6' % (jlist([0, 0, 0]), jlist([0, 2.0, 0.3]))),
            ('constant', '%s,%s,0.25,0.25' % (jlist(good_lo), jlist(good_hi))),
            ('unreadable', '%s,%s,Double.NaN,0.6' % (jlist(good_lo), jlist(good_hi))),
            ('good', '%s,%s,-0.1,0.6' % (jlist(good_lo), jlist(good_hi))),
        ]
        main = ''.join('    try{System.out.println("%s="+radiatorFaceRejected(%s));}catch(IllegalStateException e){System.out.println("%s=thrown: "+e.getMessage());}\n'
                       % (name, args.replace('NaND', 'NaN'), name) for name, args in cases)
        out = dict(line.split('=', 1) for line in self.java(main.replace('new double[]{nan', 'new double[]{Double.NaN')).splitlines())
        # No bounds is STAR saying the part has no faces: a rejection, and the next candidate is tried.
        self.assertEqual(out['null'], 'no faces on the volume mesh')
        for name in ('tiny', 'sliver', 'huge'):
            self.assertTrue(out[name].startswith('implausible face size'), (name, out[name]))
        self.assertTrue(out['constant'].startswith('Pressure Coefficient constant on it'))
        self.assertEqual(out['good'], 'null')
        # Item 3: a failed read (non-finite bounds, an unreadable field minimum or maximum) throws, so the job fails and may be
        # retried; d9a9d98 recorded it as a rejection and, on the only face, skipped with "no radiator face found".
        self.assertTrue(out['nan'].startswith('thrown: Radiator face bounds unreadable'), out['nan'])
        self.assertTrue(out['unreadable'].startswith('thrown: Pressure Coefficient unreadable on a radiator face candidate'), out['unreadable'])

    # --- Face table, statistics, plane and camera -----------------------------------------------------------------------
    def test_star_csv_rows_are_parsed_by_column_name_and_a_short_or_non_finite_row_fails_the_job(self):
        # Review round 2 of PR #307, item D: 31301db dropped short rows and rows with a non-finite value, so the checks could pass
        # on the rest of a face. Every row must be complete and every required value (X, Y, Z, the field, the face area vector, the
        # velocity) finite; anything else fails the job. Only blank lines are ignored. Columns are found by the field functions'
        # presentation names.
        header = '"Pressure Coefficient","Area[i] (m^2)","Area[j] (m^2)","Area[k] (m^2)","Velocity[i] (m/s)","Velocity[j] (m/s)","Velocity[k] (m/s)","X (m)","Y (m)","Z (m)"'
        rows = ['%r,%r,0.0,0.0,-12.5,0.25,0.5,%r,%r,%r' % (0.01 * k, 1e-4 if k != 3 else 0.0, FACE_X, -0.5 + 0.005 * k, 0.1 + 0.004 * k) for k in range(25)]
        area, velocity = 'new String[]{"Area[i]","Area[j]","Area[k]"}', 'new String[]{"Velocity[i]","Velocity[j]","Velocity[k]"}'
        cases = {
            'good': (rows[:12] + [''] + rows[12:] + [''], 'Pressure Coefficient', area, velocity),
            'short': (rows[:5] + ['0.1,1e-4,0,0,-12,0,0,%r,-0.4' % FACE_X] + rows[5:], 'Pressure Coefficient', area, velocity),
            'nan field': (rows[:5] + ['NaN,1e-4,0,0,-12,0,0,%r,-0.4,0.2' % FACE_X], 'Pressure Coefficient', area, velocity),
            'nan velocity': (rows + ['0.1,1e-4,0,0,NaN,0,0,%r,-0.4,0.2' % FACE_X], 'Pressure Coefficient', area, velocity),
            'infinite area': (rows + ['0.1,Infinity,0,0,-12,0,0,%r,-0.4,0.2' % FACE_X], 'Pressure Coefficient', area, velocity),
            'empty cell': (rows + ['0.1,1e-4,0,0,-12,0,,%r,-0.4,0.2' % FACE_X], 'Pressure Coefficient', area, velocity),
            'text': (rows + ['0.1,1e-4,0,0,-12,0,0,%r,-0.4,abc' % FACE_X], 'Pressure Coefficient', area, velocity),
            'no rows': ([], 'Pressure Coefficient', area, velocity),
            'no field': (rows, 'Wall Shear Stress', area, velocity),
            'no area': (rows, 'Pressure Coefficient', 'null', velocity),
            'no velocity': (rows, 'Pressure Coefficient', area, 'null'),
            'velocity magnitude': (rows, 'Pressure Coefficient', area, 'new String[]{"Velocity[i]","Velocity[j]","Velocity: Magnitude"}'),
        }
        main = ''.join(
            '    try{List<double[]> r=radiatorFaceRows(Arrays.asList(%s),"%s",%s,%s);System.out.println("%s=ok "+r.size()+" "+r.get(0)[0]+" "+r.get(0)[3]+" "+r.get(0)[4]+" "+r.get(0)[5]+" "+r.get(0)[8]+" "+r.get(3)[4]);}'
            'catch(IllegalStateException e){System.out.println("%s=thrown: "+e.getMessage());}\n'
            % (','.join(json.dumps(line) for line in [header] + lines), field, a, v, name, name) for name, (lines, field, a, v) in cases.items())
        out = dict(line.split('=', 1) for line in self.java(main).splitlines())
        # Every complete row is kept, a zero-area face too (it weighs nothing); the weight is the face area.
        self.assertEqual(out['good'], 'ok 25 %r 0.0 1.0E-4 1.0E-4 -12.5 0.0' % FACE_X)
        self.assertEqual(out['short'], 'thrown: Radiator face table row 6 is short: 9 of 10 values')
        self.assertEqual(out['nan field'], 'thrown: Radiator face table row 6 has a non-finite Pressure Coefficient: NaN')
        self.assertEqual(out['nan velocity'], 'thrown: Radiator face table row 26 has a non-finite Velocity[i] (m/s): NaN')
        self.assertEqual(out['infinite area'], 'thrown: Radiator face table row 26 has a non-finite Area[i] (m^2): Infinity')
        self.assertEqual(out['empty cell'], 'thrown: Radiator face table row 26 has a non-finite Velocity[k] (m/s): ')
        self.assertEqual(out['text'], 'thrown: Radiator face table row 26 has a non-finite Z (m): abc')
        self.assertEqual(out['no rows'], 'thrown: Radiator face table has no rows for a part with faces')
        for name in ('no field', 'velocity magnitude'):
            self.assertTrue(out[name].startswith('thrown: Radiator face table columns not found'), (name, out[name]))
        for name in ('no area', 'no velocity'):
            self.assertEqual(out[name], 'thrown: Radiator face table needs the face area and velocity columns', name)

    def test_area_weighted_statistics_and_centroid(self):
        # Two halves of a face: values 0 on 1 unit of area, 1 on 3 units; the weighted mean is 0.75 and the median 1.
        rows = [[FACE_X, -0.5 + 0.01 * k, 0.1, 0.0, 0.05] for k in range(20)] + [[FACE_X, -0.3 + 0.01 * k, 0.3, 1.0, 0.15] for k in range(20)]
        main = rows_java(rows) + '    System.out.println(json(radiatorFaceStats(rows)));\n'
        stats = json.loads(self.java(main))
        self.assertEqual(stats['faces'], 40)
        self.assertNotIn('face count', JAVA, 'always weighted by face area')
        self.assertEqual(stats['weighted_by'], 'face area')
        self.assertAlmostEqual(stats['total_area_m2'], 4.0)
        self.assertAlmostEqual(stats['mean'], 0.75)
        self.assertEqual((stats['min'], stats['max'], stats['p05'], stats['p25'], stats['p50'], stats['p99']), (0.0, 1.0, 0.0, 0.0, 1.0, 1.0))
        self.assertAlmostEqual(stats['centroid_m'][2], 0.25)

    def test_the_plane_fit_recovers_flat_and_tilted_faces(self):
        for tilt in (0.0, math.radians(20), math.radians(-35)):
            with self.subTest(tilt=tilt):
                main = rows_java(grid_rows(tilt=tilt)) + (
                    '    double[] c=(double[])radiatorFaceStats(rows).get("centroid_m");double[] n=radiatorPlaneNormal(rows,c);\n'
                    '    System.out.println(json(map("normal",n,"spread",radiatorPlaneSpread(rows,c,n))));\n')
                out = json.loads(self.java(main, 'Fit'))
                expected = [math.cos(tilt), -math.sin(tilt), 0.0]
                self.assertAlmostEqual(abs(sum(a * b for a, b in zip(out['normal'], expected))), 1.0, places=9)
                self.assertLess(out['spread'], 1e-9)

    def test_the_plane_normal_is_within_one_degree_at_every_orientation_without_a_starting_vector(self):
        # Review round 1 of PR #307, item 6: d9a9d98 fitted the plane by power iteration from the fixed vector (1, .7, .3); a flat
        # 0.12 m x 0.50 m face whose normal is perpendicular to that vector came out about 90 degrees off. Faces aligned with each
        # axis, narrow and tall, wide, tilted and at seeded random orientations; with face area vectors that agree (the
        # area-weighted mean of the face normals) and, review round 2 item G, with face area vectors of mixed sign (they cancel even
        # on a flat face) or none: the closed-form smallest principal axis of the face centres.
        import random
        def unit(v):
            n = math.sqrt(sum(a * a for a in v)); return [a / n for a in v]
        def cross(a, b):
            return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
        trap = unit(cross([1, .7, .3], [0, 0, 1]))
        cases = [([1, 0, 0], [0, 0, 1], .12, .50), ([1, 0, 0], [0, 1, 0], .12, .50), ([0, 1, 0], [0, 0, 1], .50, .12),
                 ([0, 0, 1], [1, 0, 0], .12, .50), ([0, 0, 1], [0, 1, 0], .30, .30), ([-1, 0, 0], [0, 0, 1], .185, .296),
                 (trap, [0, 0, 1], .12, .50), (trap, cross(trap, [0, 0, 1]), .12, .50), (unit([1, .7, .3]), unit(cross([1, .7, .3], [0, 0, 1])), .12, .50),
                 (unit([math.cos(math.radians(20)), -math.sin(math.radians(20)), 0]), [0, 0, 1], .12, .50),
                 (unit([1, 0, math.tan(math.radians(35))]), [0, 1, 0], .50, .12)]
        rng = random.Random(307)
        for _ in range(6):
            n = unit([rng.uniform(-1, 1) for _ in range(3)])
            cases.append((n, unit(cross(n, unit([rng.uniform(-1, 1) for _ in range(3)]))), rng.choice((.12, .2, .5)), rng.choice((.12, .5))))
        # The faces are built in Java from these parameters (centre + u e1 + v e2 on a 9 x 23 grid, uneven areas), so the method
        # stays small.
        main = ('    double[] centre={-0.65,-0.43,0.2};\n'
                '    for(double[] p:cases)for(int mode=0;mode<3;mode++){List<double[]> rows=new ArrayList<>();\n'
                '      for(int i=0;i<9;i++)for(int j=0;j<23;j++){double u=p[9]*(i/8.0-.5),v=p[10]*(j/22.0-.5),area=1e-4*(1+0.3*((i+j)%3)),sign=mode==1&&(i+j)%2==1?-1:1;\n'
                '        double[] r=new double[mode<2?8:5];for(int k=0;k<3;k++){r[k]=centre[k]+u*p[3+k]+v*p[6+k];if(mode<2)r[5+k]=sign*area*p[k];}\n'
                '        r[3]=0.01*i;r[4]=area;rows.add(r);}\n'
                '      double[] c=(double[])radiatorFaceStats(rows).get("centroid_m");System.out.println(json(map("normal",radiatorPlaneNormal(rows,c),"method",radiatorNormalMethod(rows))));}\n')
        literals, expected = [], []
        for n, long_side, width, height in cases:
            n, e2 = unit(n), unit(long_side)
            e1 = unit(cross(e2, n))
            literals.append(jlist(n + e1 + e2 + [width, height]))
            expected += [(n, width, height, 'agree'), (n, width, height, 'mixed'), (n, width, height, 'none')]
        main = '    double[][] cases={%s};\n' % ','.join(literals) + main
        out = [json.loads(line) for line in self.java(main, 'Orient').splitlines()]
        self.assertEqual(len(out), len(expected))
        for got, (n, width, height, area) in zip(out, expected):
            angle = math.degrees(math.acos(min(1.0, abs(sum(a * b for a, b in zip(got['normal'], n))))))
            self.assertLess(angle, 1.0, (n, width, height, area, got))
            # Review round 3, item 7: the face centres are planar, so their covariance normal is used whatever the area vectors say.
            self.assertTrue(got['method'].startswith('smallest principal axis'), (area, got['method']))
        self.assertNotIn('RADIATOR_NORMAL_AGREEMENT', JAVA)
        self.assertNotIn('normal_agreement', builder.RADIATOR_FACE)

    def test_planar_face_centres_give_their_own_normal_whatever_one_odd_area_vector_says(self):
        # Review round 3, item 7: on 6df5f6e 99 face area vectors along +X and one along (-0.6, 0.8, 0) on a flat face at x = const
        # passed the 0.9 net-area test, so the area-vector mean tilted the normal. Planar centres now always give the covariance
        # normal; the area-vector mean is used only when the centres have no plane (on a line), and with neither the job fails.
        main = ('    List<double[]> flat=new ArrayList<>();for(int k=0;k<100;k++){double[] a=k==37?new double[]{-0.6e-4,0.8e-4,0}:new double[]{1e-4,0,0};\n'
                '      flat.add(new double[]{-0.65,-0.5+0.02*(k%10),0.06+0.03*(k/10),0.1,1e-4,a[0],a[1],a[2]});}\n'
                '    double[] c=(double[])radiatorFaceStats(flat).get("centroid_m");double[] n=radiatorPlaneNormal(flat,c);\n'
                '    System.out.println(json(map("normal",n,"method",radiatorNormalMethod(flat))));\n'
                '    List<double[]> line=new ArrayList<>();for(int k=0;k<30;k++)line.add(new double[]{-0.65,-0.5+0.01*k,0.2,0.1,1e-4,1e-4,0,0});\n'
                '    c=(double[])radiatorFaceStats(line).get("centroid_m");\n'
                '    System.out.println(json(map("normal",radiatorPlaneNormal(line,c),"method",radiatorNormalMethod(line))));\n'
                '    List<double[]> bare=new ArrayList<>();for(int k=0;k<30;k++)bare.add(new double[]{-0.65,-0.5+0.01*k,0.2,0.1,1e-4,0,0,0});\n'
                '    try{radiatorPlaneNormal(bare,(double[])radiatorFaceStats(bare).get("centroid_m"));System.out.println("{}");}catch(IllegalStateException e){System.out.println(json(map("thrown",e.getMessage())));}\n')
        flat, line, bare = (json.loads(x) for x in self.java(main, 'OddNormal').splitlines())
        self.assertAlmostEqual(abs(flat['normal'][0]), 1.0, places=12)
        self.assertLess(abs(flat['normal'][1]) + abs(flat['normal'][2]), 1e-9, flat)
        self.assertTrue(flat['method'].startswith('smallest principal axis'))
        self.assertEqual([round(abs(v), 12) for v in line['normal']], [1.0, 0.0, 0.0])
        self.assertTrue(line['method'].startswith('area-weighted mean'), line['method'])
        self.assertTrue(bare['thrown'].startswith('Radiator face'), bare)

    def test_the_plane_normal_does_not_depend_on_the_face_size(self):
        # Final check of PR #307, item 4: on 34a4cd4 the covariance path passed an unnormalised eigenvector (a cross product of
        # two covariance rows, so of order size^4) to unit(), whose absolute 1e-9 cutoff threw "Degenerate camera vector" for a
        # 1 mm square face and for a planar 200 x 1 mm strip turned 45 degrees in the yz plane, where earlier heads returned +X.
        # Degeneracy is now judged only from the eigenvalues relative to the largest. Square faces in the yz plane on a 9 x 9 grid
        # with uneven areas, 1 mm to 2 m, at x = -0.65 and x = +0.65, and the strip.
        main = ('    double[] sizes={0.001,0.01,0.23,2.0},xs={-0.65,0.65};\n'
                '    for(double x:xs)for(double size:sizes){List<double[]> rows=new ArrayList<>();\n'
                '      for(int i=0;i<9;i++)for(int j=0;j<9;j++){double area=1e-4*(1+0.3*((i+j)%3));\n'
                '        rows.add(new double[]{x,-0.43+size*(i/8.0-.5),0.2+size*(j/8.0-.5),0.01*i,area,area,0,0});}\n'
                '      try{double[] c=(double[])radiatorFaceStats(rows).get("centroid_m");\n'
                '        System.out.println(json(map("size",size,"x",x,"normal",radiatorPlaneNormal(rows,c),"method",radiatorNormalMethod(rows))));}\n'
                '      catch(IllegalStateException e){System.out.println(json(map("size",size,"x",x,"thrown",e.getMessage())));}}\n'
                '    double r=Math.sqrt(0.5);List<double[]> strip=new ArrayList<>();\n'
                '    for(int i=0;i<41;i++)for(int j=0;j<3;j++){double u=0.2*(i/40.0-.5),v=0.001*(j/2.0-.5);\n'
                '      strip.add(new double[]{-0.65,-0.43+u*r-v*r,0.2+u*r+v*r,0.1,1e-6,1e-6,0,0});}\n'
                '    try{double[] c=(double[])radiatorFaceStats(strip).get("centroid_m");\n'
                '      System.out.println(json(map("strip",1,"normal",radiatorPlaneNormal(strip,c),"method",radiatorNormalMethod(strip))));}\n'
                '    catch(IllegalStateException e){System.out.println(json(map("strip",1,"thrown",e.getMessage())));}\n')
        out = [json.loads(line) for line in self.java(main, 'Scale').splitlines()]
        self.assertEqual(len(out), 9)
        for got in out:
            self.assertNotIn('thrown', got, got)
            self.assertTrue(got['method'].startswith('smallest principal axis'), got)
            self.assertAlmostEqual(abs(got['normal'][0]), 1.0, places=12, msg=got)
            self.assertLess(abs(got['normal'][1]) + abs(got['normal'][2]), 1e-9, got)
        # The size of the two UC27 faces (about 0.23 m across) gives exactly the normal 34a4cd4 gave there, so the two real runs'
        # stills are unchanged.
        for got in out:
            if got.get('size') == 0.23:
                self.assertEqual(got['normal'], [1.0, 0.0, 0.0], got)

    def camera(self, rows, toward=(1.0, 0.0, 0.0), title='Pressure Coefficient'):
        main = rows_java(rows) + (
            '    double[] c=(double[])radiatorFaceStats(rows).get("centroid_m");\n'
            '    Map<String,Object> cam=radiatorCamera(rows,c,%s);\n'
            '    Map<String,Object> legend=radiatorLegend("%s",(double[])cam.get("face_frame_x0_x1_y0_y1"));\n'
            '    System.out.println(json(map("camera",cam,"legend",legend,"centroid",c,"distance",radiatorPlaneDistance((double[])cam.get("direction_to_camera"),c))));\n'
            % (jlist(toward), title))
        return json.loads(self.java(main, 'Camera'))

    def flow(self, rows, core, velocity=(-12.5, 0.0, 0.0), area_sign=1.0, area=True):
        """radiatorFlow over the plane fitted to these rows, every face carrying `velocity` (flow along -X, as on the UC27 runs) and,
        with `area`, a face area vector along +X times area_sign (STAR orients it by the region owning the boundary, so either
        sign must give the same answer; 'mixed' alternates the sign face by face)."""
        def sign(k):
            return (1.0 if k % 2 else -1.0) if area_sign == 'mixed' else area_sign
        full = [r[:5] + ([sign(k) * r[4], 0.0, 0.0] if area else [float('nan')] * 3) + list(velocity) for k, r in enumerate(rows)]
        main = rows_java(full).replace('nan', 'Double.NaN') + (
            '    double[] c=(double[])radiatorFaceStats(rows).get("centroid_m");double[] n=radiatorPlaneNormal(rows,c);\n'
            '    try{System.out.println(json(radiatorFlow(rows,c,n,%s)));}catch(IllegalStateException e){System.out.println(json(map("thrown",e.getMessage())));}\n'
            % jlist(core))
        return json.loads(self.java(main, 'Flow'))

    # --- Upstream check (item 5) ------------------------------------------------------------------------------------------
    def test_an_upstream_face_is_known_by_flow_entering_the_core_and_the_camera_stands_where_the_flow_comes_from(self):
        rows = grid_rows()
        total_area = len(rows) * 1e-4
        for area_sign in (1.0, -1.0):
            with self.subTest(area_sign=area_sign):
                up = self.flow(rows, CORE, area_sign=area_sign)
                self.assertNotIn('rejected', up)
                self.assertTrue(up['upstream'])
                for got, want in zip(up['direction_to_camera'], [1.0, 0.0, 0.0]):
                    self.assertAlmostEqual(got, want, places=9)
                for got, want in zip(up['normal_into_core'], [-1.0, 0.0, 0.0]):
                    self.assertAlmostEqual(got, want, places=9)
                self.assertAlmostEqual(up['flow_into_core'], 12.5 * total_area, places=9)
                self.assertAlmostEqual(up['through_flow_fraction'], 1.0, places=9)
                self.assertAlmostEqual(up['core_distance_from_plane_m'], FACE_X - CORE[0], places=9)
                self.assertTrue(up['flow_units'].startswith('m^3/s'))
        # Flow crossing at an angle still counts by its normal part only.
        slanted = self.flow(rows, CORE, velocity=(-10.0, 0.0, 10.0))
        self.assertAlmostEqual(slanted['through_flow_fraction'], math.sqrt(0.5), places=9)
        self.assertTrue(slanted['upstream'])
        # Review round 2, item G: face area vectors of mixed sign cancel even on a flat face; the closed-form covariance normal,
        # oriented by the flow check, gives the same answer.
        mixed = self.flow(rows, CORE, area_sign='mixed')
        self.assertTrue(mixed['upstream'])
        for got, want in zip(mixed['direction_to_camera'], [1.0, 0.0, 0.0]):
            self.assertAlmostEqual(got, want, places=9)
        self.assertAlmostEqual(mixed['through_flow_fraction'], 1.0, places=9)
        # Item E: the check is weighted by face area; without face area vectors it fails the job (31301db fell back to unit
        # weights and the face centres).
        self.assertEqual(self.flow(rows, CORE, area=False), {'thrown': 'Radiator face areas unreadable: the flow through the face cannot be checked'})

    def test_a_downstream_face_a_stale_report_points_at_is_refused_and_never_framed_from_downstream(self):
        # Item 5: d9a9d98 took the saved report's face as named and put the camera on the side away from the core, so a stale
        # report selecting the downstream face (core in front of it along the flow) put the camera downstream of the radiator.
        downstream_x = CORE[0] - (FACE_X - CORE[0])
        downstream = self.flow(grid_rows(x=downstream_x), CORE)
        self.assertEqual(downstream['rejected'], 'the flow leaves the radiator core through it (a downstream face)')
        self.assertNotIn('direction_to_camera', downstream)
        self.assertAlmostEqual(downstream['through_flow_fraction'], -1.0, places=9)
        # Flow running along the face (none through it), no flow at all, and a core centre on the plane cannot pass either.
        along = self.flow(grid_rows(), CORE, velocity=(0.0, 0.0, 5.0))
        self.assertEqual(along['rejected'], 'too little flow crosses it into the radiator core')
        still = self.flow(grid_rows(), CORE, velocity=(0.0, 0.0, 0.0))
        self.assertEqual(still['rejected'], 'no flow at the face')
        level = self.flow(grid_rows(), [FACE_X + 0.0005, CORE[1], CORE[2]])
        self.assertTrue(level['rejected'].startswith('radiator core centre within 0.001 m of the face plane'))
        # A face table with no velocity cannot be checked: the job fails.
        rows = [r[:5] + [r[4], 0.0, 0.0] for r in grid_rows()]
        main = rows_java(rows) + ('    double[] c=(double[])radiatorFaceStats(rows).get("centroid_m");\n'
                                  '    try{radiatorFlow(rows,c,new double[]{1,0,0},%s);System.out.println("checked");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n' % jlist(CORE))
        self.assertEqual(self.java(main, 'NoVelocity').strip(), 'Radiator face velocity unreadable: the flow through the face cannot be checked')

    def test_candidates_are_verified_by_flow_and_the_named_boundaries_are_tried_when_no_report_face_passes(self):
        # Every face of a candidate goes through radiatorFlow; a refused one is recorded and the next is tried. The upstream-named
        # boundaries are the candidates only while no report face has passed; none passing at all fails the job (item 3 test).
        self.assertIn('Map<String,Object> flow=radiatorFlow(faceRows,centroid,normal,core);', RADIATOR)
        self.assertIn('if(flow.containsKey("rejected")){record.put("rejected",flow.get("rejected"));continue;}', RADIATOR)
        self.assertIn('for(int s=0;s<sources.length&&passed.isEmpty();s++){', RADIATOR)
        self.assertIn('for(NamedObject part:s==0?reportFaces:namedFaces){', RADIATOR)
        # The camera stands on the side the flow comes from, as radiatorFlow found it; the face table reads the velocity.
        self.assertIn('Map<String,Object> camera=radiatorCamera(rows,centroid,(double[])flow.get("direction_to_camera"));', RADIATOR)
        self.assertIn('tableFields.addAll(List.of(velocity));', RADIATOR)
        self.assertIn('"flow",flow,', RADIATOR)

    def test_the_core_is_the_radiator_region_the_face_belongs_to_and_never_guessed_by_distance(self):
        # Review round 2 of PR #307, item F: 31301db took the radiator region whose bounds centre was nearest the face. The core is
        # now the radiator region the boundary belongs to: its own region, else the one radiator region it shares an interface
        # with; anything else (no radiator region, two, or a part that is not a region boundary) fails the job.
        cases = [('own', 'Radiator Upstream', 'Radiator', [], ['Radiator']),
                 ('interface', 'Cooling System.Rad.Radiator Upstream', 'Fluid', ['Fluid', 'Radiator'], ['Radiator']),
                 ('left of two', 'Upstream L', 'Fluid', ['Radiator Left', 'Fluid'], ['Radiator Left', 'Radiator Right']),
                 ('fan only', 'Fan Inlet', 'Fluid', ['Fluid', 'Fan'], ['Radiator']),
                 ('two cores', 'Both', 'Fluid', ['Fluid', 'Radiator Left', 'Fluid', 'Radiator Right'], ['Radiator Left', 'Radiator Right']),
                 ('none', 'Wall', 'Fluid', [], ['Radiator'])]
        def strings(values):
            return 'Arrays.asList(%s)' % ','.join(json.dumps(v) for v in values)
        main = ''.join('    try{System.out.println("%s="+json(radiatorOwner(%s,%s,%s,%s)));}catch(IllegalStateException e){System.out.println("%s=thrown: "+e.getMessage());}\n'
                       % (name, json.dumps(face), json.dumps(region), strings(across), strings(radiators), name) for name, face, region, across, radiators in cases)
        out = dict(line.split('=', 1) for line in self.java(main, 'Owner').splitlines())
        own, interface, left = json.loads(out['own']), json.loads(out['interface']), json.loads(out['left of two'])
        self.assertEqual((own['radiator_region'], own['how']), ('Radiator', 'a boundary of the radiator region'))
        self.assertEqual((interface['radiator_region'], interface['how']), ('Radiator', 'a boundary of region "Fluid" on an interface with the radiator region'))
        self.assertEqual(left['radiator_region'], 'Radiator Left')
        self.assertEqual(out['fan only'], 'thrown: The radiator region face "Fan Inlet" belongs to cannot be told: its region "Fluid" is not a radiator region and its interfaces reach no radiator region')
        self.assertEqual(out['two cores'], 'thrown: The radiator region face "Both" belongs to cannot be told: its region "Fluid" is not a radiator region and its interfaces reach [Radiator Left, Radiator Right]')
        self.assertTrue(out['none'].startswith('thrown: The radiator region face "Wall" belongs to cannot be told'))
        # In STAR: the boundary is the part itself or, for a part surface (the saved report on the UC27 runs selects the part
        # surface "Cooling System.Rad.Radiator Upstream"), the boundary STAR assigns it to; then that boundary's own region and
        # the regions of its interfaces. Anything else, or a part surface assigned to no boundary, fails.
        self.assertIn('Boundary boundary=part instanceof Boundary own?own:part instanceof PartSurface surface?surface.getBoundary():null;', OWNER)
        self.assertIn('if(boundary==null)throw new IllegalStateException(', OWNER)
        self.assertIn('owner.put("boundary",boundary.getPresentationName());owner.put("candidate_kind",part instanceof Boundary?"region boundary":"part surface assigned to the boundary");', OWNER)
        self.assertIn('for(Interface link:boundary.getDependentInterfaces()){across.add(link.getRegion0().getPresentationName());across.add(link.getRegion1().getPresentationName());}', OWNER)
        self.assertIn('Map<String,Object> owner=radiatorOwner(part.getPresentationName(),boundary.getRegion().getPresentationName(),across,radiatorNames);', OWNER)
        self.assertIn('Map<String,Object> owner=radiatorOwnerOf(part,radiatorNames);', RADIATOR)
        self.assertIn('double[] core=cores.get(radiatorNames.indexOf((String)owner.get("radiator_region")));', RADIATOR)
        # Nothing is chosen by distance any more.
        self.assertNotIn('radiatorNearest', JAVA)

    # --- Several faces (item 4; review round 2 item H) ---------------------------------------------------------------------
    def test_a_part_splits_only_into_a_left_and_a_right_face_across_a_clear_band_at_y_zero_whatever_the_cell_size(self):
        # Review round 2 item H, round 3 item 6: one rule only, a left (y < 0) and a right (y > 0) face, decided from the geometry.
        # With face centroids on both sides of y = 0, a = the largest y of the faces with centroid y < 0 and b = the smallest y of
        # those with centroid y > 0 (STAR's bounds of each side, so each face's own extent counts), and the part splits iff
        # b - a > RADIATOR_SPLIT_BAND x the part's y extent (its bounds). On 6df5f6e a sqrt(area)/2 estimate of each face's reach
        # made the reviewer's panels (y -0.50..-0.1005 and +0.1005..+0.50) one face on 60 mm cells and two on 10 mm cells. Faces
        # are tiled in Java at 60 mm, 10 mm and 4:1 cells both ways; each side's bounds are its tiles' true extents.
        spans = {'reviewer panels': [(-0.50, -0.1005), (0.1005, 0.50)], 'across': [(-0.28, 0.32)], 'pair': [(-0.53, -0.34), (0.34, 0.53)],
                 'pair right first': [(0.34, 0.53), (-0.53, -0.34)], 'one side': [(-0.53, -0.34)], 'close': [(-0.2, -0.01), (0.01, 0.2)],
                 'three': [(-0.53, -0.45), (-0.3, -0.2), (0.34, 0.53)]}
        names = list(spans)
        cells = [(0.06, 0.06), (0.01, 0.01), (0.06, 0.015), (0.015, 0.06)]
        literal = ','.join(jlist([names.index(name), y0, y1]) for name in names for y0, y1 in spans[name])
        main = ('    double[][] spans={%s};double[][] cells={%s};\n' % (literal, ','.join(jlist(c) for c in cells)) +
                '    for(double[] h:cells)for(int c=0;c<%d;c++){List<double[]> rows=new ArrayList<>();double a=Double.NEGATIVE_INFINITY,b=Double.POSITIVE_INFINITY,lo=Double.POSITIVE_INFINITY,hi=Double.NEGATIVE_INFINITY;\n' % len(names) +
                '      for(double[] s:spans)if(s[0]==c){long ny=Math.max(1,Math.round((s[2]-s[1])/h[0])),nz=Math.max(1,Math.round(0.3/h[1]));double dy=(s[2]-s[1])/ny,dz=0.3/nz;\n'
                '        for(int i=0;i<ny;i++)for(int j=0;j<nz;j++){double y=s[1]+dy*(i+.5);rows.add(new double[]{-0.65,y,0.06+dz*(j+.5),0,dy*dz});\n'
                '          lo=Math.min(lo,y-dy/2);hi=Math.max(hi,y+dy/2);if(y<0)a=Math.max(a,y+dy/2);if(y>0)b=Math.min(b,y-dy/2);}}\n'
                '      List<List<double[]>> groups=radiatorBothSides(rows)&&radiatorApart(a,b,lo,hi)?radiatorSides(rows):List.of(rows);\n'
                '      List<Object> areas=new ArrayList<>();List<double[]> centroids=new ArrayList<>();\n'
                '      for(List<double[]> g:groups){Map<String,Object> st=radiatorFaceStats(g);areas.add(st.get("total_area_m2"));centroids.add((double[])st.get("centroid_m"));}\n'
                '      System.out.println(json(map("h",h,"case",c,"areas",areas,"centroids",centroids,"chosen",radiatorChoose(centroids))));}\n')
        out = [json.loads(line) for line in self.java(main, 'Split').splitlines()]
        got = {(tuple(o['h']), names[o['case']]): o for o in out}
        expected = {'reviewer panels': [0.3995 * 0.3, 0.3995 * 0.3], 'across': [0.6 * 0.3], 'pair': [0.19 * 0.3, 0.19 * 0.3],
                    'pair right first': [0.19 * 0.3, 0.19 * 0.3], 'one side': [0.19 * 0.3], 'close': [0.38 * 0.3], 'three': [0.18 * 0.3, 0.19 * 0.3]}
        for h in cells:
            for name in names:
                with self.subTest(cells=h, case=name):
                    o = got[(h, name)]
                    self.assertEqual(len(o['areas']), len(expected[name]))
                    for area, want in zip(o['areas'], expected[name]):
                        self.assertAlmostEqual(area, want, places=12)
                    if len(o['areas']) == 2:
                        self.assertLess(o['centroids'][0][1], 0, 'the left face first')
                        self.assertGreater(o['centroids'][1][1], 0)
                        self.assertEqual(o['chosen'], 0, 'the face with the most negative centroid y')
        # The decision itself: the gap between the sides against the band; a side overlapping y = 0 or the other side is no gap.
        main = ('    System.out.println(radiatorApart(-0.1005,0.1005,-0.5,0.5)+" "+radiatorApart(-0.05,0.05,-0.5,0.5)+" "+radiatorApart(0.0,0.0,-0.3,0.3)+" "+radiatorApart(0.02,-0.02,-0.3,0.3));\n'
                '    try{radiatorApart(Double.NaN,0.1,-0.5,0.5);System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage().startsWith("Radiator face side bounds unreadable"));}\n'
                '    System.out.println(radiatorBothSides(List.of(new double[]{0,-0.1,0,0,1},new double[]{0,0.1,0,0,1}))+" "+radiatorBothSides(List.of(new double[]{0,-0.1,0,0,1},new double[]{0,-0.2,0,0,1})));\n')
        self.assertEqual(self.java(main, 'Apart').split(), ['true', 'false', 'false', 'false', 'true', 'true', 'false'])
        self.assertEqual(float(constant('RADIATOR_SPLIT_BAND')), 0.1)
        self.assertNotIn('radiatorSplit(', JAVA)
        self.assertNotIn('Math.sqrt(r[4])/2', JAVA, 'no area-derived face size')
        self.assertNotIn('radiatorSeparate', JAVA)
        self.assertNotIn('RADIATOR_SEPARATE_GAP_M', JAVA)
        # Of several usable upstream faces the most negative centroid y is shown, wherever it is listed.
        main = '    System.out.println(radiatorChoose(Arrays.asList(new double[]{0,0.4,0},new double[]{0,-0.4,0}))+" "+radiatorChoose(Arrays.asList(new double[]{0,-0.4,0},new double[]{0,0.4,0})));\n'
        self.assertEqual(self.java(main, 'Choose').strip(), '1 0')
        # In STAR: only a part with centroids on both sides gets its two side thresholds; their bounds are a and b, the part's
        # bounds its extent. The record says which was chosen and that another exists.
        self.assertIn('if(radiatorBothSides(rows)){', RADIATOR)
        self.assertIn('Bounds3D leftBounds=scene.computeBoundsForParts(List.of(sides[0])),rightBounds=scene.computeBoundsForParts(List.of(sides[1]));', RADIATOR)
        self.assertIn('boolean apart=radiatorApart(leftBounds.getUpper(1),rightBounds.getLower(1),lower[1],upper[1]);', RADIATOR)
        self.assertIn('if(apart)groups=radiatorSides(rows);', RADIATOR)
        self.assertLess(RADIATOR.index('if(radiatorBothSides(rows)){'), RADIATOR.index('for(int k=0;k<groups.size();k++){'))
        self.assertIn('"another_upstream_face",!others.isEmpty(),"other_upstream_faces",others', RADIATOR)
        self.assertIn('"chosen_face",map("part",facePart.getPresentationName(),"group",passed.get(pick).get("group"),"centroid_m",centroid,"rule",', RADIATOR)
        self.assertIn('int pick=radiatorChoose(centroids);', RADIATOR)

    def test_only_the_chosen_group_is_drawn_and_its_drawn_area_must_match_within_one_percent(self):
        # Review round 2, item H: a split part draws only the chosen side (a threshold of the part on y at 0; no face lies within the
        # split band of it), and the area STAR draws must equal the chosen face's area within RADIATOR_DRAWN_AREA_TOLERANCE.
        cases = [('same', 1.0, 1.0), ('inside', 1.0099, 1.0), ('below', 0.9901, 1.0), ('over', 1.011, 1.0), ('under', 0.989, 1.0),
                 ('nan', 'Double.NaN', 1.0), ('zero face', 0.0, 0.0)]
        main = ''.join('    try{System.out.println("%s="+json(radiatorDrawnArea(%s,%s)));}catch(IllegalStateException e){System.out.println("%s=thrown: "+e.getMessage());}\n'
                       % (name, drawn, chosen, name) for name, drawn, chosen in cases)
        out = dict(line.split('=', 1) for line in self.java(main, 'Drawn').splitlines())
        for name in ('same', 'inside', 'below'):
            check = json.loads(out[name])
            self.assertEqual(check['tolerance'], 0.01)
            self.assertLessEqual(abs(check['relative_difference']), 0.01)
        for name in ('over', 'under', 'nan', 'zero face'):
            self.assertTrue(out[name].startswith('thrown: Radiator still draws '), (name, out[name]))
        self.assertEqual(float(constant('RADIATOR_DRAWN_AREA_TOLERANCE')), 0.01)
        # In STAR: an unsplit part is drawn whole, exactly as approved; a split part through a threshold on Position[1].
        self.assertIn('List<NamedObject> face=List.of(facePart);', RADIATOR)
        self.assertIn('if(groupCount>1){', RADIATOR)
        side = JAVA[JAVA.index('  private static ThresholdPart radiatorSide('):JAVA.index('  // Radiator face still (the RADIATOR_* helpers')]
        self.assertIn('side.setFieldFunction(sim.getFieldFunctionManager().getFunction("Position").getComponentFunction(1));side.setMode(ThresholdMode.BETWEEN_TAG);', side)
        self.assertIn('double[] y=left?new double[]{partLower-1,0}:new double[]{0,partUpper+1};', side)
        self.assertIn('face=List.of(((ThresholdPart[])chosen[9])[group]);', RADIATOR)
        self.assertIn('faceShown.getInputParts().setObjects(face);', RADIATOR)
        # The drawn area: STAR's face table of exactly what is drawn, summed, against the chosen face; before anything is written.
        self.assertIn('faceTable(sim,volume,face,tableFields,drawnCsv);', RADIATOR)
        self.assertIn('Map<String,Object> drawnCheck=radiatorDrawnArea(drawnArea,(Double)stats.get("total_area_m2"));', RADIATOR)
        self.assertLess(RADIATOR.index('radiatorDrawnArea('), RADIATOR.index('Files.write(out.resolve("render-config.json"),configBytes);'))
        self.assertIn('"drawn",drawnCheck,', RADIATOR)
        # The context leaves out the whole chosen part, as before.
        self.assertIn('Set<NamedObject> faceSet=Set.of(facePart);', RADIATOR)

    def test_a_report_part_with_no_faces_is_absent_and_area_is_required(self):
        # Review round 2, item I: 31301db counted every part the saved report selects, so a report whose only part has no faces on
        # the volume mesh (STAR has no bounds for it) and a sim with no radiator region failed the job instead of skipping. Such a
        # part is now affirmatively no face from the report; a part that exists but cannot be read still fails (nothing is caught).
        self.assertIn('(scene.computeBoundsForParts(List.of(part)).verifyInitialized()?reportFaces:reportEmpty).add(part);', RADIATOR)
        self.assertLess(RADIATOR.index('Scene scene=sim.getSceneManager().createScene('), RADIATOR.index('for(star.base.report.Report report:'))
        self.assertLess(RADIATOR.index('?reportFaces:reportEmpty).add(part);'), RADIATOR.index('if(radiators.isEmpty()){'))
        self.assertEqual(RADIATOR.count('"report_parts_without_faces",boundedNames(regionNames(reportEmpty))'), 3, 'both skips and the rendered record')
        self.assertEqual(RADIATOR.count('createScene('), 1)
        self.assertNotIn('catch', RADIATOR)
        # Item E: the Area field function is required; there is no unweighted path.
        self.assertIn('if(areaVector==null)throw new IllegalStateException(', RADIATOR)
        self.assertNotIn('boolean weighted', RADIATOR)
        self.assertIn('"face_table",map("faces",rows.size(),"weighted_by","face area")', RADIATOR)

    def test_the_camera_looks_square_on_from_the_given_side_with_z_up(self):
        rows = grid_rows()
        # The 8067181 flow comes from +X: the camera looks from there, square-on.
        upstream = self.camera(rows, (1.0, 0.0, 0.0))
        camera = upstream['camera']
        for got, want in zip(camera['direction_to_camera'], [1.0, 0.0, 0.0]):
            self.assertAlmostEqual(got, want, places=9)
        for got, want in zip(camera['up'], [0.0, 0.0, 1.0]):
            self.assertAlmostEqual(got, want, places=9)
        # Right on screen is +Y: seen from upstream, the car's left (+Y) is on the right, as in the approved prototype view.
        self.assertAlmostEqual(camera['right'][1], 1.0, places=9)
        self.assertTrue(camera['side_rule'].startswith('the side the flow comes from'))
        self.assertAlmostEqual(camera['camera_eye'][0] - camera['camera_focal'][0], builder.RADIATOR_FRAMING['eye_distance_m'])
        self.assertAlmostEqual(camera['camera_focal'][0], FACE_X, places=9)
        flipped = self.camera(rows, (-1.0, 0.0, 0.0))['camera']
        self.assertAlmostEqual(flipped['direction_to_camera'][0], -1.0, places=9)
        # The plane distance is positive towards the camera: the context slab [-0.5, -0.002] lies behind the face.
        distance = upstream['distance']
        def evaluate(point):
            return eval(distance.replace('$$Position[0]', repr(point[0])).replace('$$Position[1]', repr(point[1])).replace('$$Position[2]', repr(point[2])))
        self.assertAlmostEqual(evaluate(upstream['centroid']), 0.0, places=9)
        self.assertAlmostEqual(evaluate([FACE_X + 0.1, -0.4, 0.2]), 0.1, places=9)
        self.assertAlmostEqual(evaluate(CORE), CORE[0] - FACE_X, places=9)

    def test_the_face_fills_its_frame_whichever_side_binds_and_the_legend_stays_clear(self):
        for name, y, z in (('8067181 (tall: height binds)', FACE_Y, FACE_Z), ('wide face (width binds)', (-0.7, -0.1), (0.15, 0.30))):
            with self.subTest(name):
                rows = grid_rows(y=y, z=z)
                result = self.camera(rows)
                camera = result['camera']
                scale, aspect = camera['parallel_scale'], 3840 / 2160
                right, up, focal = camera['right'], camera['up'], camera['camera_focal']
                # Project every face centre to image fractions: the face spans the frame on its binding side, centred in the frame.
                xs, ys = [], []
                for r in rows:
                    d = [r[k] - focal[k] for k in range(3)]
                    xs.append(0.5 + sum(a * b for a, b in zip(d, right)) / (2 * scale * aspect))
                    ys.append(0.5 + sum(a * b for a, b in zip(d, up)) / (2 * scale))
                fx, fy = builder.RADIATOR_FRAMING['frame_x'], builder.RADIATOR_FRAMING['frame_y']
                self.assertAlmostEqual((min(xs) + max(xs)) / 2, (fx[0] + fx[1]) / 2, places=9)
                self.assertAlmostEqual((min(ys) + max(ys)) / 2, (fy[0] + fy[1]) / 2, places=9)
                width, height = max(xs) - min(xs), max(ys) - min(ys)
                if camera['fit_binding'] == 'face_height':
                    self.assertAlmostEqual(height, fy[1] - fy[0], places=9); self.assertLessEqual(width, fx[1] - fx[0] + 1e-12)
                else:
                    self.assertAlmostEqual(width, fx[1] - fx[0], places=9); self.assertLessEqual(height, fy[1] - fy[0] + 1e-12)
                frame = camera['face_frame_x0_x1_y0_y1']
                self.assertAlmostEqual(frame[0], min(xs), places=9); self.assertAlmostEqual(frame[3], max(ys), places=9)
                legend = result['legend']
                self.assertEqual((legend['orientation'], legend['labels'], legend['format'], legend['title']), ('vertical', 11, '%.1f', 'Pressure Coefficient'))
                box = legend['box_x0_x1_y0_y1']
                self.assertGreater(box[0], frame[1], 'the legend lies right of the face')
                self.assertLessEqual(box[1], 1.0)
        # The tall 8067181 face matches the approved prototype's framing.
        tall = self.camera(grid_rows())['camera']
        self.assertEqual(tall['fit_binding'], 'face_height')
        self.assertAlmostEqual(tall['parallel_scale'], (FACE_Z[1] - FACE_Z[0]) / (2 * 0.82), places=12)

    def test_a_face_with_no_extent_or_a_legend_that_would_cover_the_face_is_refused(self):
        main = ('    List<double[]> rows=new ArrayList<>();for(int i=0;i<30;i++)rows.add(new double[]{-0.65,-0.4,0.2,0.1*i,1});\n'
                '    try{radiatorCamera(rows,new double[]{-0.65,-0.4,0.2},new double[]{1,0,0});System.out.println("accepted");}\n'
                '    catch(IllegalStateException e){System.out.println(e.getMessage());}\n'
                '    try{radiatorLegend("Pressure Coefficient",new double[]{0.06,0.95,0.08,0.90});System.out.println("accepted");}\n'
                '    catch(IllegalStateException e){System.out.println(e.getMessage().startsWith("Radiator still legend overlaps the face"));}\n')
        out = self.java(main).splitlines()
        self.assertEqual(out, ['Radiator face has no extent on screen', 'true'])

    def test_the_report_faces_are_tried_first_then_upstream_boundaries_of_every_radiator_region(self):
        report = RADIATOR.index('if(report.getPresentationName().equals(RADIATOR_REPORT))')
        boundary = RADIATOR.index('if(radiatorUpstreamBoundary(boundary.getPresentationName())')
        self.assertLess(report, boundary)
        self.assertIn('for(Region radiator:radiators)for(Boundary boundary:radiator.getBoundaryManager().getObjects())', RADIATOR)
        # Each candidate part needs bounds and a varying field over it.
        self.assertIn('String rejected=radiatorFaceRejected(lower,upper,range[0],range[1]);', RADIATOR)
        # No coordinate is hard-coded: the camera comes from the face, its plane and the flow through it only.
        self.assertNotRegex(RADIATOR, r'-?0\.6\d{2}')


if __name__ == '__main__':
    unittest.main()
