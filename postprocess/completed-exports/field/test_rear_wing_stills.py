"""Rear wing stills (the team, 2026-11-26): the two bottom stills with only the rear wing shown, zoomed on the wing."""
import json
import re
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import builder
from test_builder import SOURCE
from test_contracts import load_module
from test_requested_renders import (UC27_BOTTOM_TITLES, UC27_CAR, bottom_camera, bottom_legend_box, boxes_overlap, java_number,
                                    run_java, stills_helpers)

JAVA = (builder.TEMPLATES / 'ExportResultSweep4K.java').read_text()
BOTTOM = JAVA[JAVA.index('  private void exportBottom('):JAVA.index('  private void exportStills(')]
# An invented rear wing (it sets the car's lowest x and highest z, so those two are the car's own values).
UC27_WING = ([UC27_CAR[0][0], -0.45, 0.49], [-1.21, 0.0, UC27_CAR[1][2]])


def car(lo, hi):
    return 'new double[]{%r,%r,%r},new double[]{%r,%r,%r}' % (*lo, *hi)


class RearWingStillsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_targets_follow_the_full_car_bottom_stills_and_share_their_allocation(self):
        self.assertEqual(builder.REAR_WING_STILLS, ('bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress',
                                                    'rear-stills-rear-wing-pressure', 'rear-stills-rear-wing-wall-shear-stress'))
        # The full-car bottom stills, their rear wing variants, the Cp sweep (PR #290, stacked on this), then the radiator still last.
        self.assertEqual(builder.TARGETS[-8:], builder.BOTTOM_STILLS + builder.REAR_WING_STILLS + builder.CP_SWEEP + builder.RADIATOR_STILLS)
        # Each rear wing still keeps its full-car counterpart's surface: one wall shear (and one pressure) code path for all.
        self.assertEqual(builder.REAR_WING_COUNTERPART, {
            'bottom-stills-rear-wing-pressure': 'bottom-stills-pressure', 'bottom-stills-rear-wing-wall-shear-stress': 'bottom-stills-wall-shear-stress',
            'rear-stills-rear-wing-pressure': 'bottom-stills-pressure', 'rear-stills-rear-wing-wall-shear-stress': 'bottom-stills-wall-shear-stress'})
        for target in builder.REAR_WING_STILLS:
            self.assertIn(target, builder.BOUNDED_TARGETS)
            # Optional extras request what they need: 8 min (the slowest measured job took 2.9 min), 5.47 core-h each.
            allocation = builder.render_allocation(target, auto=True)
            self.assertEqual({k: allocation[k] for k in ('kind', 'cpus', 'memory_gib', 'minutes', 'runner_deadline', 'guard_gib')},
                             dict(kind='wing-still', cpus=32, memory_gib=160, minutes=8, runner_deadline=420, guard_gib=144))
            self.assertAlmostEqual(allocation['core_hour_cap'], 160 / 3.9 * 8 / 60)
            self.assertLess(4 * allocation['core_hour_cap'], 22)
            package = self.root / ('alloc-' + target)
            builder.prepare(SOURCE, target, package, auto=True)
            self.assertIn('#SBATCH --time=00:08:00', (package / 'job.sh').read_text())
        self.assertEqual(builder.render_allocation('bottom-stills-pressure', auto=True)['minutes'], 20)  # the full-car stills are unchanged

    def test_contracts_differ_from_the_full_car_still_only_in_target_framing_and_shown_parts(self):
        for target, full in builder.REAR_WING_COUNTERPART.items():
            with self.subTest(target=target):
                package = self.root / target
                plan = builder.prepare(SOURCE, target, package)
                self.assertIsNone(plan['encoder'])
                manifest = json.loads((package / 'manifest.json').read_text())
                behind = target.startswith('rear-stills-')
                view, image = ('minus-x', 'stills/rear-minus-x.png') if behind else ('minus-z', 'stills/bottom-minus-z.png')
                self.assertEqual((manifest['targets'], manifest['views'], manifest['images'], manifest['video_encoder']),
                                 ([target], [view], 1, False))
                contract = json.loads((package / ('contracts/%s.json' % target)).read_text())
                original = json.loads((builder.TEMPLATES / ('contracts/%s.json' % full)).read_text())
                self.assertEqual(contract.pop('shown_parts'), builder.REAR_WING_PARTS)
                self.assertEqual(contract.pop('lighting'), builder.REAR_WING_LIGHTING)
                self.assertEqual(contract.pop('camera_framing'), builder.REAR_WING_BEHIND_FRAMING if behind else builder.REAR_WING_FRAMING)
                self.assertEqual((contract.pop('views'), contract.pop('image')), ([view], image))
                self.assertEqual(contract.pop('sweep_id'), target)
                for key in ('camera_framing', 'sweep_id', 'views', 'image'):
                    original.pop(key)
                self.assertEqual(contract, original)
                encoder = load_module(package / 'encode_video.py')
                with self.assertRaisesRegex(ValueError, 'no video encoder'):
                    encoder._validate_contract(self.root, package)

    def test_builder_refuses_a_drifted_rear_wing_contract(self):
        templates = self.root / 'templates'
        shutil.copytree(builder.TEMPLATES, templates)
        for target, key, wrong in [
                ('bottom-stills-rear-wing-pressure', 'camera_framing', builder.BOTTOM_FRAMING),
                ('bottom-stills-rear-wing-pressure', 'shown_parts', dict(builder.REAR_WING_PARTS, boundaries=['Rear Wing', 'Wing Mounting'])),
                ('bottom-stills-rear-wing-pressure', 'surface', builder.BOTTOM_SURFACE['bottom-stills-wall-shear-stress']),
                ('bottom-stills-rear-wing-wall-shear-stress', 'legend', dict(builder.BOTTOM_LEGEND, y=0.3)),
                ('bottom-stills-rear-wing-wall-shear-stress', 'image', 'stills/rear-wing.png'),
                ('bottom-stills-rear-wing-wall-shear-stress', 'lighting', dict(builder.REAR_WING_LIGHTING, specular=0.5)),
                ('rear-stills-rear-wing-pressure', 'camera_framing', builder.REAR_WING_FRAMING),
                ('rear-stills-rear-wing-pressure', 'image', 'stills/bottom-minus-z.png'),
                ('rear-stills-rear-wing-wall-shear-stress', 'views', ['minus-z']),
                ('rear-stills-rear-wing-wall-shear-stress', 'surface', builder.BOTTOM_SURFACE['bottom-stills-pressure']),
                ('bottom-stills-pressure', 'lighting', builder.REAR_WING_LIGHTING),
                ('bottom-stills-pressure', 'shown_parts', builder.REAR_WING_PARTS)]:
            with self.subTest(target=target, key=key):
                path = templates / 'contracts' / (target + '.json')
                original = path.read_bytes()
                contract = json.loads(original); contract[key] = wrong
                path.write_text(json.dumps(contract), encoding='utf-8', newline='\n')
                with patch.object(builder, 'TEMPLATES', templates):
                    with self.assertRaisesRegex(ValueError, 'contract differs'):
                        builder.prepare(SOURCE, target, self.root / 'refused')
                self.assertFalse((self.root / 'refused').exists())
                path.write_bytes(original)

    def test_contract_policy_binds_the_macro_constants(self):
        framing, parts = builder.REAR_WING_FRAMING, builder.REAR_WING_PARTS
        self.assertEqual([java_number(JAVA, n) for n in ('REAR_WING_LEFT', 'REAR_WING_RIGHT')], framing['frame_x'])
        self.assertEqual([java_number(JAVA, n) for n in ('REAR_WING_BOTTOM', 'REAR_WING_TOP')], framing['frame_y'])
        self.assertEqual([java_number(JAVA, 'REAR_WING_MIN_M'), java_number(JAVA, 'REAR_WING_MAX_M')], [parts['min_extent_m'], parts['max_extent_m']])
        self.assertIn('REAR_WING_BOUNDARIES=List.of("Rear Wing");', JAVA)
        self.assertEqual(parts['boundaries'], ['Rear Wing'])
        self.assertIn('BOTTOM_REAR_WING_PRESSURE="bottom-stills-rear-wing-pressure",BOTTOM_REAR_WING_WALL_SHEAR="bottom-stills-rear-wing-wall-shear-stress"', JAVA)
        for key in ('view', 'direction_to_camera_xyz', 'up_xyz', 'projection', 'screen'):
            self.assertEqual(framing[key], builder.BOTTOM_FRAMING[key])
        # The wing frame keeps the full-car legend clear and leaves a margin on every side.
        self.assertGreaterEqual(framing['frame_y'][0], builder.BOTTOM_FRAMING['frame_y'][0])
        self.assertLess(framing['frame_y'][1], 1); self.assertGreater(framing['frame_x'][0], 0); self.assertLess(framing['frame_x'][1], 1)
        # Both possible bindings fill 60-90% of the image (the team's check 3).
        self.assertTrue(0.6 <= framing['frame_x'][1] - framing['frame_x'][0] <= 0.9)
        self.assertTrue(0.6 <= framing['frame_y'][1] - framing['frame_y'][0] <= 0.9)
        for title in UC27_BOTTOM_TITLES:
            box = bottom_legend_box(title)
            self.assertFalse(boxes_overlap(box, framing['frame_x'] + framing['frame_y']), title)
        # From behind: camera -X looking forward along +X, level (+Z up), the same frame as from below.
        behind = builder.REAR_WING_BEHIND_FRAMING
        self.assertEqual((behind['view'], behind['direction_to_camera_xyz'], behind['up_xyz'], behind['projection']), ('minus-x', [-1, 0, 0], [0, 0, 1], 'parallel'))
        self.assertEqual((behind['frame_x'], behind['frame_y'], behind['fit']), (framing['frame_x'], framing['frame_y'], framing['fit']))
        self.assertIn('BEHIND_REAR_WING_PRESSURE="rear-stills-rear-wing-pressure",BEHIND_REAR_WING_WALL_SHEAR="rear-stills-rear-wing-wall-shear-stress"', JAVA)
        self.assertIn('BEHIND_VIEW="minus-x",BEHIND_IMAGE="%s"' % builder.BEHIND_IMAGE, JAVA)
        self.assertIn('BEHIND_DIRECTION={-1,0,0},BEHIND_UP={0,0,1}', JAVA)
        # Specular off for the rear wing stills only: lighting is [ambient, diffuse, specular, specular power].
        lighting = builder.REAR_WING_LIGHTING
        self.assertEqual(lighting['order'][int(java_number(JAVA, 'LIGHTING_SPECULAR'))], 'specular')
        self.assertEqual(java_number(JAVA, 'REAR_WING_SPECULAR'), lighting['specular'])

    def test_rear_wing_is_drawn_alone_with_the_full_car_source_colours_and_legend(self):
        # The saved source and every colour setting are chosen on the whole car before the rear wing narrows the parts.
        self.assertIn('boolean wallShear=bottomWallShear(id),rearWing=bottomRearWing(id),behind=bottomBehind(id);', BOTTOM)
        # Specular off only on the rear wing stills' new displayer, read back, before any image; the full-car stills keep the default.
        self.assertIn('if(rearWing){\n      double[] before=surface.getLighting().toDoubleArray(),applied=specularOff(before);', BOTTOM)
        self.assertIn('if(!Arrays.equals(after,applied))throw', BOTTOM)
        self.assertEqual(BOTTOM.count('setLighting('), 1)
        self.assertLess(BOTTOM.index('surface.setLighting('), BOTTOM.index('scene.printAndWait('))
        self.assertIn('if(lighting!=null)config.putAll(lighting);', BOTTOM)
        self.assertIn('List<NamedObject> wing=rearWingOnly(parts.canonical,NamedObject::getPresentationName);', BOTTOM)
        self.assertIn('surface.getInputParts().setObjects(rearWing?wing:car);', BOTTOM)
        self.assertIn('Map<String,Object> legendLayout=rearWing?bottomLegend(boxTitle,labels,format,REAR_WING_FRAME):bottomLegend(boxTitle,labels,format);', BOTTOM)
        order = ['original=wallShear?savedWallShear(candidates,builtInWallShear):surfacePressure(scalars)', 'createScene("Private bottom still "+id)',
                 'setObjects(rearWing?wing:car)', 'scene.computeBoundsForParts(wing)', 'bottomShownRearWing(shownCar,carLower,carUpper,',
                 '2*Math.sqrt(dot(shownSize,shownSize)),REAR_WING_FRAME,viewId,viewDirection,viewUp)', 'byte[] configBytes=json(config)', 'scene.printAndWait(']
        positions = [BOTTOM.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        # The source selection never sees the rear wing list.
        selection = BOTTOM[:BOTTOM.index('Displayer original=')]
        self.assertNotIn('wing)', selection.replace('wing.add(part)', ''))
        self.assertIn('"rear_wing",shownWing', BOTTOM)
        dispatch = JAVA[JAVA.index('  public void execute()'):]
        self.assertIn('env("AERO_SWEEP_ID").equals(BOTTOM_REAR_WING_PRESSURE)||env("AERO_SWEEP_ID").equals(BOTTOM_REAR_WING_WALL_SHEAR)||'
                      'env("AERO_SWEEP_ID").equals(BEHIND_REAR_WING_PRESSURE)||env("AERO_SWEEP_ID").equals(BEHIND_REAR_WING_WALL_SHEAR)){exportBottom(', dispatch)

    def test_java_rear_wing_is_mirrored_with_the_car_framed_and_refused_when_implausible(self):
        lower, upper = UC27_CAR
        wing_lo, wing_hi = UC27_WING
        main = ('    Map<String,Object> shownCar=bottomShownCar(%s);\n' % car(lower, upper) +
                '    Map<String,Object> wing=bottomShownRearWing(shownCar,%s,%s);\n' % (car(lower, upper), car(wing_lo, wing_hi)) +
                '    System.out.println(json(wing));\n'
                '    System.out.println(json(bottomCamera((double[])wing.get("shown_lower_xyz_m"),(double[])wing.get("shown_upper_xyz_m"),10,REAR_WING_FRAME)));\n'
                '    Map<String,Object> whole=bottomShownCar(new double[]{-1.9,-0.7,0},new double[]{0.9,0.7,1.2});\n'
                '    System.out.println(json(bottomShownRearWing(whole,new double[]{-1.9,-0.7,0},new double[]{0.9,0.7,1.2},new double[]{-1.9,-0.3,0.5},new double[]{-1.2,0.4,1.1})));\n')
        for lo, hi in (([-1.9, -0.45, 0.48], [-1.2, 0.0, 0.49]), ([-1.9, -0.45, 0.48], [-1.2, 0.0, 1.5]), ([-1.9, -0.45, 0.48], [4.0, 0.0, 1.1])):
            main += ('    try{bottomShownRearWing(shownCar,%s,%s);System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n'
                     % (car(lower, upper), car(lo, hi)))
        main += '    for(String id:new String[]{"bottom-stills-pressure","bottom-stills-wall-shear-stress","bottom-stills-rear-wing-pressure","bottom-stills-rear-wing-wall-shear-stress","rear-stills-rear-wing-pressure","rear-stills-rear-wing-wall-shear-stress"})System.out.println(bottomRearWing(id)+" "+bottomWallShear(id)+" "+bottomBehind(id)+" "+String.join(",",stillView(id))+" "+Arrays.toString(stillDirection(id))+" "+Arrays.toString(stillUp(id)));\n'
        main += '    try{bottomRearWing("streamline-stills");}catch(IllegalArgumentException e){System.out.println(e.getMessage());}\n'
        main += ('    System.out.println(json(bottomCamera((double[])wing.get("shown_lower_xyz_m"),(double[])wing.get("shown_upper_xyz_m"),10,REAR_WING_FRAME,"minus-x",stillDirection("rear-stills-rear-wing-pressure"),stillUp("rear-stills-rear-wing-pressure"))));\n'
                 '    System.out.println(Arrays.toString(specularOff(new double[]{0.3,0.6,0.8,12})));\n'
                 '    for(double[] bad:new double[][]{{1,2,3},{0,1,Double.NaN,12}})try{specularOff(bad);System.out.println("accepted");}catch(IllegalStateException e){System.out.println(e.getMessage());}\n')
        lines = run_java(self.root / 'wing', {'Wing': stills_helpers(JAVA, 'Wing', main)})['Wing'].splitlines()
        wing = json.loads(lines[0])
        reach = max(abs(wing_lo[1]), abs(wing_hi[1]))
        self.assertTrue(wing['mirrored'])
        self.assertEqual(wing['boundaries'], ['Rear Wing'])
        self.assertEqual(wing['shown_lower_xyz_m'], [wing_lo[0], -reach, wing_lo[2]])
        self.assertEqual(wing['shown_upper_xyz_m'], [wing_hi[0], reach, wing_hi[2]])
        camera = json.loads(lines[1])
        expected = bottom_camera([wing_lo[0], -reach, wing_lo[2]], [wing_hi[0], reach, wing_hi[2]], builder.REAR_WING_FRAMING)
        self.assertAlmostEqual(camera['parallel_scale'], expected['parallel_scale'], places=12)
        for a, b in zip(camera['camera_focal'], expected['focal']):
            self.assertAlmostEqual(a, b, places=12)
        # The mirrored span binds, so the wing fills exactly the frame height (70%), centred, not clipped.
        self.assertEqual(camera['fit_binding'], 'car_height')
        frame = camera['car_frame_x0_x1_y0_y1']
        self.assertAlmostEqual(frame[3] - frame[2], 0.70, places=12)
        self.assertGreater(frame[0], 0.10); self.assertLess(frame[1], 0.90)
        self.assertAlmostEqual(camera['camera_focal'][1], (sum(builder.REAR_WING_FRAMING['frame_y']) / 2 - 0.5) * 2 * camera['parallel_scale'], places=9)
        whole = json.loads(lines[2])
        self.assertFalse(whole['mirrored'])
        self.assertEqual((whole['shown_lower_xyz_m'], whole['shown_upper_xyz_m']), ([-1.9, -0.3, 0.5], [-1.2, 0.4, 1.1]))
        self.assertTrue(lines[3].startswith('No identifiable rear wing'))  # 1 cm tall: not a wing
        self.assertTrue(lines[4].startswith('No identifiable rear wing'))  # above the car
        self.assertTrue(lines[5].startswith('No identifiable rear wing'))  # longer than the car
        below_view, behind_view = 'minus-z,stills/bottom-minus-z.png [0.0, 0.0, -1.0] [0.0, -1.0, 0.0]', 'minus-x,stills/rear-minus-x.png [-1.0, 0.0, 0.0] [0.0, 0.0, 1.0]'
        self.assertEqual(lines[6:12], ['false false false ' + below_view, 'false true false ' + below_view, 'true false false ' + below_view,
                                       'true true false ' + below_view, 'true false true ' + behind_view, 'true true true ' + behind_view])
        self.assertEqual(lines[12], 'Unsupported bottom stills target streamline-stills')
        # From behind, level: screen right is -Y, up +Z; the mirrored span (0.90 m) against the wing's height (0.69 m).
        rear = json.loads(lines[13])
        self.assertEqual((rear['view'], rear['screen_right_xyz'], rear['screen_up_xyz']), ('minus-x', [-0.0, -1.0, 0.0], [0.0, 0.0, 1.0]))
        expected = bottom_camera([wing_lo[0], -reach, wing_lo[2]], [wing_hi[0], reach, wing_hi[2]], builder.REAR_WING_BEHIND_FRAMING)
        self.assertAlmostEqual(rear['parallel_scale'], expected['parallel_scale'], places=12)
        for a, b in zip(rear['camera_focal'], expected['focal']):
            self.assertAlmostEqual(a, b, places=12)
        frame = rear['car_frame_x0_x1_y0_y1']
        self.assertEqual(rear['fit_binding'], 'car_height')
        self.assertAlmostEqual(frame[3] - frame[2], 0.70, places=12)  # 60-90% of the frame height, and inside the frame (not clipped)
        self.assertTrue(0.10 < frame[0] < frame[1] < 0.90)
        self.assertLess(rear['camera_eye'][0], wing_lo[0])  # the camera is behind the wing
        self.assertEqual(lines[14], '[0.3, 0.6, 0.0, 12.0]')
        self.assertTrue(lines[15].startswith('Displayer lighting must be [ambient, diffuse, specular, specular power]'))
        self.assertTrue(lines[16].startswith('Displayer lighting is not finite'))


    def test_a_missing_or_renamed_rear_wing_is_a_source_bound_skip_found_before_the_strict_car_checks(self):
        # The presence check runs on the boundary names before carParts(), which itself requires a Rear Wing.
        check = BOTTOM.index('String missing=rearWingMissing(names);')
        self.assertLess(check, BOTTOM.index('CarParts parts=carParts(regions);'))
        self.assertIn('if(missing!=null){rearWingSkip(out,mode,targetHash,iteration,source,staged,volume,id,missing,names);return;}', BOTTOM)
        self.assertIn('for(Region region:regions)for(Boundary boundary:region.getBoundaryManager().getObjects())if(!regionInterface(boundary))names.add(boundary.getPresentationName());', BOTTOM)
        self.assertIn('if(rearWing){', BOTTOM[BOTTOM.index('Collection<Region> regions='):check])
        # Unreadable or implausible rear-wing bounds after finding the boundary must fail (retryable), never write a permanent skip (#308).
        self.assertNotIn('catch(IllegalStateException implausible){rearWingSkip(', BOTTOM)
        self.assertIn('if(!wingBounds.verifyInitialized())throw new IllegalStateException(REAR_WING_BOUNDARIES+" bounds unavailable");', BOTTOM)
        self.assertIn('shownWing=bottomShownRearWing(', BOTTOM)
        # The skip result: bound to the source and target, accepted, and an empty stills manifest naming the skip; never an image.
        skip = JAVA[JAVA.index('  private void rearWingSkip('):JAVA.index('  private void exportStills(')]
        for item in ('"sweep_id",id,"source_sha256",SOURCE_SHA', '"source_job",source.getParent().getFileName().toString()', '"iteration",iteration,"cells",volume.getCellCount()',
                     '"result",REAR_WING_SKIP,"rear_wing",map("found",false', 'Files.write(out.resolve("render-config.json"),configBytes)',
                     'acceptedConfig(out,fingerprint);', '"images",List.of(),"skip",REAR_WING_SKIP', 'out.resolve(mode+"-complete")'):
            self.assertIn(item, skip)
        self.assertNotIn('printAndWait', skip)
        self.assertIn('static final String REAR_WING_SKIP="no rear wing found";', JAVA)
        main = ('    for(List<String> names:List.of(List.of("Bodywork","Rear Wing","Wing Mounting"),List.of("Bodywork","Rear Wing Mounting","Wing Mounting"),'
                'List.of("Bodywork","rear wing"),List.of("Rear Wing","Rear Wing"),List.<String>of()))System.out.println(rearWingMissing(names));\n')
        lines = run_java(self.root / 'missing', {'Missing': stills_helpers(JAVA, 'Missing', main)})['Missing'].splitlines()
        self.assertEqual(lines, ['null', 'the sim has no boundary named "Rear Wing"', 'the sim has no boundary named "Rear Wing"',
                                 '2 boundaries are named "Rear Wing"', 'the sim has no boundary named "Rear Wing"'])

    def test_no_part_but_the_rear_wing_is_ever_drawn(self):
        # The drawn parts are exactly the Rear Wing boundary: mounts, swan necks and every look-alike name stay hidden.
        main = ('    List<String> car=List.of("Bodywork","Chassis","Front Wing","Rear Wing","Rear Wing Mounting","Wing Mounting","Rear Tires","Undertray","rear wing","Rear Wing ","Rear Wing.Main","Sidepods");\n'
                '    System.out.println(rearWingOnly(car,name->name));\n')
        lines = run_java(self.root / 'only', {'Only': stills_helpers(JAVA, 'Only', main)})['Only'].splitlines()
        self.assertEqual(lines, ['[Rear Wing]'])
        self.assertEqual(builder.REAR_WING_PARTS['boundaries'], ['Rear Wing'])
        # Structurally: one new displayer is drawn, and its only input list on the rear wing path is that filtered list.
        self.assertEqual(len(re.findall(r'\bcreate\w*Displayer\(', BOTTOM)), 2)  # the pressure scalar or the shear vector, never both
        self.assertEqual(re.findall(r'getInputParts\(\)\.(\w+)\(', BOTTOM), ['getObjects', 'setObjects'])
        self.assertEqual(BOTTOM.count('.setObjects('), 1)
        self.assertIn('surface.getInputParts().setObjects(rearWing?wing:car);', BOTTOM)
        self.assertEqual(re.findall(r'\bwing=([^;]+);', BOTTOM), ['rearWingOnly(parts.canonical,NamedObject::getPresentationName)'])
        self.assertNotRegex(BOTTOM, r'\bwing\.(add|addAll|set)\(')
        self.assertNotRegex(BOTTOM, r'addObjects\(|setVisibilityOverride|createPartDisplayer|createStreamDisplayer')

    def test_specular_off_reaches_the_new_rear_wing_displayer_only(self):
        # Two lighting changes in the whole macro: the new displayer of a rear wing still and the new face displayer of the radiator
        # still, each read back. No saved displayer, no scene light, no full-car still and no other target is touched.
        self.assertEqual(JAVA.count('setLighting('), 2)
        self.assertEqual(JAVA.count('getLighting('), 4)
        self.assertEqual(JAVA.count('faceShown.setLighting(new DoubleVector(lightingApplied));'), 1)
        block = BOTTOM[BOTTOM.index('    if(rearWing){\n      double[] before=surface.getLighting()'):]
        block = block[:block.index('\n    }\n') + 6]
        self.assertIn('surface.setLighting(new DoubleVector(applied));', block)
        self.assertIn('double[] after=surface.getLighting().toDoubleArray();', block)
        self.assertNotRegex(JAVA, r'\b(?:original|saved\w*|scalar|display|shown|legend|scene|lic|pressureSurface)\.setLighting\(')
        self.assertNotRegex(JAVA, r'LightManager|getLightManager|Light\b\(|setSpecular')
        self.assertIn('Displayer surface=wallShear?lic:pressureSurface;', BOTTOM)
        self.assertLess(BOTTOM.index('Displayer surface=wallShear?lic:pressureSurface;'), BOTTOM.index('surface.setLighting('))
        # The specular term alone is changed; every other lighting term is the new displayer's own.
        main = '    System.out.println(Arrays.toString(specularOff(new double[]{0.2,0.8,0.4,100})));\n'
        lines = run_java(self.root / 'spec', {'Spec': stills_helpers(JAVA, 'Spec', main)})['Spec'].splitlines()
        self.assertEqual(lines, ['[0.2, 0.8, 0.0, 100.0]'])
        # The contracts carry the lighting for the four rear wing stills and the radiator still, and nothing else does.
        for target in builder.TARGETS:
            contract = json.loads((builder.TEMPLATES / 'contracts' / (target + '.json')).read_text())
            expected = builder.REAR_WING_LIGHTING if target in builder.REAR_WING_STILLS else builder.RADIATOR_LIGHTING if target in builder.RADIATOR_STILLS else None
            self.assertEqual(contract.get('lighting'), expected, target)


if __name__ == '__main__':
    unittest.main()
