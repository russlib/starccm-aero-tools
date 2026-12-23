"""Offline filesystem/transport/scheduler tests. Never invokes SSH, sbatch or STAR."""
import base64
import contextlib
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import export_common as c
import export_operator as local
import export_remote as remote


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve(); self.remote = self.root / 'remote'; self.remote.mkdir()
        # Staging roots by account; source paths stay real /scratch/<user>/aero paths.
        self.cfdops_root = self.root / 'cfdops'; self.cfdops_root.mkdir()
        p = patch.dict(c.WORK_ROOTS, {'cfdreader': self.remote.as_posix(), 'cfdops': self.cfdops_root.as_posix()})
        p.start(); self.addCleanup(p.stop)
        self.login = 'cfdreader'  # The account the fake SSH route logged in as.
        p = patch.object(remote, 'current_user', lambda: self.login); p.start(); self.addCleanup(p.stop)
        self.package = self.root / 'generated'; self.package.mkdir()
        self.plan = {'schema': 1, 'kind': 'field', 'target': 'pressure-x',
                     'source': {'job_id': '65135225',
                                'path': '/scratch/cfdreader/aero/solve/results/65135225/result.sim',
                                'sha256': 'a' * 64, 'bytes': 12, 'iteration': 3000, 'cells': 42}, 'files': []}
        for name in sorted(c.BASE | {'ExportResultSweep4K.java', 'contracts/pressure-x.json'}):
            path = self.package / name; path.parent.mkdir(exist_ok=True)
            body = ('runtime: ' + name + '\n').encode(); path.write_bytes(body)
            self.plan['files'].append({'name': name, 'bytes': len(body), 'sha256': c.sha(body)})
        c.write_json(self.package / 'export-plan.json', self.plan)
        self.state = self.root / 'state'; local.prepare(self.package, self.state, 'cfdreader')
        self.jobs = {}; self.next_job = 100; self.calls = []; self.fail_ack = False; self.recovery_rows = None
        self.reject_test_only = False
        self.hooks = {}  # Runs once just before that sbatch call: 'test-only' or 'submit'.
        p = patch.object(remote, 'completed_source', lambda plan: {'source': plan['source']}); p.start(); self.addCleanup(p.stop)
        p = patch.object(remote, 'command', self.command); p.start(); self.addCleanup(p.stop)
        self.transport_calls = []
        self.operator = local.Operator(self.state, self.transport)

    def transport(self, r):
        self.transport_calls.append(r)
        return remote.execute(r)

    def test_comment_is_one_argv_element_for_preview_render_and_encode(self):
        for stage in ('preview', 'render', 'encode'):
            value = remote.job_comment(self.plan, stage)
            self.assertEqual(json.loads(value.split('=', 1)[1]), dict(aero=1,
                kind='encode' if stage == 'encode' else 'render', source_job='65135225', run_name='pressure-x'))
            self.assertLessEqual(len(value.split('=', 1)[1].encode()), 200)
        self.preview()
        for argv in self.calls:
            if argv[0] == 'sbatch':
                comments = [part for part in argv if part.startswith('--comment=')]
                self.assertEqual(len(comments), 1)
                self.assertEqual(json.loads(comments[0].split('=', 1)[1])['source_job'], '65135225')

    def command(self, argv, cwd=None, env=None):
        self.calls.append(argv)
        if argv[0] == 'sbatch':
            hook = self.hooks.pop('test-only' if '--test-only' in argv else 'submit', None)
            if hook:
                hook()
            if '--test-only' in argv:
                if self.reject_test_only:
                    raise c.OperatorError('Scheduler test-only rejected')
                return 'test-only success'
            self.next_job += 1; j = str(self.next_job)
            name = next(v.split('=', 1)[1] for v in argv if v.startswith('--job-name='))
            self.jobs[j] = (name, Path(cwd).as_posix(), 'COMPLETED')
            if self.fail_ack:
                raise subprocess.TimeoutExpired(argv, 1)
            return j + '\n'
        if argv[0] == 'sacct' and '-j' in argv:
            j = argv[argv.index('-j') + 1]; name, work, state = self.jobs[j]
            return f'{j}|{state}|{work}|\n'
        if argv[0] == 'squeue':
            return ''.join(f'{j}|{name}|{work}\n' for j, (name, work, state) in self.jobs.items() if state not in remote.TERMINAL_STATES)
        if argv[0] == 'sacct':
            if self.recovery_rows is not None:
                return self.recovery_rows
            return ''.join(f'{j}|{name}|{work}|\n' for j, (name, work, _) in self.jobs.items())
        raise AssertionError('Unexpected subprocess')

    def preview(self):
        self.operator.stage(); return self.operator.submit('preview')['receipt']

    def output(self, receipt, stage_name='preview', config_body=b'{"review":"fixed"}\n'):
        run = Path(receipt['run_dir']); out = run / (stage_name + '-' + receipt['job_id']); out.mkdir()
        s = self.plan['source']; macro = next(r for r in self.plan['files'] if r['name'].endswith('.java'))
        complete = dict(source_job=s['job_id'], source_path=s['path'], source_sha256=s['sha256'],
                        source_bytes=s['bytes'], iteration=s['iteration'], cells=s['cells'], mode=stage_name,
                        sweep_id=self.plan['target'], render_config_sha256=c.sha(config_body),
                        executed_macro_sha256=macro['sha256'])
        for name in ('source.before.json', 'source.after.json', 'staged-copy.json', 'staged-copy.after.json'):
            c.write_json(out / name, {'source_sha256': s['sha256']})
        (out / 'render-config.json').write_bytes(config_body)
        (out / (stage_name + '-complete')).write_bytes(b'complete\n')
        c.write_json(out / 'job-complete', complete)
        return out, c.sha(config_body)

    def test_stage_is_source_only_bounded_create_only_and_test_only(self):
        result = self.operator.stage(); run = Path(result['run_dir'])
        self.assertEqual(len(list(run.glob('*.sim'))), 0)
        self.assertEqual(self.calls[0][0:2], ['sbatch', '--test-only'])
        self.assertEqual(len(self.jobs), 0)
        with self.assertRaises(FileExistsError): self.operator.stage()
        self.assertEqual(self.operator.recover_stage(), result)

    def test_slurm_export_uses_explicit_values_without_none_or_all(self):
        self.preview()
        for argv in self.calls:
            if argv[0] != 'sbatch': continue
            value = next(arg for arg in argv if arg.startswith('--export='))
            self.assertNotIn('NONE', value); self.assertNotIn('ALL', value)
            self.assertEqual({item.split('=', 1)[0] for item in value.removeprefix('--export=').split(',')},
                             {'AERO_SWEEP_ID', 'AERO_EXPORT_MODE'})

    def test_duplicate_preview_and_cross_run_global_claim_refused(self):
        self.preview()
        with self.assertRaises(FileExistsError): self.operator.submit('preview')
        second = self.root / 'other'; local.prepare(self.package, second, 'cfdreader')
        op = local.Operator(second, self.transport); op.stage()
        with self.assertRaises(FileExistsError): op.submit('preview')
        self.assertEqual(len(self.jobs), 1)

    def test_local_intent_precedes_transport_and_lost_ack_only_recovers(self):
        self.operator.stage(); self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired): self.operator.submit('preview')
        self.assertEqual(len(self.jobs), 1)
        with self.assertRaises(FileExistsError): self.operator.submit('preview')
        self.fail_ack = False
        result = self.operator.recover('preview')
        self.assertTrue(result['receipt']['recovered']); self.assertEqual(len(self.jobs), 1)

    def test_submit_test_only_rejection_preserves_local_intent_without_remote_claim(self):
        self.operator.stage(); self.reject_test_only = True
        with self.assertRaisesRegex(ValueError, 'test-only rejected'): self.operator.submit('preview')
        key = c.stage_key(self.operator.digest, self.plan['target'], 'preview')
        prior_local = c.read_json(self.state / ('local-intent-' + key + '.json'))
        self.assertFalse(remote.journal_path(key, Path(self.operator.operator['run_dir'])).exists())
        self.assertFalse((Path(self.operator.operator['run_dir']) / ('intent-' + key + '.json')).exists())
        self.assertEqual(len(self.jobs), 0)
        with self.assertRaises(FileExistsError): self.operator.submit('preview')
        self.reject_test_only = False
        state = self.root / 'fresh-after-readonly-rejection'; local.prepare(self.package, state, 'cfdreader')
        fresh = local.Operator(state, self.transport); fresh.stage()
        self.assertEqual(fresh.submit('preview')['receipt']['stage'], 'preview')
        self.assertEqual(c.read_json(self.state / ('local-intent-' + key + '.json')), prior_local)
        self.assertEqual(len(self.jobs), 1)

    def test_lost_stage_ack_inspects_without_restage(self):
        def lose(r):
            remote.execute(r); raise RuntimeError('lost ack')
        self.operator.transport = lose
        with self.assertRaises(RuntimeError): self.operator.stage()
        with self.assertRaises(FileExistsError): self.operator.stage()
        self.operator.transport = self.transport
        self.assertTrue(self.operator.recover_stage()['test_only'])

    def test_ambiguous_or_absent_recovery_refuses(self):
        self.operator.stage(); self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired): self.operator.submit('preview')
        name, work, _ = next(iter(self.jobs.values()))
        for rows in ('', f'101|{name}|{work}|\n102|{name}|{work}|\n'):
            self.recovery_rows = rows
            with self.assertRaisesRegex(ValueError, 'zero or multiple'): self.operator.recover('preview')
        self.assertEqual(len(self.jobs), 1)

    def test_package_tampering_and_symlinks_refuse(self):
        path = self.state / 'package' / 'job.sh'; path.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'changed'): self.operator.stage()
        self.assertEqual(self.transport_calls, [])

    def test_remote_package_tampering_refuses_submit(self):
        self.operator.stage(); path = Path(self.operator.operator['run_dir']) / 'job.sh'
        path.chmod(0o600); path.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'changed'): self.operator.submit('preview')
        self.assertEqual(len(self.jobs), 0)

    def test_stage_keys_require_config_and_keep_stages_distinct(self):
        digest = self.operator.digest
        keys = {c.stage_key(digest, 'pressure-x', 'preview'),
                c.stage_key(digest, 'pressure-x', 'render', 'b' * 64),
                c.stage_key(digest, 'pressure-x', 'encode', 'b' * 64)}
        self.assertEqual(len(keys), 3)
        with self.assertRaises(ValueError): c.stage_key(digest, 'pressure-x', 'render')

    def test_render_requires_exact_successful_reviewed_preview(self):
        receipt = self.preview(); out, config = self.output(receipt)
        for kwargs in ({'approved_config': (out / 'other.json').as_posix(), 'config_sha256': config},
                       {'approved_config': (out / 'render-config.json').as_posix(), 'config_sha256': 'f' * 64}):
            request = dict(self.operator.operator, operation='submit', stage='render',
                           preview_job=receipt['job_id'], **kwargs)
            with self.assertRaises(ValueError): remote.execute(request)
        render = self.operator.submit('render', config, preview_job=receipt['job_id'],
                                      approved_config=(out / 'render-config.json').as_posix())['receipt']
        self.assertEqual(render['stage'], 'render')
        argv = self.calls[-1]
        self.assertIn('AERO_EXPORT_MODE=render', next(x for x in argv if x.startswith('--export=')))

    def test_stale_preview_config_or_failed_scheduler_refuses(self):
        receipt = self.preview(); out, config = self.output(receipt)
        (out / 'render-config.json').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'config'):
            remote.execute(dict(self.operator.operator, operation='submit', stage='render', config_sha256=config,
                                preview_job=receipt['job_id'], approved_config=(out / 'render-config.json').as_posix()))
        self.jobs[receipt['job_id']] = (receipt['job_name'], receipt['run_dir'], 'FAILED')
        with self.assertRaisesRegex(ValueError, 'completed'):
            remote.execute(dict(self.operator.operator, operation='submit', stage='render', config_sha256=config,
                                preview_job=receipt['job_id'], approved_config=(out / 'render-config.json').as_posix()))

    def test_encode_requires_guarded_render_not_preview(self):
        preview = self.preview(); out, config = self.output(preview)
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.operator.submit('encode', config, render_job=preview['job_id'], render_dir=out.as_posix())
        render = self.operator.submit('render', config, preview_job=preview['job_id'],
                                      approved_config=(out / 'render-config.json').as_posix())['receipt']
        render_out, _ = self.output(render, 'render')
        value = remote.execute(dict(self.operator.operator, operation='submit', stage='encode', config_sha256=config,
                                     render_job=render['job_id'], render_dir=render_out.as_posix()))
        self.assertEqual(value['receipt']['stage'], 'encode')
        self.assertEqual(self.calls[-1][-1], 'encode.sh')

    def test_chunk_binary_fetch_identity_and_create_only(self):
        receipt = self.preview(); out, _ = self.output(receipt)
        body = bytes(range(256)) * (c.CHUNK // 256 + 13)
        (out / 'frame-0000.png').write_bytes(body)
        dest = self.root / 'image.png'
        value = self.operator.fetch('preview', receipt['job_id'], 'frame-0000.png', dest)
        self.assertEqual(dest.read_bytes(), body); self.assertEqual(value['sha256'], c.sha(body))
        chunks = [r for r in self.transport_calls if r['operation'] == 'fetch-chunk']
        self.assertEqual(len(chunks), 2)
        with self.assertRaises(ValueError): self.operator.fetch('preview', receipt['job_id'], 'frame-0000.png', dest)

    def test_fetch_escape_sim_log_and_symlink_refused(self):
        receipt = self.preview(); out, _ = self.output(receipt)
        for artifact in ('../source.sim', '/tmp/x.png', 'frames/../../x.png', 'input.sim', 'star.log', 'random.json', 'frames\\x.png'):
            with self.assertRaises(ValueError): self.operator.fetch('preview', receipt['job_id'], artifact, self.root / 'x')
        outside = self.root / 'outside'; outside.write_bytes(b'x')
        try: (out / 'frame-0000.png').symlink_to(outside)
        except OSError: self.skipTest('Symlink creation unavailable on this Windows account')
        with self.assertRaises(ValueError): self.operator.fetch('preview', receipt['job_id'], 'frame-0000.png', self.root / 'x')

    def test_chunk_mismatch_retains_incomplete_without_receipt(self):
        receipt = self.preview(); out, _ = self.output(receipt); (out / 'frame-0000.png').write_bytes(b'bytes')
        def corrupt(r):
            result = remote.execute(r)
            if r['operation'] == 'fetch-chunk': result['base64'] = base64.b64encode(b'other').decode()
            return result
        self.operator.transport = corrupt; output = self.root / 'image.png'
        with self.assertRaisesRegex(ValueError, 'Chunk hash'): self.operator.fetch('preview', receipt['job_id'], 'frame-0000.png', output)
        self.assertTrue(output.exists()); self.assertFalse((self.root / 'image.png.fetch-complete.json').exists())

    def test_changed_file_between_chunks_refuses(self):
        receipt = self.preview(); out, _ = self.output(receipt); path = out / 'frame-0000.png'
        path.write_bytes(b'x' * (c.CHUNK + 1))
        def change(r):
            result = remote.execute(r)
            if r['operation'] == 'fetch-chunk' and r['offset'] == 0: path.write_bytes(b'y' * (c.CHUNK + 1))
            return result
        self.operator.transport = change
        with self.assertRaisesRegex(ValueError, 'changed'): self.operator.fetch('preview', receipt['job_id'], 'frame-0000.png', self.root / 'image.png')

    def test_source_exact_scheduler_path_and_hash(self):
        source = self.plan['source']; actual = SOURCE_CHECK
        with patch.object(remote, 'scheduler_record', return_value=[source['job_id'], 'COMPLETED', '/scratch/cfdreader/aero/solve']), \
             patch.object(remote, 'file_identity', return_value={'bytes': 12, 'sha256': 'a' * 64}):
            self.assertEqual(actual(self.plan)['source'], source)
            changed = json.loads(json.dumps(self.plan)); changed['source']['path'] = '/scratch/cfdreader/aero/else/results/65135225/result.sim'
            with self.assertRaisesRegex(ValueError, 'WorkDir'): actual(changed)
        with patch.object(remote, 'scheduler_record', return_value=[source['job_id'], 'COMPLETED', '/scratch/cfdreader/aero/solve']), \
             patch.object(remote, 'file_identity', return_value={'bytes': 12, 'sha256': 'b' * 64}):
            with self.assertRaisesRegex(ValueError, 'identity'): actual(self.plan)

    def test_ssh_argv_and_sanitized_errors(self):
        for argv in ('ssh host', ['bash', '-c', 'ssh host'], ['ssh', 'host\ncommand']):
            with self.assertRaises(ValueError): local.SSHTransport(argv)
        seen = []
        def fake(argv, **kwargs):
            seen.append(argv); return subprocess.CompletedProcess(argv, 255, b'', b'SECRET license detail')
        transport = local.SSHTransport(['ssh', '-S', '/existing/control', 'host'], fake)
        with self.assertRaises(ValueError) as error: transport({})
        self.assertNotIn('SECRET', str(error.exception)); self.assertEqual(seen[0][-2:], ['python3', '-'])

    def test_inventory_discovers_encoded_without_reading_logs_or_sims(self):
        preview = self.preview(); out, _ = self.output(preview)
        (out / 'star.log').write_bytes(b'do not read secret logs')
        (out / 'input.sim').write_bytes(b'never retrieve')
        gallery = out / 'gallery'; gallery.mkdir(); (gallery / 'front-wing.png').write_bytes(b'png')
        (gallery / 'full-car-context.png').write_bytes(b'context-png')
        (gallery / 'far-wall.png').write_bytes(b'excluded')
        (out / 'gallery-failures.json').write_text('[{"id":"full-car-context","status":"failed","validation_error":"STAR render failed","selected_boundary_names":[]}]')
        encoded = out / 'encoded-20261018T000000Z-aabbcc'; encoded.mkdir()
        (encoded / 'pressure-x-4k.mp4').write_bytes(b'mp4')
        value = self.operator.inventory('preview', preview['job_id'])
        names = {r['artifact'] for r in value['artifacts']}
        self.assertIn('gallery/front-wing.png', names)
        self.assertIn('gallery/full-car-context.png', names)
        self.assertNotIn('gallery/far-wall.png', names)
        self.assertIn('gallery-failures.json', names)
        fetched = self.root / 'context.png'
        self.operator.fetch('preview', preview['job_id'], 'gallery/full-car-context.png', fetched)
        self.assertEqual(fetched.read_bytes(), b'context-png')
        self.assertIn(encoded.name + '/pressure-x-4k.mp4', names)
        self.assertNotIn('star.log', names); self.assertNotIn('input.sim', names)
        self.assertEqual(value['encoded'][0]['state'], 'incomplete-or-unverified')

    def encode_chain(self):
        preview = self.preview(); out, config = self.output(preview)
        render = self.operator.submit('render', config, preview_job=preview['job_id'],
                                      approved_config=(out / 'render-config.json').as_posix())['receipt']
        rendered, _ = self.output(render, 'render')
        return config, render, rendered

    def retry_request(self, config, render, rendered):
        return dict(render_job=render['job_id'], render_dir=rendered.as_posix())

    def test_encode_retry_has_its_own_key_and_the_first_encode_key_is_unchanged(self):
        digest = self.operator.digest
        first = c.stage_key(digest, 'pressure-x', 'encode', 'b' * 64)
        self.assertEqual(first, c.sha(c.canonical([digest, 'pressure-x', 'encode', 'b' * 64])))
        retry = c.stage_key(digest, 'pressure-x', 'encode-retry', 'b' * 64)
        self.assertNotEqual(first, retry)
        with self.assertRaises(ValueError): c.stage_key(digest, 'pressure-x', 'encode-retry')
        with self.assertRaises(ValueError): c.stage_key(digest, 'pressure-x', 'encode-other', 'b' * 64)
        comment = json.loads(remote.job_comment(self.plan, 'encode-retry').split('=', 1)[1])
        self.assertEqual(comment['kind'], 'encode')

    def test_encode_retry_runs_only_after_the_first_encode_finally_failed(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        submits = lambda: [argv for argv in self.calls if argv[:2] == ['sbatch', '--parsable']]
        # No first encode at all: nothing to retry.
        before = len(submits())
        with self.assertRaises((ValueError, FileNotFoundError)):
            remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry', config_sha256=config, **request))
        self.assertEqual(len(submits()), before)
        first = self.operator.submit('encode', config, **request)['receipt']
        before = len(submits())
        for state in ('COMPLETED', 'RUNNING', 'PENDING', 'COMPLETING', ''):
            self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], state)
            with self.assertRaisesRegex(ValueError, 'first encode'):
                remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry', config_sha256=config, **request))
            self.assertEqual(len(submits()), before, state)
        self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], 'TIMEOUT')
        other = dict(request, render_job='999')
        with self.assertRaisesRegex(ValueError, 'different render'):
            remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry', config_sha256=config, **other))
        retry = self.operator.submit('encode-retry', config, **request)['receipt']
        self.assertEqual(self.calls[-1][-1], 'encode.sh')
        self.assertEqual(retry['stage'], 'encode-retry')
        self.assertEqual(retry['inputs'], request)
        self.assertNotEqual(retry['key'], first['key'])
        self.assertNotEqual(retry['job_name'], first['job_name'])
        self.assertNotEqual(retry['job_id'], first['job_id'])
        self.assertEqual(json.loads(next(x for x in self.calls[-1] if x.startswith('--comment=')).split('=', 1)[1])['kind'], 'encode')
        self.assertTrue(any(x.startswith('--export=') and 'AERO_ENCODE_RENDER_DIR=' + rendered.as_posix() in x for x in self.calls[-1]))
        # Exactly one retry: the claim is create-only, and recovery finds the same job.
        before = len(submits())
        with self.assertRaises(FileExistsError):
            remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry', config_sha256=config, **request))
        self.assertEqual(len(submits()), before)
        self.assertEqual(self.operator.recover('encode-retry', config)['receipt']['job_id'], retry['job_id'])
        self.assertEqual(self.operator.status('encode-retry', config)['job_id'], retry['job_id'])

    def released_retry(self, config, request):
        return remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry',
                                   config_sha256=config, first_encode_released=True, **request))

    def lost_first_encode_ack(self, config, request):
        """sbatch ran and its acknowledgement was lost: a claim with no receipt, and the job it created."""
        self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired):
            self.operator.submit('encode', config, **request)
        self.fail_ack = False
        return str(self.next_job)

    def submits(self):
        return [argv for argv in self.calls if argv[:2] == ['sbatch', '--parsable']]

    def test_released_first_encode_that_never_claimed_allows_one_retry_of_the_same_render(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        self.reject_test_only = True
        with self.assertRaisesRegex(ValueError, 'test-only'):
            self.operator.submit('encode', config, **request)
        self.reject_test_only = False
        # The operator's confirmation is required: without it nothing has failed.
        before = len(self.submits())
        with self.assertRaises((ValueError, FileNotFoundError)):
            remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry', config_sha256=config, **request))
        self.assertEqual(len(self.submits()), before)
        retry = self.operator.submit('encode-retry', config, first_encode_released=True, **request)['receipt']
        self.assertEqual(retry['stage'], 'encode-retry')
        self.assertEqual(retry['inputs'], request)
        self.assertEqual(len(self.submits()), before + 1)
        self.assertTrue(any(x.startswith('--export=') and 'AERO_ENCODE_RENDER_DIR=' + rendered.as_posix() in x for x in self.calls[-1]))
        # Still exactly one retry.
        with self.assertRaises(FileExistsError):
            self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before + 1)
        self.assertEqual(self.operator.recover('encode-retry', config)['receipt']['job_id'], retry['job_id'])
        self.assertEqual(self.operator.status('encode-retry', config)['job_id'], retry['job_id'])
        # Its output binds with no first encode receipt; a new and a frozen encoder alike.
        named = self.complete_encode_directory(rendered, 'encoded-20261018T010000Z-bbbbbb', config, retry['job_id'])
        frozen = self.complete_encode_directory(rendered, 'encoded-20261018T020000Z-cccccc', config)
        foreign = self.complete_encode_directory(rendered, 'encoded-20261018T030000Z-dddddd', config, '999')
        states = self.encode_states(render, config)
        self.assertEqual(states[named.name]['encode_job'], retry['job_id'])
        self.assertEqual(states[frozen.name]['encode_job'], retry['job_id'])
        self.assertEqual(states[foreign.name]['state'], 'incomplete-or-unverified')

    def test_encoded_directory_needs_a_receipted_encode(self):
        config, render, rendered = self.encode_chain()
        directory = self.complete_encode_directory(rendered, 'encoded-20261018T010000Z-bbbbbb', config, '999')
        self.assertEqual(self.encode_states(render, config)[directory.name]['state'], 'incomplete-or-unverified')
        frozen = self.complete_encode_directory(rendered, 'encoded-20261018T020000Z-cccccc', config)
        self.assertEqual(self.encode_states(render, config)[frozen.name]['state'], 'incomplete-or-unverified')

    def first_encode_path(self, config):
        key = c.stage_key(self.operator.digest, 'pressure-x', 'encode', config)
        return remote.journal_path(key, Path(self.operator.operator['run_dir']))

    def test_release_retires_the_first_encode_key_so_a_late_original_cannot_submit(self):
        # The original stalls after test-only, before its claim; the retry runs to completion meanwhile.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        before = len(self.submits())
        retries = []
        self.hooks['test-only'] = lambda: retries.append(self.released_retry(config, request)['receipt'])
        with self.assertRaises(FileExistsError):
            self.operator.submit('encode', config, **request)
        self.assertEqual(len(retries), 1)
        self.assertEqual(len(self.submits()), before + 1)
        self.assertEqual(self.submits()[-1][-1], 'encode.sh')

    def test_an_original_that_already_claimed_stops_the_retry_before_its_sbatch(self):
        # The original stalls after its claim, before sbatch: sacct shows nothing yet, and a job is coming.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        before = len(self.submits())
        refused = []
        def retry():
            with self.assertRaisesRegex(ValueError, 'Encode retry refused') as caught:
                self.released_retry(config, request)
            refused.append(caught.exception)
        self.hooks['submit'] = retry
        first = self.operator.submit('encode', config, **request)['receipt']
        self.assertEqual(len(refused), 1)
        self.assertEqual(len(self.submits()), before + 1)
        # The real first encode is untouched: it recovers, reports and finishes as usual.
        self.assertEqual(self.operator.recover('encode', config)['receipt']['job_id'], first['job_id'])
        self.assertEqual(self.operator.status('encode', config)['job_id'], first['job_id'])
        self.assertNotIn('released', json.loads(self.first_encode_path(config).read_text()))

    def test_a_retired_first_encode_key_is_refused_by_everything_that_reads_it(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        # The rejected first submission leaves a local intent to recover from, and no claim.
        self.reject_test_only = True
        with self.assertRaisesRegex(ValueError, 'test-only'):
            self.operator.submit('encode', config, **request)
        self.reject_test_only = False
        retry = self.operator.submit('encode-retry', config, first_encode_released=True, **request)['receipt']
        marker = json.loads(self.first_encode_path(config).read_text())
        self.assertIs(marker['released'], True)
        self.assertEqual(marker['inputs'], request)
        self.assertNotIn('job_id', marker)
        with self.assertRaisesRegex(ValueError, 'released'):
            self.operator.recover('encode', config)
        run = Path(self.operator.operator['run_dir'])
        self.assertFalse(remote.receipt_path(run, marker['key']).exists())
        # Status and billing need a receipt, so a marker is never taken for one.
        with self.assertRaises(FileNotFoundError):
            self.operator.status('encode', config)
        with self.assertRaises(FileNotFoundError):
            self.operator.send('billing', stage='encode', config_sha256=config)
        with self.assertRaises(FileExistsError):
            remote.execute(dict(self.operator.operator, operation='submit', stage='encode', config_sha256=config, **request))
        # The retry itself keeps working, and asking again changes nothing.
        self.assertEqual(self.operator.recover('encode-retry', config)['receipt']['job_id'], retry['job_id'])
        self.assertEqual(self.operator.status('encode-retry', config)['job_id'], retry['job_id'])
        with self.assertRaises(FileExistsError):
            self.released_retry(config, request)

    def test_a_marker_from_an_interrupted_retry_lets_the_retry_continue_with_one_job(self):
        # The marker is written, then the retry's own claim never happens.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        before = len(self.submits())
        run = Path(self.operator.operator['run_dir'])
        key = c.stage_key(self.operator.digest, 'pressure-x', 'encode', config)
        c.write_json(remote.journal_path(key, run), dict(key=key, run_dir=run.as_posix(), inputs=request, released=True))
        self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before + 1)
        with self.assertRaises(FileExistsError):
            self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before + 1)

    def test_a_marker_for_another_render_refuses(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        run = Path(self.operator.operator['run_dir'])
        key = c.stage_key(self.operator.digest, 'pressure-x', 'encode', config)
        c.write_json(remote.journal_path(key, run), dict(key=key, run_dir=run.as_posix(), inputs=dict(request, render_job='999'), released=True))
        before = len(self.submits())
        with self.assertRaisesRegex(ValueError, 'Encode retry refused'):
            self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before)

    def test_a_rejected_retry_validation_does_not_retire_the_first_encode_key(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        self.reject_test_only = True
        with self.assertRaisesRegex(ValueError, 'test-only'):
            self.released_retry(config, request)
        self.reject_test_only = False
        with self.assertRaises(ValueError):
            self.released_retry(config, dict(request, render_job='999'))
        self.assertFalse(self.first_encode_path(config).exists())
        self.assertEqual(self.operator.submit('encode', config, **request)['receipt']['stage'], 'encode')

    def test_retry_lost_ack_after_a_release_recovers_its_own_job(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired):
            self.operator.submit('encode-retry', config, first_encode_released=True, **request)
        self.fail_ack = False
        self.assertTrue(self.operator.recover('encode-retry', config)['receipt']['recovered'])

    def test_released_first_encode_with_a_claim_and_no_scheduler_job_refuses_as_recovery_does(self):
        # sacct can't tell a job that never ran from an sbatch still to come; recovery treats zero matches the same way.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        self.jobs.pop(self.lost_first_encode_ack(config, request))
        before = len(self.submits())
        with self.assertRaises((ValueError, FileNotFoundError)):
            remote.execute(dict(self.operator.operator, operation='submit', stage='encode-retry', config_sha256=config, **request))
        with self.assertRaisesRegex(ValueError, 'Encode retry refused'):
            self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before)
        with self.assertRaisesRegex(ValueError, 'Recovery unresolved'):
            self.operator.recover('encode', config)

    def test_released_first_encode_whose_job_exists_is_held_to_its_scheduler_state(self):
        # The operator's confirmation was wrong: the claim and scheduler still protect the render.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.lost_first_encode_ack(config, request)
        name, work, _ = self.jobs[first]
        before = len(self.submits())
        for state in ('COMPLETED', 'RUNNING', 'PENDING', 'COMPLETING', ''):
            self.jobs[first] = (name, work, state)
            with self.assertRaisesRegex(ValueError, 'first encode'):
                self.released_retry(config, request)
            self.assertEqual(len(self.submits()), before, state)
        self.jobs[first] = (name, work, 'FAILED')
        retry = self.operator.submit('encode-retry', config, first_encode_released=True, **request)['receipt']
        self.assertEqual(len(self.submits()), before + 1)
        self.assertNotEqual(retry['job_id'], first)

    def test_released_first_encode_with_ambiguous_scheduler_matches_refuses(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.lost_first_encode_ack(config, request)
        name, work, _ = self.jobs[first]
        before = len(self.submits())
        self.recovery_rows = f'{first}|{name}|{work}|\n99999|{name}|{work}|\n'
        with self.assertRaisesRegex(ValueError, 'first encode'):
            self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before)

    def test_released_first_encode_claimed_by_another_account_refuses(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        key = c.stage_key(self.operator.digest, 'pressure-x', 'encode', config)
        journal = self.cfdops_root / 'completed-export-intents'; journal.mkdir()
        (journal / (key + '.json')).write_text('{}')
        before = len(self.submits())
        with self.assertRaisesRegex(ValueError, 'cfdops'):
            self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before)

    def test_released_first_encode_claim_for_another_render_refuses(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        self.jobs.pop(self.lost_first_encode_ack(config, request))
        with self.assertRaises(ValueError):
            self.released_retry(config, dict(request, render_job='999'))
        # A claim always names a valid render when written, so only a changed one can differ.
        path = self.first_encode_path(config)
        changed = dict(json.loads(path.read_text()), inputs=dict(request, render_job='999'))
        path.unlink(); c.write_json(path, changed)
        with self.assertRaisesRegex(ValueError, 'Encode retry refused.*different render'):
            self.released_retry(config, request)

    def test_release_confirmation_does_not_override_a_receipted_first_encode(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.operator.submit('encode', config, **request)['receipt']
        before = len(self.submits())
        for state in ('COMPLETED', 'RUNNING'):
            self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], state)
            with self.assertRaisesRegex(ValueError, 'first encode'):
                self.released_retry(config, request)
        self.assertEqual(len(self.submits()), before)
        self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], 'FAILED')
        retry = self.operator.submit('encode-retry', config, first_encode_released=True, **request)['receipt']
        self.assertNotEqual(retry['job_id'], first['job_id'])

    def test_lost_encode_retry_ack_recovers_its_own_job_not_the_failed_one(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.operator.submit('encode', config, **request)['receipt']
        self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], 'FAILED')
        self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired):
            self.operator.submit('encode-retry', config, **request)
        self.fail_ack = False
        recovered = self.operator.recover('encode-retry', config)['receipt']
        self.assertTrue(recovered['recovered'])
        self.assertNotEqual(recovered['job_id'], first['job_id'])

    def test_inventory_binds_the_encode_retry_job_and_not_the_failed_first_one(self):
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.operator.submit('encode', config, **request)['receipt']
        self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], 'TIMEOUT')
        # The timed-out attempt left a partial directory with no completion marker.
        partial = rendered / 'encoded-20261018T000000Z-aaaaaa'; partial.mkdir()
        (partial / 'pressure-x-4k.mp4').write_bytes(b'partial')
        retry = self.operator.submit('encode-retry', config, **request)['receipt']
        encoded = rendered / 'encoded-20261018T010000Z-bbbbbb'; encoded.mkdir()
        variants = []
        for filename in ('pressure-x-4k.mp4', 'pressure-x-1080p.mp4'):
            body = filename.encode(); (encoded / filename).write_bytes(body)
            variants.append({'filename': filename, 'size_bytes': len(body), 'sha256': c.sha(body)})
        s = self.plan['source']; source = dict(s); source['job'] = source.pop('job_id')
        c.write_json(encoded / 'manifest.json', {'source': source, 'status': 'validated', 'render_config_sha256': config, 'variants': variants,
            'encoder_package_sha256': {r['name']: r['sha256'] for r in self.plan['files'] if r['name'] in ('encode.sh', 'encode_video.py', 'manifest.json')}})
        (encoded / 'encode-complete').write_text(c.sha((encoded / 'manifest.json').read_bytes()) + '\n')
        value = self.operator.inventory('render', render['job_id'], config)
        states = {row['directory']: row for row in value['encoded']}
        self.assertEqual(states[partial.name]['state'], 'incomplete-or-unverified')
        self.assertEqual(states[encoded.name]['state'], 'verified-complete')
        self.assertEqual(states[encoded.name]['encode_job'], retry['job_id'])

    def complete_encode_directory(self, rendered, name, config, encode_job='absent'):
        encoded = rendered / name; encoded.mkdir()
        variants = []
        for filename in ('pressure-x-4k.mp4', 'pressure-x-1080p.mp4'):
            body = filename.encode(); (encoded / filename).write_bytes(body)
            variants.append({'filename': filename, 'size_bytes': len(body), 'sha256': c.sha(body)})
        s = self.plan['source']; source = dict(s); source['job'] = source.pop('job_id')
        manifest = {'source': source, 'status': 'validated', 'render_config_sha256': config, 'variants': variants,
                    'encoder_package_sha256': {r['name']: r['sha256'] for r in self.plan['files'] if r['name'] in ('encode.sh', 'encode_video.py', 'manifest.json')}}
        if encode_job != 'absent':
            manifest['encode_job'] = encode_job
        c.write_json(encoded / 'manifest.json', manifest)
        (encoded / 'encode-complete').write_text(c.sha((encoded / 'manifest.json').read_bytes()) + '\n')
        return encoded

    def encode_states(self, render, config):
        value = self.operator.inventory('render', render['job_id'], config)
        return {row['directory']: row for row in value['encoded']}

    def test_each_encoded_directory_binds_to_the_job_that_wrote_it(self):
        # The first encode finishes its output, then Slurm times out the enclosing shell; the retry completes too.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.operator.submit('encode', config, **request)['receipt']
        early = self.complete_encode_directory(rendered, 'encoded-20261018T000000Z-aaaaaa', config, first['job_id'])
        self.assertEqual(self.encode_states(render, config)[early.name]['encode_job'], first['job_id'])
        self.jobs[first['job_id']] = (first['job_name'], first['run_dir'], 'TIMEOUT')
        self.assertEqual(self.encode_states(render, config)[early.name]['state'], 'incomplete-or-unverified')
        retry = self.operator.submit('encode-retry', config, **request)['receipt']
        late = self.complete_encode_directory(rendered, 'encoded-20261018T010000Z-bbbbbb', config, retry['job_id'])
        states = self.encode_states(render, config)
        # Only the retry's own directory belongs to the retry job, so the worker finds exactly one.
        self.assertEqual(states[late.name]['state'], 'verified-complete')
        self.assertEqual(states[late.name]['encode_job'], retry['job_id'])
        self.assertEqual(states[early.name]['state'], 'incomplete-or-unverified')
        self.assertNotIn('encode_job', states[early.name])
        self.assertEqual([k for k, v in states.items() if v.get('encode_job') == retry['job_id']], [late.name])

    def test_encoded_directory_naming_an_unreceipted_or_malformed_job_is_not_verified(self):
        config, render, rendered = self.encode_chain()
        first = self.operator.submit('encode', config, **self.retry_request(config, render, rendered))['receipt']
        for index, wrong in enumerate(('999', None, 123, '../1', '')):
            directory = self.complete_encode_directory(rendered, 'encoded-20261018T00000%dZ-aaaaaa' % index, config, wrong)
            self.assertEqual(self.encode_states(render, config)[directory.name]['state'], 'incomplete-or-unverified', wrong)
        good = self.complete_encode_directory(rendered, 'encoded-20261018T010000Z-bbbbbb', config, first['job_id'])
        self.assertEqual(self.encode_states(render, config)[good.name]['encode_job'], first['job_id'])

    def test_frozen_encoder_output_without_a_job_keeps_binding_to_the_receipted_encode(self):
        # Packages already on disk run the encoder they froze, which names no job.
        config, render, rendered = self.encode_chain()
        request = self.retry_request(config, render, rendered)
        first = self.operator.submit('encode', config, **request)['receipt']
        directory = self.complete_encode_directory(rendered, 'encoded-20261018T000000Z-aaaaaa', config)
        self.assertEqual(self.encode_states(render, config)[directory.name]['encode_job'], first['job_id'])

    def test_cli_accepts_the_encode_retry_stage(self):
        for operation in ('recover', 'status', 'submit'):
            with self.subTest(operation=operation), patch.object(sys, 'argv', ['export_operator.py', operation, str(self.state), 'encode-retry']):
                # Past argument parsing, the CLI stops only for the missing SSH route.
                with self.assertRaisesRegex(c.OperatorError, 'Explicit existing SSH route'):
                    local.main()
        with patch.object(sys, 'argv', ['export_operator.py', 'status', str(self.state), 'encode-other']), patch('sys.stderr'):
            with self.assertRaises(SystemExit):
                local.main()

    def test_inventory_encode_completion_requires_receipt_marker_and_actual_hashes(self):
        preview = self.preview(); out, config = self.output(preview)
        render = self.operator.submit('render', config, preview_job=preview['job_id'],
                                      approved_config=(out / 'render-config.json').as_posix())['receipt']
        rendered, _ = self.output(render, 'render')
        encoded = rendered / 'encoded-20261018T000000Z-aabbcc'; encoded.mkdir()
        variants = []
        for filename in ('pressure-x-4k.mp4', 'pressure-x-1080p.mp4'):
            body = filename.encode(); (encoded / filename).write_bytes(body)
            variants.append({'filename': filename, 'size_bytes': len(body), 'sha256': c.sha(body)})
        s = self.plan['source']; source = dict(s); source['job'] = source.pop('job_id')
        manifest = {'source': source, 'status': 'validated', 'render_config_sha256': config, 'variants': variants,
                    'encoder_package_sha256': {r['name']: r['sha256'] for r in self.plan['files']
                                               if r['name'] in ('encode.sh', 'encode_video.py', 'manifest.json')}}
        c.write_json(encoded / 'manifest.json', manifest)
        (encoded / 'encode-complete').write_text(c.sha((encoded / 'manifest.json').read_bytes()) + '\n')
        value = self.operator.inventory('render', render['job_id'], config)
        self.assertEqual(value['encoded'][0]['state'], 'incomplete-or-unverified')
        self.operator.submit('encode', config, render_job=render['job_id'], render_dir=rendered.as_posix())
        value = self.operator.inventory('render', render['job_id'], config)
        self.assertEqual(value['encoded'][0]['state'], 'verified-complete')
        (encoded / variants[0]['filename']).write_bytes(b'bad video')
        value = self.operator.inventory('render', render['job_id'], config)
        self.assertEqual(value['encoded'][0]['state'], 'incomplete-or-unverified')

    def test_mesh_source_type_must_be_explicit_and_coarse_job_exact(self):
        p = json.loads(json.dumps(self.plan)); p['kind'] = 'mesh'; p['target'] = 'mesh-x'
        p['source']['iteration'] = 0; p['source']['path'] = '/scratch/cfdreader/aero/solve/input.sim'
        with self.assertRaises(ValueError): c.validate_plan(p)
        p['source']['type'] = 'shared-coarse-input'
        with self.assertRaises(ValueError): c.validate_plan(p)

    def dependent_operator(self):
        package = self.root / 'dependent-package'; package.mkdir()
        plan = json.loads(json.dumps(self.plan)); plan['source']['job_id'] = '65135226'
        plan['source']['path'] = '/scratch/cfdreader/aero/solve/results/65135226/result.sim'
        for row in plan['files']:
            path = package / row['name']; path.parent.mkdir(exist_ok=True)
            path.write_bytes((self.package / row['name']).read_bytes())
        c.write_json(package / 'export-plan.json', plan)
        state = self.root / 'dependent-state'; local.prepare(package, state, 'cfdreader')
        op = local.Operator(state, self.transport); op.stage(); return op

    def test_preview_dependency_exact_receipt_and_argv_and_recovery_binding(self):
        prior = self.preview(); op = self.dependent_operator()
        name, work, _ = self.jobs[prior['job_id']]
        self.jobs[prior['job_id']] = (name, work, 'RUNNING')
        self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired): op.submit('preview', after_preview_job=prior['job_id'])
        self.assertIn('--dependency=afterany:' + prior['job_id'], self.calls[-1])
        self.fail_ack = False
        value = op.recover('preview')['receipt']
        self.assertEqual(value['inputs'], {'after_preview_job': prior['job_id']})
        self.assertTrue(value['recovered']); self.assertEqual(len(self.jobs), 2)
        request = dict(op.operator, operation='recover', stage='preview', config_sha256=None,
                       after_preview_job='999')
        with self.assertRaisesRegex(ValueError, 'dependency differs'): remote.execute(request)

    def test_completed_preview_dependency_omitted_but_requested_input_preserved(self):
        prior = self.preview(); op = self.dependent_operator()
        value = op.submit('preview', after_preview_job=prior['job_id'])['receipt']
        self.assertFalse(any(arg.startswith('--dependency=') for arg in self.calls[-1]))
        self.assertFalse(any(arg.startswith('--dependency=') for arg in self.calls[-2]))
        self.assertEqual(value['inputs'], {'after_preview_job': prior['job_id']})

    def test_pending_and_running_preview_dependencies_remain_afterany(self):
        prior = self.preview(); name, work, _ = self.jobs[prior['job_id']]
        for state in ('PENDING', 'RUNNING'):
            self.jobs[prior['job_id']] = (name, work, state)
            self.assertEqual(remote.preview_dependency({'stage': 'preview', 'after_preview_job': prior['job_id']}, Path(prior['run_dir'])),
                             ['--dependency=afterany:' + prior['job_id']])

    def test_preview_dependency_refuses_wrong_job_nonpreview_unrelated_directory(self):
        prior = self.preview(); op = self.dependent_operator()
        name, work, status = self.jobs[prior['job_id']]
        self.jobs['998'] = (name, work, status)
        self.jobs['999'] = (name, '/scratch/cfdreader/aero/unrelated-solve', status)
        for predecessor in ('998', '999'):
            with self.assertRaises(ValueError):
                remote.execute(dict(op.operator, operation='submit', stage='preview', config_sha256=None,
                                    after_preview_job=predecessor))
        out, config = self.output(prior)
        render = self.operator.submit('render', config, preview_job=prior['job_id'],
                                      approved_config=(out / 'render-config.json').as_posix())['receipt']
        with self.assertRaisesRegex(ValueError, 'exact receipted preview'):
            remote.execute(dict(op.operator, operation='submit', stage='preview', config_sha256=None,
                                after_preview_job=render['job_id']))
        with self.assertRaisesRegex(ValueError, 'only for preview'):
            op.submit('render', config, after_preview_job=prior['job_id'])


    # Staging account selection: cfdops or cfdreader, explicit, allowlisted.
    def cfdops_operator(self, name='cfdops-state'):
        state = self.root / name; local.prepare(self.package, state, 'cfdops')
        self.login = 'cfdops'
        return local.Operator(state, self.transport)

    def test_cfdreader_state_is_unchanged_and_recovery_filters_cfdreader(self):
        self.assertEqual(Path(self.operator.operator['run_dir']).parent, self.remote)
        self.assertEqual(self.operator.fir_user, 'cfdreader')
        self.operator.stage(); self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired): self.operator.submit('preview')
        self.fail_ack = False; self.operator.recover('preview')
        sacct = [argv for argv in self.calls if argv[0] == 'sacct' and '-u' in argv]
        self.assertEqual([argv[argv.index('-u') + 1] for argv in sacct], ['cfdreader'])
        self.assertTrue((self.remote / 'completed-export-intents').is_dir())

    def test_cfdops_stages_in_own_root_reads_cfdreader_source_and_recovers_as_cfdops(self):
        op = self.cfdops_operator()
        self.assertEqual(op.fir_user, 'cfdops')
        # The source job stays cfdreader's; only staging moved.
        self.assertTrue(op.plan['source']['path'].startswith('/scratch/cfdreader/aero/'))
        run = Path(op.stage()['run_dir'])
        self.assertEqual(run.parent, self.cfdops_root)
        self.fail_ack = True
        with self.assertRaises(subprocess.TimeoutExpired): op.submit('preview')
        self.fail_ack = False
        receipt = op.recover('preview')['receipt']
        self.assertEqual(Path(receipt['run_dir']).parent, self.cfdops_root)
        sacct = [argv for argv in self.calls if argv[0] == 'sacct' and '-u' in argv]
        self.assertEqual([argv[argv.index('-u') + 1] for argv in sacct], ['cfdops'])
        self.assertTrue((self.cfdops_root / 'completed-export-intents').is_dir())
        self.assertFalse((self.remote / 'completed-export-intents').exists())

    def test_route_login_must_match_the_state_account(self):
        self.login = 'cfdops'  # cfdreader state over a cfdops login
        with self.assertRaisesRegex(ValueError, 'route account differs'): self.operator.stage()
        op = self.cfdops_operator('cfdops-mismatch'); self.login = 'cfdreader'
        with self.assertRaisesRegex(ValueError, 'route account differs'): op.stage()
        self.assertEqual(self.jobs, {})
        with patch.object(remote, 'current_user', side_effect=c.OperatorError('Fir account identity unavailable')):
            with self.assertRaisesRegex(ValueError, 'identity unavailable'): self.operator.recover_stage()

    def test_cross_account_claim_of_the_same_package_is_refused(self):
        self.preview()  # cfdreader claims the preview key
        op = self.cfdops_operator(); op.stage()
        with self.assertRaisesRegex(ValueError, 'claimed by Fir account cfdreader'): op.submit('preview')
        self.assertEqual(len(self.jobs), 1)
        # The refused attempt released its own claim and left no run intent.
        key = c.stage_key(op.digest, self.plan['target'], 'preview')
        self.assertFalse((self.cfdops_root / 'completed-export-intents' / (key + '.json')).exists())
        self.assertFalse((Path(op.operator['run_dir']) / ('intent-' + key + '.json')).exists())

    def preview_key(self):
        return c.stage_key(self.operator.digest, self.plan['target'], 'preview')

    def journal_entries(self, root):
        journal = root / 'completed-export-intents'
        return sorted(p.name for p in journal.iterdir()) if journal.exists() else []

    def test_claim_then_check_interleaving_lets_at_most_one_account_submit(self):
        # cfdreader has claimed the key but not yet checked cfdops's journal when
        # cfdops's whole submission runs: cfdops sees cfdreader's claim and backs off.
        self.operator.stage(); op = self.cfdops_operator(); op.stage(); self.login = 'cfdreader'
        real, nested = remote.claimed_elsewhere, []
        def interleaved(key, run):
            if not nested:
                nested.append(run); self.login = 'cfdops'
                try:
                    with self.assertRaisesRegex(ValueError, 'claimed by Fir account cfdreader'): op.submit('preview')
                finally:
                    self.login = 'cfdreader'
            return real(key, run)
        with patch.object(remote, 'claimed_elsewhere', interleaved):
            receipt = self.operator.submit('preview')['receipt']
        self.assertEqual(nested, [Path(self.operator.operator['run_dir'])])
        self.assertEqual(list(self.jobs), [receipt['job_id']])
        self.assertEqual(len([argv for argv in self.calls if argv[:2] == ['sbatch', '--parsable']]), 1)
        self.assertEqual(self.journal_entries(self.remote), [self.preview_key() + '.json'])
        self.assertEqual(self.journal_entries(self.cfdops_root), [])

    def test_concurrent_claims_both_back_off_never_two_sbatch_and_a_later_submit_succeeds(self):
        self.operator.stage(); op = self.cfdops_operator(); op.stage()
        logins = threading.local()
        p = patch.object(remote, 'current_user', lambda: getattr(logins, 'user', self.login)); p.start(); self.addCleanup(p.stop)
        real = remote.claimed_elsewhere
        claimed, checked = threading.Barrier(2, timeout=20), threading.Barrier(2, timeout=20)
        def interleaved(key, run):
            claimed.wait()  # Both accounts hold their own claim before either checks.
            try:
                return real(key, run)
            finally:
                checked.wait()  # Neither releases before both have checked.
        results = {}
        def submit(user, operator):
            logins.user = user
            try:
                results[user] = operator.submit('preview')
            except Exception as exc:  # Recorded and asserted below.
                results[user] = exc
        with patch.object(remote, 'claimed_elsewhere', interleaved):
            threads = [threading.Thread(target=submit, args=pair) for pair in (('cfdreader', self.operator), ('cfdops', op))]
            for thread in threads: thread.start()
            for thread in threads: thread.join(30)
        self.assertCountEqual(results, ['cfdreader', 'cfdops'])
        self.assertIsInstance(results['cfdreader'], c.OperatorError); self.assertIn('claimed by Fir account cfdops', str(results['cfdreader']))
        self.assertIsInstance(results['cfdops'], c.OperatorError); self.assertIn('claimed by Fir account cfdreader', str(results['cfdops']))
        self.assertEqual(self.jobs, {})
        self.assertEqual([argv for argv in self.calls if argv[:2] == ['sbatch', '--parsable']], [])
        self.assertEqual(self.journal_entries(self.remote), []); self.assertEqual(self.journal_entries(self.cfdops_root), [])
        # Released on both sides, so the key is unclaimed: a later single submission
        # from a fresh state succeeds, after which the other account is refused.
        retry = self.cfdops_operator('cfdops-retry'); retry.stage()
        self.assertEqual(retry.submit('preview')['receipt']['stage'], 'preview')
        self.assertEqual(len(self.jobs), 1)
        self.login = 'cfdreader'
        again = self.root / 'cfdreader-retry'; local.prepare(self.package, again, 'cfdreader')
        again = local.Operator(again, self.transport); again.stage()
        with self.assertRaisesRegex(ValueError, 'claimed by Fir account cfdops'): again.submit('preview')
        self.assertEqual(len(self.jobs), 1)

    def test_unreadable_other_account_journal_fails_closed_and_missing_one_is_no_claim(self):
        op = self.cfdops_operator(); op.stage()
        blocked, real = self.remote / 'completed-export-intents', os.lstat
        def lstat(path, *args, **kwargs):
            if Path(path).parent == blocked:
                raise PermissionError(13, 'Permission denied')
            return real(path, *args, **kwargs)
        with patch.object(remote.os, 'lstat', lstat):
            with self.assertRaisesRegex(ValueError, "Cannot read Fir account cfdreader's submission journal at .*"
                                                    'completed-export-intents; refusing to submit.*ACL'):
                op.submit('preview')
        self.assertEqual(self.jobs, {}); self.assertEqual(self.journal_entries(self.cfdops_root), [])
        # cfdreader's journal directory does not exist at all (ENOENT): no claim.
        self.assertFalse(blocked.exists())
        fresh = self.cfdops_operator('cfdops-after-acl'); fresh.stage()
        self.assertEqual(fresh.submit('preview')['receipt']['stage'], 'preview')
        self.assertEqual(len(self.jobs), 1)

    def test_a_missing_source_at_stage_is_final_but_a_missing_stage_stays_unresolved(self):
        # #210: stage reads a completed source, which can't appear later: final, never repeated to a deadline.
        with patch.object(remote, 'completed_source', side_effect=FileNotFoundError(2, 'No such file')):
            with self.assertRaisesRegex(c.OperatorError, 'completed source or package file is missing on Fir; nothing was submitted'):
                self.operator.stage()
        self.assertFalse(Path(self.operator.operator['run_dir']).exists())
        self.assertEqual(self.jobs, {})
        # Inspecting a stage that may still be on its way keeps a missing directory unresolved.
        with self.assertRaises(FileNotFoundError): self.operator.recover_stage()

    # --- #230: back-off keeps its error and only removes its own claim ---

    def claim_setup(self):
        """A staged cfdreader run and a fresh claim key; the claim file path it will use."""
        self.operator.stage(); run = Path(self.operator.operator['run_dir'])
        key = c.sha(b'claim-test'); intent = {'key': key, 'job_name': 'export-' + key[:32]}
        return run, key, intent, self.remote / 'completed-export-intents' / (key + '.json')

    def failing_unlink(self, path):
        """Path.unlink that fails with EACCES for ``path`` only."""
        real = Path.unlink
        def unlink(self_, *args, **kwargs):
            if Path(self_) == path:
                raise PermissionError(13, 'Permission denied')
            return real(self_, *args, **kwargs)
        return patch.object(Path, 'unlink', unlink)

    def test_back_off_keeps_the_original_error_when_the_release_fails(self):
        run, key, intent, path = self.claim_setup()
        original = c.OperatorError("Cannot read Fir account cfdops's submission journal at /scratch/cfdops/aero/"
                                   'completed-export-intents; refusing to submit. Grant this account an ACL on it (README)')
        with patch.object(remote, 'claimed_elsewhere', side_effect=original), self.failing_unlink(path):
            with self.assertRaises(c.OperatorError) as caught:
                remote.claim(key, run, intent)
        # The very same fail-closed error, not the unlink failure, and it says the claim is still there.
        self.assertIs(caught.exception, original)
        self.assertTrue(str(caught.exception).startswith("Cannot read Fir account cfdops's submission journal"))
        self.assertIn('own claim NOT released (PermissionError)', str(caught.exception))
        self.assertIsInstance(caught.exception.__context__, PermissionError)
        self.assertTrue(path.exists())
        # The worst-case message still fits the transport's 300-character bound.
        self.assertLess(len(str(caught.exception)), 300)
        # A non-validation error is kept the same way, with the failure chained.
        path.unlink(); unexpected = RuntimeError('lookup crashed')
        with patch.object(remote, 'claimed_elsewhere', side_effect=unexpected), self.failing_unlink(path):
            with self.assertRaises(RuntimeError) as caught:
                remote.claim(key, run, intent)
        self.assertIs(caught.exception, unexpected)
        self.assertIsInstance(caught.exception.__context__, PermissionError)

    def journal_names(self):
        return sorted(p.name for p in (self.remote / 'completed-export-intents').iterdir())

    def watch_claim_name(self, path):
        """Record every unlink/lstat/open of the claim name itself (a failed create must never touch it)."""
        touched, real_unlink, real_lstat, real_open = [], c.os.unlink, c.os.lstat, c.os.open
        def unlink(name, *a, **k):
            if Path(name) == path: touched.append('unlink')
            return real_unlink(name, *a, **k)
        def lstat(name, *a, **k):
            if Path(name) == path: touched.append('lstat')
            return real_lstat(name, *a, **k)
        def open_(name, *a, **k):
            if Path(name) == path: touched.append('open')
            return real_open(name, *a, **k)
        return touched, contextlib.ExitStack(), (patch.object(c.os, 'unlink', unlink), patch.object(c.os, 'lstat', lstat), patch.object(c.os, 'open', open_))

    def test_a_failed_claim_create_never_creates_or_touches_the_claim_name(self):
        # #270 review: a failed create (ENOSPC at fsync, a failing close, a failed link) leaves no claim and never
        # opens, inspects or removes the claim name, so a peer's file there can never be deleted. Only this call's
        # private temporary file is removed, and the next attempt claims normally.
        run, key, intent, path = self.claim_setup()
        journal_before = None
        real_close = c.os.close
        def failing_close(fd):
            real_close(fd)
            raise OSError(5, 'Input/output error')
        cases = {
            'fsync': patch.object(c.os, 'fsync', side_effect=OSError(28, 'No space left on device')),
            'write': patch.object(c.os, 'write', side_effect=OSError(28, 'No space left on device')),
            'close': patch.object(c.os, 'close', side_effect=failing_close),
            'link': patch.object(c.os, 'link', side_effect=OSError(1, 'Operation not permitted')),
        }
        for name, failure in cases.items():
            with self.subTest(failure=name):
                remote.journal_path(key, run)  # The journal itself exists before the attempt.
                journal_before = self.journal_names()
                touched, stack, watches = self.watch_claim_name(path)
                with stack:
                    for watch in watches: stack.enter_context(watch)
                    stack.enter_context(failure)
                    with self.assertRaises(OSError) as caught:
                        remote.claim(key, run, intent)
                self.assertNotIsInstance(caught.exception, FileExistsError)
                self.assertEqual(touched, [], 'the claim name was touched')
                self.assertFalse(path.exists())
                self.assertEqual(self.journal_names(), journal_before, 'no temporary file is left')
        self.assertEqual(remote.claim(key, run, intent), path)
        self.assertEqual(json.loads(path.read_text()), intent)

    def test_a_claim_name_that_exists_is_never_replaced_or_removed(self):
        # A peer's (or an earlier) file at the claim name: the create fails with FileExistsError and leaves it as it was.
        run, key, intent, path = self.claim_setup()
        remote.journal_path(key, run); path.write_text('peer')
        before = self.journal_names()
        with self.assertRaises(FileExistsError):
            remote.claim(key, run, intent)
        self.assertEqual(path.read_text(), 'peer')
        self.assertEqual(self.journal_names(), before)

    def test_a_complete_claim_stands_even_if_its_temporary_name_cannot_be_removed(self):
        run, key, intent, path = self.claim_setup()
        real_unlink = c.os.unlink
        def unlink(name, *a, **k):
            if Path(name).name.startswith('.tmp-'):
                raise PermissionError(13, 'Permission denied')
            return real_unlink(name, *a, **k)
        with patch.object(c.os, 'unlink', unlink):
            self.assertEqual(remote.claim(key, run, intent), path)
        self.assertEqual(json.loads(path.read_text()), intent)
        # The identity returned is the claim's own, so back-off can still release it.
        stray = [p for p in path.parent.iterdir() if p.name.startswith('.tmp-')]
        self.assertEqual(len(stray), 1)
        self.assertEqual(os.lstat(stray[0]).st_ino, os.lstat(path).st_ino)

    def test_a_receipt_name_at_the_255_character_limit_is_still_written(self):
        # #270 review: the temporary name was the final name plus 22 characters, so a 235-character artifact's
        # 255-character completion receipt failed (ENAMETOOLONG / EINVAL) after the artifact was fetched and verified.
        folder = self.remote / 'long-names'; folder.mkdir()
        if os.name == 'nt':
            folder = Path('\\\\?\\' + str(folder.resolve()))  # Windows' 260-character path limit, not the name limit.
        target = folder / ('a' * 235 + '.fetch-complete.json')
        self.assertEqual(len(target.name), 255)
        opened, real_open = [], c.os.open
        def record(name, *a, **k):
            opened.append(Path(name).name)
            return real_open(name, *a, **k)
        with patch.object(c.os, 'open', record):
            identity = c.write_json(target, {'bytes': 1})
        self.assertEqual(json.loads(target.read_text()), {'bytes': 1})
        self.assertEqual(identity, (os.lstat(target).st_dev, os.lstat(target).st_ino))
        # The temporary name is short and independent of the final name: .tmp-<16 hex>.
        self.assertEqual(len(opened), 1); self.assertRegex(opened[0], r'^\.tmp-[0-9a-f]{16}$')
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [target.name])

    def test_every_state_file_is_created_complete_or_not_at_all(self):
        # The same atomic create serves every state, intent and receipt file: a failed write leaves no partial file at
        # the name (a partial receipt would read as corrupt, where a missing one is the normal recover path).
        target = self.remote / 'receipt-test.json'
        with patch.object(c.os, 'fsync', side_effect=OSError(28, 'No space left on device')), self.assertRaises(OSError):
            c.write_json(target, {'job_id': '123'})
        self.assertFalse(target.exists())
        self.assertEqual([p.name for p in self.remote.iterdir() if p.name.startswith('.tmp-')], [])
        identity = c.write_json(target, {'job_id': '123'})
        self.assertEqual(target.read_bytes(), c.canonical({'job_id': '123'}) + b'\n')
        self.assertEqual(identity, (os.lstat(target).st_dev, os.lstat(target).st_ino))
        with self.assertRaises(FileExistsError):
            c.write_json(target, {'job_id': '456'})
        self.assertEqual(json.loads(target.read_text()), {'job_id': '123'})

    def test_back_off_after_another_accounts_claim_reports_a_kept_claim(self):
        run, key, intent, path = self.claim_setup()
        journal = self.cfdops_root / 'completed-export-intents'; journal.mkdir(); (journal / (key + '.json')).write_text('{}')
        with self.failing_unlink(path), self.assertRaises(c.OperatorError) as caught:
            remote.claim(key, run, intent)
        message = str(caught.exception)
        self.assertIn('claimed by Fir account cfdops; nothing was submitted', message)
        self.assertIn('own claim NOT released (PermissionError)', message)
        self.assertNotIn('this claim was released', message)
        self.assertTrue(path.exists())
        # When the release works the refusal says so, and the claim is gone.
        path.unlink()
        with self.assertRaisesRegex(c.OperatorError, 'claimed by Fir account cfdops.*this claim was released'):
            remote.claim(key, run, intent)
        self.assertFalse(path.exists())

    def test_back_off_never_unlinks_a_file_that_replaced_its_claim(self):
        # Sol's #229 scenario: the claim is renamed away and another file takes its path.
        run, key, intent, path = self.claim_setup()
        moved = path.with_name('moved.json')
        def replaced(key_, run_):
            os.replace(path, moved); path.write_text('{"someone":"else"}')
            raise c.OperatorError('lookup failed')
        with patch.object(remote, 'claimed_elsewhere', replaced), self.assertRaises(c.OperatorError) as caught:
            remote.claim(key, run, intent)
        self.assertEqual(str(caught.exception), 'lookup failed; own claim NOT released '
                         '(path now names another file): see README stuck claim')
        self.assertEqual(path.read_text(), '{"someone":"else"}')
        self.assertTrue(moved.exists())

    @unittest.skipUnless(os.name == 'posix', 'POSIX modes; run under WSL or Linux')
    def test_new_journal_keeps_group_rx_and_an_existing_journal_is_untouched(self):
        old = os.umask(0o077); self.addCleanup(os.umask, old)  # As execute() sets it on Fir.
        run = self.remote / 'export-x'
        journal = self.remote / 'completed-export-intents'
        remote.journal_path(c.sha(b'a'), run)
        self.assertEqual(journal.stat().st_mode & 0o777, 0o750)
        existing = self.cfdops_root / 'completed-export-intents'; existing.mkdir(mode=0o700)
        remote.journal_path(c.sha(b'a'), self.cfdops_root / 'export-x')
        self.assertEqual(existing.stat().st_mode & 0o777, 0o700)

    @unittest.skipUnless(os.name == 'posix' and shutil.which('setfacl') and shutil.which('getfacl'),
                         'POSIX ACLs need setfacl/getfacl; run under WSL or Linux')
    def test_new_journal_under_a_default_acl_keeps_an_rx_mask(self):
        # #230: with a named-user default ACL, a 0700 mkdir zeroes the mask and locks the other account out.
        old = os.umask(0o077); self.addCleanup(os.umask, old)
        acl = subprocess.run(['setfacl', '-d', '-m', 'u:0:rx,m::rx', str(self.remote)], capture_output=True)
        if acl.returncode:
            self.skipTest('this filesystem does not support POSIX ACLs')
        remote.journal_path(c.sha(b'a'), self.remote / 'export-x')
        listing = subprocess.run(['getfacl', '-cpn', str(self.remote / 'completed-export-intents')],
                                 capture_output=True, text=True, check=True).stdout.split()
        self.assertIn('mask::r-x', listing)
        self.assertIn('user:0:r-x', listing)

    @unittest.skipUnless(os.name == 'posix' and shutil.which('setfacl') and shutil.which('getfacl'),
                         'POSIX ACLs need setfacl/getfacl; run under WSL or Linux')
    def test_claim_files_under_a_default_acl_give_no_group_or_named_user_read(self):
        # #270 round 1: a 0666 create under a default ACL ignores the umask, so the group/named entries could read claims.
        old = os.umask(0o077); self.addCleanup(os.umask, old)
        acl = subprocess.run(['setfacl', '-d', '-m', 'u:0:rx,g:0:rx,m::rx', str(self.remote)], capture_output=True)
        if acl.returncode:
            self.skipTest('this filesystem does not support POSIX ACLs')
        run, key, intent, path = self.claim_setup()
        remote.claim(key, run, intent)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        listing = subprocess.run(['getfacl', '-cpn', str(path)], capture_output=True, text=True, check=True).stdout.split()
        self.assertIn('mask::---', listing)
        self.assertNotIn('mask::r--', listing); self.assertNotIn('mask::r-x', listing)
        # The journal itself still lets the named account look entries up.
        journal = subprocess.run(['getfacl', '-cpn', str(path.parent)], capture_output=True, text=True, check=True).stdout.split()
        self.assertIn('mask::r-x', journal)

    def test_every_operator_error_message_fits_the_transport_with_room_to_spare(self):
        # SSHTransport refuses a remote message of 300+ characters; keep every one at most 250.
        import ast
        limit = 250
        for module in (remote, c, local):
            tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                    continue
                arg = (node.args[1] if node.func.id == 'require' and len(node.args) > 1 else
                       node.args[0] if node.func.id == 'OperatorError' and node.args else None)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    with self.subTest(module=module.__name__, line=node.lineno):
                        self.assertLessEqual(len(arg.value), limit)
        # The longest composed messages, built by the real code with production paths and any exception name.
        class AnExceptionWhoseNameIsMuchLongerThanAnyRealOne(OSError):
            pass
        run, key, intent, path = self.claim_setup()
        remote.journal_path(key, run)  # Creates the journal.
        messages = []
        def unlink_fails(self_, *args, **kwargs):
            raise AnExceptionWhoseNameIsMuchLongerThanAnyRealOne()
        for user in c.FIR_USERS:
            def unreadable(path_, *args, **kwargs):
                raise PermissionError(13, 'Permission denied')
            with patch.dict(c.WORK_ROOTS, dict(zip(c.FIR_USERS, c.SOURCE_ROOTS))), patch.object(remote.os, 'lstat', unreadable):
                with self.assertRaises(c.OperatorError) as caught:
                    remote.claimed_elsewhere(key, Path('/scratch/nobody/aero/export-x'))
            original = caught.exception
            identity = c.write_json(path, intent)
            with patch.object(Path, 'unlink', unlink_fails), self.assertRaises(c.OperatorError) as caught:
                remote.back_off(path, identity, original)
            messages.append(str(caught.exception))
            path.unlink()
            for failing in (True, False):
                with patch.object(remote, 'claimed_elsewhere', return_value=user), \
                        patch.object(Path, 'unlink', unlink_fails) if failing else contextlib.nullcontext(), \
                        self.assertRaises(c.OperatorError) as caught:
                    remote.claim(key, run, intent)
                messages.append(str(caught.exception))
                if path.exists():
                    path.unlink()
        self.assertTrue(any("Cannot read Fir account" in m and 'NOT released' in m for m in messages))
        for message in messages:
            with self.subTest(message=message):
                self.assertLessEqual(len(message), limit)

    def test_write_json_refuses_an_existing_path_and_keeps_exact_bytes(self):
        target = self.root / 'record.json'
        identity = c.write_json(target, {'b': 1, 'a': '\n'})
        self.assertEqual(target.read_bytes(), b'{"a":"\\n","b":1}\n')  # No newline translation on Windows.
        self.assertEqual(identity, (target.stat().st_dev, target.stat().st_ino))
        with self.assertRaises(FileExistsError): c.write_json(target, {})

    def test_fir_user_allowlist_rejects_others_and_path_injection(self):
        for bad in ('root', 'CFDREADER', 'cfdops ', ' cfdreader', 'cfdops\n', '', None, 3, '../cfdreader',
                    'cfdreader/../cfdops', 'cfdops/aero', 'cfdreader@fir', '*'):
            with self.subTest(user=bad):
                with self.assertRaisesRegex(ValueError, 'Fir account must be one of'): c.fir_user(bad)
                with self.assertRaises(ValueError): local.prepare(self.package, self.root / ('bad-' + str(abs(hash(bad)))), bad)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name.startswith('bad-')), [])
        name = Path(self.operator.operator['run_dir']).name
        for run_dir in ('/scratch/other/aero/' + name, (self.remote / 'nested' / name).as_posix(),
                        self.remote.as_posix(), '', None):
            with self.subTest(run_dir=run_dir), self.assertRaises(ValueError):
                c.run_dir_user(run_dir)
            if isinstance(run_dir, str) and run_dir:
                with self.assertRaises(ValueError):
                    remote.execute(dict(self.operator.operator, run_dir=run_dir, operation='inspect'))

    def test_source_may_live_under_either_allowlisted_account_only(self):
        for path in ('/scratch/cfdops/aero/solve/results/65135225/result.sim',
                     '/scratch/cfdreader/aero/solve/results/65135225/result.sim'):
            plan = json.loads(json.dumps(self.plan)); plan['source']['path'] = path
            self.assertIs(c.validate_plan(plan), plan)
            self.assertEqual(c.source_user(path), path.split('/')[2])
        for path in ('/scratch/other/aero/solve/results/65135225/result.sim',
                     '/scratch/cfdops/aero/../other/results/65135225/result.sim',
                     '/scratch/cfdops/aeroX/results/65135225/result.sim',
                     '/home/cfdops/aero/results/65135225/result.sim'):
            plan = json.loads(json.dumps(self.plan)); plan['source']['path'] = path
            with self.subTest(path=path), self.assertRaises(ValueError): c.validate_plan(plan)
            with self.subTest(path=path), self.assertRaises(ValueError): c.source_user(path)
        plan = json.loads(json.dumps(self.plan))
        plan['source']['path'] = '/scratch/cfdops/aero/solve/results/65135225/result.sim'
        with patch.object(remote, 'scheduler_record', return_value=['65135225', 'COMPLETED', '/scratch/cfdops/aero/solve']), \
             patch.object(remote, 'file_identity', return_value={'bytes': 12, 'sha256': 'a' * 64}):
            self.assertEqual(SOURCE_CHECK(plan)['work_dir'], '/scratch/cfdops/aero/solve')

    def test_ssh_route_user_is_parsed_and_allowlisted(self):
        self.assertEqual(local.route_user(['ssh', '-S', 'sock', 'cfdops@login.cluster.example']), 'cfdops')
        self.assertEqual(local.route_user(['ssh', '-l', 'cfdreader', 'fir']), 'cfdreader')
        self.assertIsNone(local.route_user(['ssh', 'fir-alias']))
        for argv in (['ssh', 'root@fir'], ['ssh', '-l', 'cfdops', 'cfdreader@fir'], ['ssh', '-l', 'x', 'fir']):
            with self.subTest(argv=argv), self.assertRaises(ValueError): local.SSHTransport(argv)
        with self.assertRaisesRegex(ValueError, 'route account differs'):
            local.Operator(self.state, local.SSHTransport(['ssh', 'cfdops@login.cluster.example']))
        self.assertEqual(local.Operator(self.state, local.SSHTransport(['ssh', 'cfdreader@login.cluster.example'])).fir_user, 'cfdreader')

    def test_ssh_route_user_reads_every_ssh_spelling_of_the_account(self):
        # #230: -lUSER, -o User=NAME, -oUser=NAME, -o "User NAME" (keys in any case), as ssh's getopt reads them.
        collector = ['ssh', '-F', '/dev/null', '-S', '/home/cfdops/.ssh/cluster-control', '-o', 'BatchMode=yes',
                     '-o', 'StrictHostKeyChecking=yes', '-o', 'UserKnownHostsFile=/home/cfdops/.ssh/fir_known_hosts',
                     '-o', 'ConnectTimeout=8', '-o', 'ControlMaster=no', '-o', 'ProxyCommand=false', 'cfdreader@login.cluster.example']
        for argv, expected in ((['ssh', '-lcfdops', 'fir'], 'cfdops'),
                               (['ssh', '-o', 'User=cfdops', 'fir'], 'cfdops'),
                               (['ssh', '-oUser=cfdreader', 'fir'], 'cfdreader'),
                               (['ssh', '-o', 'User cfdops', 'fir'], 'cfdops'),
                               (['ssh', '-o', 'USER = cfdops', 'fir'], 'cfdops'),
                               (['ssh', '-o', 'user="cfdops"', 'fir'], 'cfdops'),
                               (['ssh', '-4lcfdops', 'fir'], 'cfdops'),
                               (['ssh', 'fir', '-l', 'cfdops'], 'cfdops'),
                               (['ssh', '-o', 'User=cfdops', 'cfdops@fir'], 'cfdops'),
                               (['ssh', 'ssh://cfdops@fir:22'], 'cfdops'),
                               (collector, 'cfdreader'),
                               # Another option's value is never an account.
                               (['ssh', '-S', '-cfdreader.sock', 'fir'], None),
                               (['ssh', '-o', 'UserKnownHostsFile=/x', '-i', '-lkey', 'fir'], None),
                               (['ssh', '-o', 'Users=cfdreader', 'fir'], None)):
            with self.subTest(argv=argv):
                self.assertEqual(local.route_user(argv), expected)
        for argv, message in ((['ssh', '-lcfdops', 'cfdreader@fir'], 'more than one account'),
                              (['ssh', '-o', 'User=cfdops', '-l', 'cfdreader', 'fir'], 'more than one account'),
                              (['ssh', '-oUser=cfdreader', '-o', 'user cfdops', 'fir'], 'more than one account'),
                              (['ssh', 'fir', '-l', 'cfdreader', '-o', 'User=cfdops'], 'more than one account'),
                              (['ssh', '-oUser=root', 'fir'], 'Fir account must be one of'),
                              (['ssh', '-o', 'User=cfdops ', '-lcfdops2', 'fir'], 'more than one account'),
                              (['ssh', '-Z', 'fir'], 'option this helper does not know'),
                              (['ssh', 'fir', '-l'], 'has no value')):
            with self.subTest(argv=argv), self.assertRaisesRegex(ValueError, message):
                local.SSHTransport(argv)

    def test_cli_prepare_requires_explicit_account_or_matching_route(self):
        with self.assertRaisesRegex(ValueError, 'Staging Fir account required'): local.prepare_user(None)
        self.assertEqual(local.prepare_user('cfdops'), 'cfdops')
        route = self.root / 'route.json'
        c.write_json(route, ['ssh', '-S', 'sock', 'cfdops@login.cluster.example'])
        self.assertEqual(local.prepare_user(None, route), 'cfdops')
        self.assertEqual(local.prepare_user('cfdops', route), 'cfdops')
        with self.assertRaisesRegex(ValueError, 'differs from the SSH route'): local.prepare_user('cfdreader', route)
        alias = self.root / 'alias.json'; c.write_json(alias, ['ssh', 'fir-alias'])
        with self.assertRaisesRegex(ValueError, 'Staging Fir account required'): local.prepare_user(None, alias)
        with self.assertRaises(ValueError): local.prepare_user('nobody')

    def test_recover_missing_local_intent_proves_unsubmitted_remotely(self):
        # Crash between media_worker journal save and Operator.submit() writing local-intent (#305).
        self.operator.stage()
        key = c.stage_key(self.operator.digest, self.plan['target'], 'preview')
        self.assertFalse((self.state / ('local-intent-' + key + '.json')).exists())
        result = self.operator.recover('preview')
        self.assertEqual(result, {'unsubmitted': True, 'key': key})
        # Subsequent submit succeeds cleanly.
        submitted = self.operator.submit('preview')
        self.assertEqual(submitted['receipt']['stage'], 'preview')

    def test_recover_missing_local_intent_refuses_when_local_receipt_exists(self):
        self.operator.stage()
        receipt = self.operator.submit('preview')['receipt']
        key = receipt['key']
        # Simulate lost local intent while durable local submission receipt remains (#305): fail closed locally before RPC.
        (self.state / ('local-intent-' + key + '.json')).unlink()
        calls = []
        original_send = self.operator.send
        def guarded_send(op, **kwargs):
            calls.append(op)
            return original_send(op, **kwargs)
        self.operator.send = guarded_send
        try:
            with self.assertRaisesRegex(c.OperatorError, 'Local submission receipt exists without intent'):
                self.operator.recover('preview')
            self.assertEqual(calls, [])
        finally:
            self.operator.send = original_send

    def test_recover_missing_local_intent_refuses_when_remote_claim_or_job_exists(self):
        self.operator.stage()
        receipt = self.operator.submit('preview')['receipt']
        key = receipt['key']
        # Simulate lost local intent and receipt after a real remote submission: must fail closed remotely.
        (self.state / ('local-intent-' + key + '.json')).unlink()
        (self.state / ('local-receipt-' + key + '.json')).unlink()
        with self.assertRaisesRegex(c.OperatorError, 'operator recovery required'):
            self.operator.recover('preview')
        # Even if journal and run markers were deleted, an existing scheduler job still blocks release.
        remote.journal_path(key, Path(receipt['run_dir'])).unlink()
        (Path(receipt['run_dir']) / ('intent-' + key + '.json')).unlink()
        remote.receipt_path(Path(receipt['run_dir']), key).unlink()
        with self.assertRaisesRegex(c.OperatorError, 'Scheduler job exists without local intent'):
            self.operator.recover('preview')


SOURCE_CHECK = remote.completed_source


if __name__ == '__main__':
    unittest.main()
