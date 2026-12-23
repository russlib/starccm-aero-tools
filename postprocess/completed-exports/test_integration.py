"""Offline builder/operator boundary proof, with synthetic inputs only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from prepare_export import prepare

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'operator'))
import export_operator
import export_common
import export_remote


class IntegrationTests(unittest.TestCase):
    def test_generated_closures_pass_operator_and_remain_source_bound(self):
        source = dict(job_id='72000123', path='/scratch/cfdreader/aero/example/results/72000123/result.sim',
                      sha256='a' * 64, bytes=123456789, iteration=2000, cells=254574767)
        mesh = dict(source, path=source['path'].replace('result.sim', 'meshed.sim'), iteration=0, type='meshed')
        coarse = dict(mesh, job_id='65070578',
                      path='/scratch/cfdreader/aero/full-car-fresh-benchmark-20261014-1730/input.sim',
                      type='shared-coarse-input', cells=40976103)
        cases = [('field', source, target) for target in sorted(export_common.FIELDS)]
        cases += [('mesh', mesh, 'mesh-x'), ('mesh', coarse, 'mesh-x')]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for index, (kind, item, target) in enumerate(cases):
                with self.subTest(kind=kind, target=target, job=item['job_id']):
                    package, state = root / f'package-{index}', root / f'state-{index}'
                    plan = prepare(kind, item, target, package)
                    frozen = export_operator.prepare(package, state, 'cfdreader')
                    self.assertEqual(frozen['plan'], plan)
                    self.assertEqual(frozen['digest'], export_common.verify_package(state / 'package', plan))
                    self.assertEqual(frozen['plan']['source'], item)
                    operator = export_operator.Operator(state, lambda request: self.fail('Offline proof must not connect'))
                    self.assertEqual(operator.plan, plan)
                    with self.assertRaises(FileExistsError):
                        export_operator.prepare(package, state, 'cfdreader')
                    (state / 'package' / 'job.sh').write_bytes(b'altered runtime')
                    with self.assertRaisesRegex(ValueError, 'Runtime package changed'):
                        operator.send('status', stage='preview')

    def test_preview_metadata_and_gallery_names_are_retrievable(self):
        names = ['frame-metadata.csv', 'quantity-metadata.txt', 'saved-scene-metadata.txt',
                 'pressure-axis-bounds.txt', 'private-session-policy.json', 'frames/frame-0000.png',
                 'gallery/front-wing.png', 'gallery/rear-wing.png', 'gallery/undertray.png',
                 'gallery/bodywork.png', 'gallery/suspension.png', 'gallery/chassis-tubes.png',
                 'gallery/driver.png', 'streamline-inventory.json', 'stills-manifest.json',
                 'stills/stream-0000-plus-x.png', 'stills/stream-0099-plus-y.png',
                 'stills/stream-0001-minus-y.png',
                 'stills/stream-0001-plus-z.png', 'stills/stream-0001-isometric.png',
                 'stills/bottom-minus-z.png',
                 'encoded-test/velocity-x-4k.mp4', 'encoded-test/velocity-y-1080p.mp4',
                 'encoded-test/velocity-z-4k.mp4']
        for name in names:
            with self.subTest(name=name):
                self.assertGreater(export_common.artifact_cap(name), 0)
        for name in ('result.sim', '../result.sim', 'star.log', 'gallery/../../input.sim',
                     'stills/../input.sim', 'stills/name-plus-x.png', 'stills/stream-0000-minus-x.png',
                     'stills/bottom-plus-z.png', 'stills/bottom-0000-minus-z.png'):
            with self.assertRaises(ValueError):
                export_common.artifact_cap(name)

    def test_streamline_encode_rejected_before_local_claim_or_remote_predecessor_access(self):
        source = dict(job_id='72000123', path='/scratch/cfdreader/aero/example/results/72000123/result.sim',
                      sha256='a' * 64, bytes=123456789, iteration=2000, cells=254574767)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            plan = prepare('field', source, 'streamline-stills', root / 'package')
            state = root / 'state'
            frozen = export_operator.prepare(root / 'package', state, 'cfdreader')
            operator = export_operator.Operator(state, lambda request: self.fail('No transport allowed'))
            with self.assertRaisesRegex(ValueError, 'no video encoder'):
                operator.submit('encode', 'f' * 64)
            self.assertFalse(list(state.glob('local-intent-*')))
            with self.assertRaisesRegex(ValueError, 'no video encoder'):
                export_remote.stage_environment(dict(stage='encode', config_sha256='f' * 64),
                                                root / 'absent', plan, frozen['digest'])


if __name__ == '__main__':
    unittest.main()
