"""No SSH or compute: exact scheduler/config/count binding for the auto path."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import export_common as c
import export_operator as local
import export_remote as remote
import test_operator


class AutoOperatorTests(unittest.TestCase):
    def setUp(self):
        self.h = test_operator.Harness('runTest'); self.h.setUp(); self.addCleanup(self.h.doCleanups)
        h = self.h
        h.plan['auto_accept'] = True
        for row in h.plan['files']:
            path = h.package/row['name']
            if row['name'] in ('job.sh','encode.sh'):
                path.write_bytes(b'#!/bin/bash\n#SBATCH --cpus-per-task=64\n#SBATCH --mem=240G\n#SBATCH --time=00:45:00\n')
            if row['name'] == 'contracts/pressure-x.json':
                path.write_text(json.dumps({'frames': 2}))
            row.update(bytes=path.stat().st_size, sha256=c.sha(path.read_bytes()))
        (h.package/'export-plan.json').write_bytes(c.canonical(h.plan))
        local.prepare(h.package, h.root/'auto-state', 'cfdreader')
        h.operator = local.Operator(h.root/'auto-state', h.transport)
        h.operator.stage()

    def test_auto_render_skips_preview_and_recovers_one_exact_submit(self):
        h = self.h;h.fail_ack = True
        with self.assertRaises(Exception): h.operator.submit('render')
        h.fail_ack = False
        reply = h.operator.recover('render')
        self.assertEqual(len(h.jobs), 1)
        self.assertIn('AERO_AUTO_ACCEPT=1', next(v for v in h.calls[-2] if v.startswith('--export=')))
        self.assertEqual(reply['receipt']['stage'], 'render')

    def test_acceptance_requires_scheduler_config_marker_and_exact_frame_count(self):
        h = self.h
        receipt = h.operator.submit('render')['receipt']
        out, digest = h.output(receipt, 'render')
        (out/'frames').mkdir()
        for i in range(2): (out/'frames'/('frame-%04d.png'%i)).write_bytes(b'png'*30)
        with self.assertRaises((c.OperatorError, FileNotFoundError)): h.operator.send('accept',job_id=receipt['job_id'])
        (out/'machine-accepted').write_text(digest+'\n')
        value = h.operator.send('accept',job_id=receipt['job_id'])
        self.assertEqual(value['config_sha256'],digest)
        (out/'frames/frame-0002.png').write_bytes(b'png'*30)
        with self.assertRaises((c.OperatorError, FileNotFoundError)): h.operator.send('accept',job_id=receipt['job_id'])
        with self.assertRaises(c.OperatorError): h.operator.send('accept',job_id='999')

    def test_a_missing_output_of_a_completed_render_is_a_final_validation_error(self):
        # #270 item 11: a file missing from a COMPLETED render's output can't appear later, so acceptance names it
        # as a validation error at once instead of an unresolved outcome repeated until the 24 h deadline.
        h = self.h
        receipt = h.operator.submit('render')['receipt']
        out, digest = h.output(receipt, 'render')
        (out/'frames').mkdir()
        for i in range(2): (out/'frames'/('frame-%04d.png'%i)).write_bytes(b'png'*30)
        with self.assertRaisesRegex(c.OperatorError, 'Completed render output is missing on Fir'):
            h.operator.send('accept',job_id=receipt['job_id'])
        (out/'machine-accepted').write_text(digest+'\n')
        self.assertEqual(h.operator.send('accept',job_id=receipt['job_id'])['config_sha256'], digest)
        (out/'machine-accepted').unlink()
        with self.assertRaisesRegex(c.OperatorError, 'Completed render output is missing on Fir'):
            h.operator.send('accept',job_id=receipt['job_id'])

    def test_both_stills_variants_are_bounded_field_targets_without_an_encoder(self):
        self.assertEqual(c.STILLS, {'streamline-stills', 'streamline-stills-velocity'})
        self.assertLessEqual(c.STILLS, c.FIELDS)
        h = self.h
        for target in sorted(c.STILLS):
            plan = dict(h.plan, target=target)
            env = remote.stage_environment({'stage': 'render'}, Path(h.operator.operator['run_dir']), plan, h.operator.digest)[1]
            self.assertEqual(env, {'AERO_SWEEP_ID': target, 'AERO_EXPORT_MODE': 'render', 'AERO_AUTO_ACCEPT': '1'})
            with self.assertRaisesRegex(c.OperatorError, 'no video encoder'):
                remote.stage_environment({'stage': 'encode', 'config_sha256': 'b' * 64, 'render_job': '1'},
                                         Path(h.operator.operator['run_dir']), plan, h.operator.digest)
            with patch.dict(h.operator.plan, target=target), self.assertRaisesRegex(c.OperatorError, 'no video encoder'):
                h.operator.submit('encode', config_sha256='b' * 64)
            self.assertEqual(c.artifact_cap('stills/stream-0003-isometric.png'), c.IMAGE_CAP)

    def test_right_sized_render_requests_fit_the_fir_helper_job_cap(self):
        # The Fir helper re-reads job.sh: max(CPUs, GiB / 3.9) * hours must stay <= 96 before any submission.
        script = self.h.root / 'requested.sh'
        for body, hours in ((b'64\n#SBATCH --mem=240G\n#SBATCH --time=01:30:00', 96.0),
                            (b'32\n#SBATCH --mem=160G\n#SBATCH --time=01:00:00', 160 / 3.9),
                            (b'32\n#SBATCH --mem=160G\n#SBATCH --time=00:20:00', 160 / 3.9 / 3),
                            (b'128\n#SBATCH --mem=480G\n#SBATCH --time=00:23:00', 128 * 23 / 60)):
            script.write_bytes(b'#!/bin/bash\n#SBATCH --cpus-per-task=' + body + b'\n')
            self.assertAlmostEqual(remote.requested_hours(script), hours)
            self.assertLessEqual(remote.requested_hours(script), 96)
        script.write_bytes(b'#!/bin/bash\n#SBATCH --cpus-per-task=64\n#SBATCH --mem=240G\n#SBATCH --time=01:31:00\n')
        self.assertGreater(remote.requested_hours(script), 96)

    def test_bottom_stills_are_bounded_field_targets_with_one_still_and_no_encoder(self):
        # The rear wing stills (the team, 2026-11-26/27) and the radiator face still (2026-12-02) are single stills too: one image, no
        # encoder; from behind and from upstream each has its own name.
        self.assertEqual(c.BOTTOM_STILLS, {'bottom-stills-pressure', 'bottom-stills-wall-shear-stress',
                                           'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress',
                                           'rear-stills-rear-wing-pressure', 'rear-stills-rear-wing-wall-shear-stress',
                                           'radiator-stills-upstream-pressure'})
        self.assertEqual({t: c.single_still_image(t) for t in sorted(c.BOTTOM_STILLS)},
                         {t: 'stills/rear-minus-x.png' if t.startswith('rear-stills-') else 'stills/radiator-upstream.png' if t.startswith('radiator-stills-')
                          else 'stills/bottom-minus-z.png' for t in sorted(c.BOTTOM_STILLS)})
        self.assertEqual(c.artifact_cap('stills/rear-minus-x.png'), c.IMAGE_CAP)
        self.assertEqual(c.artifact_cap('stills/radiator-upstream.png'), c.IMAGE_CAP)
        with self.assertRaises(c.OperatorError):
            c.single_still_image('streamline-stills')
        self.assertLessEqual(c.BOTTOM_STILLS, c.FIELDS)
        self.assertFalse(c.BOTTOM_STILLS & c.STILLS)
        self.assertEqual(c.artifact_cap('stills/bottom-minus-z.png'), c.IMAGE_CAP)
        # #227: the wall shear still's display mode property re-read after the print is retrievable metadata.
        self.assertEqual(c.artifact_cap('display-mode-after-print.json'), c.META_CAP)
        # A velocity render's early stop leaves its reason where the operator can fetch it from the failed job.
        self.assertEqual(c.artifact_cap('frame-budget-stop.json'), c.META_CAP)
        for wrong in ('stills/bottom-plus-z.png', 'stills/bottom-minus-z.png.tmp', 'bottom-minus-z.png'):
            with self.assertRaises(c.OperatorError):
                c.artifact_cap(wrong)
        h = self.h
        run = Path(h.operator.operator['run_dir'])
        for target in sorted(c.BOTTOM_STILLS):
            plan = dict(h.plan, target=target)
            env = remote.stage_environment({'stage': 'render'}, run, plan, h.operator.digest)[1]
            self.assertEqual(env, {'AERO_SWEEP_ID': target, 'AERO_EXPORT_MODE': 'render', 'AERO_AUTO_ACCEPT': '1'})
            with self.assertRaisesRegex(c.OperatorError, 'no video encoder'):
                remote.stage_environment({'stage': 'encode', 'config_sha256': 'b' * 64, 'render_job': '1'}, run, plan, h.operator.digest)
            with patch.dict(h.operator.plan, target=target), self.assertRaisesRegex(c.OperatorError, 'no video encoder'):
                h.operator.submit('encode', config_sha256='b' * 64)

    def test_bottom_still_acceptance_binds_its_one_image_to_the_config(self):
        h = self.h
        for target, name, other in (('bottom-stills-wall-shear-stress', 'stills/bottom-minus-z.png', 'stills/rear-minus-x.png'),
                                    ('rear-stills-rear-wing-pressure', 'stills/rear-minus-x.png', 'stills/bottom-minus-z.png')):
            with self.subTest(target=target):
                out = (h.root / ('render-' + target)).resolve(); (out / 'stills').mkdir(parents=True)
                config = 'c' * 64
                (out / 'machine-accepted').write_text(config + '\n')
                png = out / name; png.write_bytes(b'png' * 40)
                def manifest(**change):
                    path = out / 'stills-manifest.json'
                    path.unlink(missing_ok=True)
                    images = [dict(name=name, bytes=png.stat().st_size, sha256=c.sha(png.read_bytes()))]
                    path.write_text(json.dumps(dict(dict(config_sha256=config, mode='render', images=images), **change)))
                    return images
                plan = dict(h.plan, target=target)
                # A package from before the skin friction contract (no skin_friction in its surface): identity only.
                (h.root / 'contracts').mkdir(exist_ok=True); (h.root / 'contracts' / (target + '.json')).write_text(json.dumps(dict(surface=dict(units='Pa'))))
                with patch.object(remote, 'complete_output', return_value=(out, config)):
                    images = manifest()
                    self.assertEqual(remote.accept({'job_id': '7'}, h.root, plan, h.operator.digest)['config_sha256'], config)
                    # The other view's image name is refused: each single still has exactly its own image.
                    for change in (dict(images=images * 2), dict(images=[dict(images[0], sha256='0' * 64)]), dict(config_sha256='d' * 64),
                                   dict(mode='preview'), dict(images=[dict(images[0], name='stills/stream-0000-plus-x.png')]),
                                   dict(images=[dict(images[0], name=other)])):
                        manifest(**change)
                        with self.assertRaises(c.OperatorError):
                            remote.accept({'job_id': '7'}, h.root, plan, h.operator.digest)

    def test_skin_friction_still_acceptance_rejects_a_pa_image_and_missing_references(self):
        # Stills bypass the encoder, so under the skin friction contract the colour the macro read back after the print (the
        # stills manifest image's colour, beside its SHA-256) must match the contract and render-config, whose references
        # must be present: a Pa image with a Cf config, or a Cf config without references, is refused (review of #297).
        h = self.h
        templates = Path(__file__).resolve().parents[1] / 'field' / 'templates' / 'contracts'
        cf_field = {'name': 'Skin Friction Coefficient', 'class': 'star.flow.SkinFrictionCoefficientFunction'}
        pa = {'name': 'Wall Shear Stress: Magnitude', 'class': 'star.common.VectorMagnitudeFieldFunction'}
        refs = dict(reference_density_kg_m3=1.225, reference_velocity_m_s=30.555555555555557, dynamic_pressure_pa=0.5 * 1.225 * 30.555555555555557 ** 2)
        for target, name in (('bottom-stills-wall-shear-stress', 'stills/bottom-minus-z.png'), ('rear-stills-rear-wing-wall-shear-stress', 'stills/rear-minus-x.png')):
            with self.subTest(target=target):
                contract = json.loads((templates / (target + '.json')).read_text())
                self.assertTrue(contract['surface']['skin_friction'])
                (h.root / 'contracts').mkdir(exist_ok=True); (h.root / 'contracts' / (target + '.json')).write_text(json.dumps(contract))
                out = (h.root / ('render-cf-' + target)).resolve(); (out / 'stills').mkdir(parents=True)
                config = 'c' * 64
                (out / 'machine-accepted').write_text(config + '\n')
                png = out / name; png.write_bytes(b'png' * 40)
                drawn = dict(quantity='skin friction coefficient', colour_mode='SCALAR', field=cf_field, field_function='SkinFrictionCoefficient', units='dimensionless',
                             range=[0.0, 0.015], auto_range='NONE', clip='NONE', legend=dict(labels=4, label_format='%-6.3g', title='Skin Friction Coefficient'),
                             reference_density_kg_m3=refs['reference_density_kg_m3'], reference_velocity_m_s=refs['reference_velocity_m_s'])
                good_config = dict(quantity='skin friction coefficient', field=cf_field, units='dimensionless', range=[0.0, 0.015], skin_friction=dict(refs),
                                   legend=dict(labels=4, label_format='%-6.3g', title='Skin Friction Coefficient', box_title='Skin Friction Coefficient'))
                def write(config_change=None, image_change=None, drawn_change=None):
                    image = dict(name=name, bytes=png.stat().st_size, sha256=c.sha(png.read_bytes()), field=cf_field, units='dimensionless', range=[0.0, 0.015],
                                 colour=dict(drawn, **(drawn_change or {})))
                    image.update(image_change or {})
                    (out / 'stills-manifest.json').write_text(json.dumps(dict(config_sha256=config, mode='render', images=[image])))
                    (out / 'render-config.json').write_text(json.dumps(dict(good_config, **(config_change or {}))))
                plan = dict(h.plan, target=target)
                with patch.object(remote, 'complete_output', return_value=(out, config)):
                    write()
                    self.assertEqual(remote.accept({'job_id': '7'}, h.root, plan, h.operator.digest)['config_sha256'], config)
                    for why, change in (
                            ('a Pa image under a Cf config', dict(image_change=dict(colour=None, field=pa, units='Pa', range=[0.0, 2.0]))),
                            ('no drawn record', dict(image_change=dict(colour=None))),
                            ('drawn in Pa', dict(drawn_change=dict(field=pa, field_function='WallShearStress', units='Pa', range=[0.0, 2.0]))),
                            ('drawn by its own magnitude', dict(drawn_change=dict(colour_mode='VECTOR'))),
                            ('drawn on another range', dict(drawn_change=dict(range=[0.0, 0.02]))),
                            ('clipped', dict(drawn_change=dict(clip='BOTH'))),
                            ('three labels', dict(drawn_change=dict(legend=dict(drawn['legend'], labels=3)))),
                            ('drawn with other references', dict(drawn_change=dict(reference_density_kg_m3=1.0))),
                            ('config references missing', dict(config_change=dict(skin_friction=None))),
                            ('config density missing', dict(config_change=dict(skin_friction=dict(refs, reference_density_kg_m3=None)))),
                            ('config speed zero', dict(config_change=dict(skin_friction=dict(refs, reference_velocity_m_s=0)))),
                            ('config q inconsistent', dict(config_change=dict(skin_friction=dict(refs, dynamic_pressure_pa=1.0)))),
                            ('config in Pa', dict(config_change=dict(quantity='wall shear stress', units='Pa', field=pa))),
                            ('config on another range', dict(config_change=dict(range=[0.0, 2.0]))),
                            # Re-check of 215ea5f: config and record agreeing is not enough; both must be the contract.
                            ('the 0-0.020 prototype, agreeing', dict(config_change=dict(range=[0.0, 0.02]), image_change=dict(range=[0.0, 0.02]), drawn_change=dict(range=[0.0, 0.02]))),
                            ('three labels and %f, agreeing', dict(config_change=dict(legend=dict(good_config['legend'], labels=3, label_format='%f')),
                                                                   drawn_change=dict(legend=dict(drawn['legend'], labels=3, label_format='%f')))),
                            ('hashed legend differs from the drawn one', dict(config_change=dict(legend=dict(good_config['legend'], labels=3, label_format='%f')))),
                            ('hashed legend missing', dict(config_change=dict(legend=None)))):
                        with self.subTest(why):
                            write(**change)
                            with self.assertRaises(c.OperatorError):
                                remote.accept({'job_id': '7'}, h.root, plan, h.operator.digest)

    def test_a_rear_wing_still_without_a_rear_wing_is_accepted_as_a_source_bound_skip(self):
        h = self.h
        out = (h.root / 'render-skip').resolve(); out.mkdir(parents=True)
        config, source = 'c' * 64, h.plan['source']
        (out / 'machine-accepted').write_text(config + '\n')
        def write(target, manifest=None, **result):
            (out / 'stills-manifest.json').write_text(json.dumps(manifest or dict(schema=1, config_sha256=config, mode='render', images=[], skip='no rear wing found')))
            (out / 'render-config.json').write_text(json.dumps(dict(dict(schema=1, sweep_id=target, source_sha256=source['sha256'], source_job=source['job_id'],
                iteration=source['iteration'], cells=source['cells'], result='no rear wing found', rear_wing=dict(found=False, reason='the sim has no boundary named "Rear Wing"')), **result)))
        self.assertEqual(c.REAR_WING_SKIP, 'no rear wing found')
        self.assertEqual(c.REAR_WING_STILLS, {'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress',
                                              'rear-stills-rear-wing-pressure', 'rear-stills-rear-wing-wall-shear-stress'})
        with patch.object(remote, 'complete_output', return_value=(out, config)):
            for target in sorted(c.REAR_WING_STILLS):
                write(target)
                reply = remote.accept({'job_id': '7'}, h.root, dict(h.plan, target=target), h.operator.digest)
                self.assertEqual((reply['skip'], reply['skip_source_sha256'], reply['config_sha256']), ('no rear wing found', source['sha256'], config))
            target = 'rear-stills-rear-wing-pressure'
            for name, plan_target, manifest, result in (
                    ('a full-car still may not skip', 'bottom-stills-pressure', None, {}),
                    ('another source', target, None, dict(source_sha256='0' * 64)),
                    ('another iteration', target, None, dict(iteration=source['iteration'] + 1)),
                    ('another target', target, None, dict(sweep_id='bottom-stills-rear-wing-pressure')),
                    ('a found rear wing', target, None, dict(rear_wing=dict(found=True))),
                    ('no skip named', target, dict(schema=1, config_sha256=config, mode='render', images=[]), {}),
                    ('a stale config', target, dict(schema=1, config_sha256='d' * 64, mode='render', images=[], skip='no rear wing found'), {}),
                    ('a preview', target, dict(schema=1, config_sha256=config, mode='preview', images=[], skip='no rear wing found'), {})):
                with self.subTest(name):
                    write(plan_target, manifest, **result)
                    with self.assertRaises(c.OperatorError):
                        remote.accept({'job_id': '7'}, h.root, dict(h.plan, target=plan_target), h.operator.digest)

    def test_a_radiator_still_without_a_radiator_face_is_accepted_as_a_source_bound_skip_with_its_reason(self):
        h = self.h
        out = (h.root / 'render-radiator-skip').resolve(); out.mkdir(parents=True)
        config, source, target = 'c' * 64, h.plan['source'], 'radiator-stills-upstream-pressure'
        (out / 'machine-accepted').write_text(config + '\n')
        reason = 'the sim has no region named like "radiator"'
        def write(plan_target=target, manifest=None, **result):
            (out / 'stills-manifest.json').write_text(json.dumps(manifest or dict(schema=1, config_sha256=config, mode='render', images=[], skip='no radiator face found')))
            (out / 'render-config.json').write_text(json.dumps(dict(dict(schema=1, sweep_id=plan_target, source_sha256=source['sha256'], source_job=source['job_id'],
                iteration=source['iteration'], cells=source['cells'], result='no radiator face found',
                radiator=dict(found=False, reason=reason, regions=['Fluid'])), **result)))
        self.assertEqual(c.RADIATOR_SKIP, 'no radiator face found')
        self.assertEqual(c.RADIATOR_STILLS, {target})
        with patch.object(remote, 'complete_output', return_value=(out, config)):
            write()
            reply = remote.accept({'job_id': '7'}, h.root, dict(h.plan, target=target), h.operator.digest)
            self.assertEqual((reply['skip'], reply['skip_source_sha256'], reply['config_sha256'], reply['reason']),
                             ('no radiator face found', source['sha256'], config, reason))
            for name, plan_target, manifest, result in (
                    ('a rear wing still may not use the radiator skip', 'rear-stills-rear-wing-pressure', None, {}),
                    ('a full-car still may not skip', 'bottom-stills-pressure', None, {}),
                    ('the rear wing skip text', target, dict(schema=1, config_sha256=config, mode='render', images=[], skip='no rear wing found'), dict(result='no rear wing found')),
                    ('another source', target, None, dict(source_sha256='0' * 64)),
                    ('another cell count', target, None, dict(cells=source['cells'] + 1)),
                    ('a found radiator', target, None, dict(radiator=dict(found=True))),
                    ('no reason', target, None, dict(radiator=dict(found=False))),
                    ('an empty reason', target, None, dict(radiator=dict(found=False, reason=''))),
                    ('a stale config', target, dict(schema=1, config_sha256='d' * 64, mode='render', images=[], skip='no radiator face found'), {}),
                    ('a preview', target, dict(schema=1, config_sha256=config, mode='preview', images=[], skip='no radiator face found'), {})):
                with self.subTest(name):
                    write(plan_target, manifest, **result)
                    with self.assertRaises(c.OperatorError):
                        remote.accept({'job_id': '7'}, h.root, dict(h.plan, target=plan_target), h.operator.digest)

    def test_cp_sweep_is_a_bounded_field_target_with_data_artifacts_and_no_encoder(self):
        self.assertEqual(c.CP_SWEEP, {'cp-sweep'})
        self.assertLessEqual(c.CP_SWEEP, c.FIELDS)
        self.assertLessEqual(c.CP_SWEEP | c.STILLS | c.BOTTOM_STILLS, c.NO_ENCODER)
        self.assertEqual(c.artifact_cap('cp-sweep-stations.json'), c.CP_DATA_CAP)
        for name in ('cp-sweep-reference.csv', 'cp-sweep-manifest.json'):
            self.assertEqual(c.artifact_cap(name), c.META_CAP)
        for wrong in ('cp-sweep.json', 'stations/0001.csv', 'cp-sweep-stations.json.tmp', '../cp-sweep-stations.json'):
            with self.assertRaises(c.OperatorError):
                c.artifact_cap(wrong)
        h = self.h
        run = Path(h.operator.operator['run_dir'])
        plan = dict(h.plan, target='cp-sweep')
        env = remote.stage_environment({'stage': 'render'}, run, plan, h.operator.digest)[1]
        self.assertEqual(env, {'AERO_SWEEP_ID': 'cp-sweep', 'AERO_EXPORT_MODE': 'render', 'AERO_AUTO_ACCEPT': '1'})
        with self.assertRaisesRegex(c.OperatorError, 'no video encoder'):
            remote.stage_environment({'stage': 'encode', 'config_sha256': 'b' * 64, 'render_job': '1'}, run, plan, h.operator.digest)
        with patch.dict(h.operator.plan, target='cp-sweep'), self.assertRaisesRegex(c.OperatorError, 'no video encoder'):
            h.operator.submit('encode', config_sha256='b' * 64)

    def test_cp_sweep_acceptance_binds_both_files_or_a_reasoned_skip_to_the_config(self):
        h = self.h
        out = (h.root / 'render-cp').resolve(); out.mkdir()
        config = 'c' * 64
        (out / 'machine-accepted').write_text(config + '\n')
        stations = out / 'cp-sweep-stations.json'; stations.write_text('{"stations":[]}')
        reference = out / 'cp-sweep-reference.csv'; reference.write_text('"a: x","a: Cp"\n0.1,0.2\n')
        rows = [dict(name=p.name, bytes=p.stat().st_size, sha256=c.sha(p.read_bytes())) for p in (stations, reference)]
        def manifest(**change):
            path = out / 'cp-sweep-manifest.json'
            path.unlink(missing_ok=True)
            path.write_text(json.dumps(dict(dict(schema=1, config_sha256=config, mode='render', status='available', reason=None, files=rows), **change)))
        plan = dict(h.plan, target='cp-sweep')
        accept = lambda: remote.accept({'job_id': '7'}, h.root, plan, h.operator.digest)
        with patch.object(remote, 'complete_output', return_value=(out, config)):
            manifest()
            value = accept()
            self.assertEqual((value['config_sha256'], value['cp_sweep']), (config, 'available'))
            # A sim without the saved plot completes as skipped, with its reason and no files.
            manifest(status='skipped', reason='no saved XY plot of Pressure Coefficient on plane sections normal to y', files=[])
            value = accept()
            self.assertEqual((value['cp_sweep'], value['reason']), ('skipped', 'no saved XY plot of Pressure Coefficient on plane sections normal to y'))
            for change in (dict(files=rows[::-1]), dict(files=rows[:1]), dict(files=[dict(rows[0], sha256='0' * 64), rows[1]]),
                           dict(config_sha256='d' * 64), dict(mode='preview'), dict(status='published'),
                           dict(status='skipped', reason=None, files=[]), dict(status='skipped', reason='', files=[]),
                           dict(status='skipped', reason='x' * 501, files=[]), dict(status='skipped', reason='no plot', files=rows)):
                with self.subTest(change=change):
                    manifest(**change)
                    with self.assertRaises(c.OperatorError):
                        accept()
            manifest()
            stations.write_text('{"stations":[1]}')
            with self.assertRaises(c.OperatorError):
                accept()

    def test_plan_accepts_each_bounded_automatic_attempt(self):
        h = self.h
        for attempt in (0, 1, 2, 9):
            self.assertEqual(c.validate_plan(dict(h.plan, automatic_attempt=attempt))['automatic_attempt'], attempt)
        for attempt in (-1, 10, True, 2.0, '2'):
            with self.subTest(attempt=attempt), self.assertRaisesRegex(c.OperatorError, 'Invalid automatic media attempt'):
                c.validate_plan(dict(h.plan, automatic_attempt=attempt))

    def test_manual_render_still_requires_explicit_reviewed_config(self):
        with self.assertRaises(c.OperatorError): c.stage_key('a'*64,'pressure-x','render')
        h = self.h; plan = dict(h.plan); plan.pop('auto_accept')
        with self.assertRaises((KeyError,c.OperatorError)):
            remote.stage_environment({'stage':'render'},Path(h.operator.operator['run_dir']),plan,h.operator.digest)

    def test_billing_query_is_bound_to_the_original_submission_receipt(self):
        h = self.h
        receipt = h.operator.submit('render')['receipt']
        with patch.object(remote, 'billed_core_hours', return_value=30) as billing:
            value = h.operator.send('billing', stage='render', config_sha256=None, job_id='999')
        self.assertEqual(value, {'job_id':receipt['job_id'], 'billed_core_hours':30})
        self.assertEqual(billing.call_args.args[0]['job_id'], receipt['job_id'])
        self.assertEqual(billing.call_args.args[1].as_posix(), receipt['run_dir'])


if __name__ == '__main__': unittest.main()
