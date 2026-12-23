"""run_job.py session orchestration with fake STAR processes (no STAR, no Slurm, no real signals)."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'templates'))
import run_job

SHA = 'd' * 64
PLAN_ID = 'a235ac84-023f-48e5-9dec-4d9b3ce2267d'
KILL = 9


class FakeStar:
    """A Popen stand-in: its script yields STAR output lines (an int is the exit code) and performs file side effects.

    SIGTERM ends it with -15 unless ignore_term; SIGKILL ends it with -9. hold_open keeps its output open after it
    exits, like a descendant outside the signalled group that inherited the pipe.
    """

    def __init__(self, script, argv, env, pid, ignore_term=False, ignore_kill=False, hold_open=None):
        self.argv, self.env, self.pid, self.code = argv, env, pid, None
        self.ignore_term, self.ignore_kill, self.hold_open, self.signal = ignore_term, ignore_kill, hold_open, None
        self.stdout = self.lines(script)

    def lines(self, script):
        code = 0
        for item in script(self):
            if self.signal:
                code = -self.signal
                break
            if isinstance(item, int):
                code = item
            else:
                yield item + '\n'
        self.code = -self.signal if self.signal else code
        if self.hold_open is not None:
            self.hold_open.wait(30)

    def deliver(self, sig):
        if (sig == KILL and not self.ignore_kill) or (sig == signal.SIGTERM and not self.ignore_term):
            self.signal = self.signal or sig

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        until = None if timeout is None else time.monotonic() + timeout
        while self.code is None:
            if until is not None and time.monotonic() >= until:
                raise subprocess.TimeoutExpired(self.argv, timeout)
            time.sleep(0.01)
        return self.code


class Sessions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.out = self.root / 'results' / '123'
        self.work = self.root / 'tmp' / 'private'
        self.out.mkdir(parents=True)
        self.work.mkdir(parents=True)
        (self.work / 'input.sim').write_bytes(b'staged input')
        self.command = ['starccm+', '-power', '-np', '384', '-batch', str(self.work / 'FirRun.java'), str(self.work / 'input.sim')]
        self.launched, self.scripts, self.handlers, self.signals = [], [], {}, []
        self.group_alive, self.before_popen, self.options = False, None, {}
        self.released = threading.Event()
        self.addCleanup(self.released.set)
        self.patches = [
            patch.object(run_job, '__file__', str(self.root / 'run_job.py')),
            patch.object(run_job, 'ResourceUsage', type('Resources', (), {'__init__': lambda s, *a: None, 'sample': lambda s: None})),
            patch.object(run_job, 'open_solver_log', lambda out: (out / 'star.log').open('a', encoding='utf-8')),
            patch.object(run_job.os, 'killpg', self.killpg, create=True),
            patch.object(run_job.signal, 'SIGKILL', KILL, create=True),
            patch.object(run_job.signal, 'signal', lambda sig, handler: self.handlers.__setitem__(sig, handler)),
            patch.object(run_job.subprocess, 'Popen', self.popen),
            patch.object(run_job, 'SESSION_GAP_SECONDS', 0),
            patch.object(run_job, 'LICENCE_RETRY_SECONDS', 0),
            patch.object(run_job, 'TEARDOWN_SECONDS', 0.2),
            patch.object(run_job, 'STEP_POLL_SECONDS', 0),
            patch.object(run_job, 'SOLVE_LAUNCH_MIN_SECONDS', 0),
            patch.dict(os.environ, dict(FIR_RESULTS=str(self.out), SLURM_JOB_ID='123', SLURM_JOB_NUM_NODES='1',
                                        LM_PROJECT='fixture-project', CDLMD_LICENSE_FILE='fixture-license',
                                        FIR_STAGED_INPUT=str(self.work / 'input.sim'), FIR_PHASE='inherited',
                                        FIR_SESSION_NONCE='inherited')),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def killpg(self, pid, sig):
        if sig == 0:
            if self.group_alive:
                return
            raise ProcessLookupError
        self.signals.append((pid, sig))
        for process in self.launched:
            if process.pid == pid:
                process.deliver(sig)

    def popen(self, argv, **options):
        if not self.scripts:
            raise AssertionError('unexpected STAR launch')
        if self.before_popen:
            self.before_popen()
        process = FakeStar(self.scripts.pop(0), argv, options['env'], 5000 + len(self.launched), **self.options)
        self.launched.append(process)
        return process

    def plan(self, mode='mesh-solve'):
        (self.root / 'plan.json').write_text(json.dumps(dict(id=PLAN_ID, mode=mode, source=dict(sha256=SHA, size_bytes=10),
                                                             resources=dict(hours=1))))

    def record(self, nonce, state=b'initialized iteration-zero state', **changes):
        path = self.out / 'checkpoint-0.sim'
        if state is not None:
            path.write_bytes(state)
        info = path.stat()
        fields = {'schema': '1', 'job.id': '123', 'plan.id': PLAN_ID, 'input.sha256': SHA, 'attempt.nonce': nonce,
                  'file': 'checkpoint-0.sim', 'file.bytes': str(info.st_size), 'file.fingerprint': run_job.fingerprint(path),
                  'file.modified.ms': str(info.st_mtime_ns // 1_000_000), 'cells': '99967', **changes}
        text = '#Wed Dec 09 10:00:00 PST 2026\n' + ''.join(f'{key}={value}\n' for key, value in fields.items())
        (self.work / 'solve-handoff.properties').write_text(text, encoding='latin-1')

    def setup_script(self, after=None, **changes):
        def script(star):
            yield 'MESH_STAGE:meshing:Automated Mesh'
            yield 'FIR_SAVE_COMPLETE: meshed.sim'
            yield 'MESH_STAGE:solving'
            yield 'FIR_SAVE_COMPLETE: checkpoint-0.sim'
            self.record(star.env['FIR_SESSION_NONCE'], **changes)
            if after:
                after()
            yield 'FIR_SOLVE_HANDOFF: file=checkpoint-0.sim bytes=32 cells=99967'
        return script

    def solve_script(self, complete=True):
        def script(star):
            yield 'FIR_SOLVE_SESSION_STARTED'
            yield 'FIR_SOLVE_CHUNK: from=0 to=1 seconds=3.2'
            if complete:
                (self.out / 'complete.json').write_text('{}')
                yield 'FIR_JOB_MACRO_COMPLETE'
            else:
                yield 1
        return script

    @staticmethod
    def refused(star):
        yield 'Server::start -host node104 -port 47827'
        yield 'Error: License checkout failed for ccmppower'
        yield 1

    def run_job(self):
        return run_job.run(self.command)

    def bounded(self, seconds=20):
        """run() in a thread; a runner that does not return within seconds fails the test instead of hanging it."""
        outcome = {}
        thread = threading.Thread(target=lambda: outcome.setdefault('code', self.run_job()), daemon=True)
        start = time.monotonic()
        thread.start()
        thread.join(seconds)
        self.assertFalse(thread.is_alive(), 'the runner overran its deadline')
        return outcome.get('code'), time.monotonic() - start

    def status(self):
        return json.loads((self.out / 'monitoring' / 'status.json').read_text())

    def log(self):
        return (self.out / 'star.log').read_text(encoding='utf-8')

    def reset(self):
        self.launched.clear()
        self.signals.clear()
        for name in ('star.log', 'complete.json'):
            (self.out / name).unlink(missing_ok=True)

    def test_mesh_solve_meshes_in_one_session_and_solves_in_a_new_one_that_loads_checkpoint_0(self):
        self.plan()
        self.scripts = [self.setup_script(), self.solve_script()]
        self.assertEqual(self.run_job(), 0)
        setup, solve = self.launched
        self.assertEqual(setup.argv, self.command)
        self.assertEqual(setup.env['FIR_PHASE'], 'setup')
        self.assertEqual(solve.argv, self.command[:-1] + [str(self.out / 'checkpoint-0.sim')])
        self.assertEqual(solve.env['FIR_PHASE'], 'solve')
        self.assertRegex(setup.env['FIR_SESSION_NONCE'], r'^[0-9a-f]{32}$')
        self.assertEqual(solve.env['FIR_SESSION_NONCE'], setup.env['FIR_SESSION_NONCE'])
        for env in (setup.env, solve.env):
            self.assertEqual(env['FIR_REPORT_ALLOWLIST'].splitlines(), list(run_job.REPORT_DEFINITIONS))
        log = self.log()
        order = ['MESH_STAGE:solving', 'FIR_SAVE_COMPLETE: checkpoint-0.sim', 'FIR_SOLVE_HANDOFF:',
                 'FIR_SOLVE_SESSION_START: loading checkpoint-0.sim', 'FIR_SOLVE_SESSION_STARTED', 'FIR_SOLVE_CHUNK:', 'FIR_JOB_MACRO_COMPLETE']
        self.assertEqual([log.index(marker) for marker in order], sorted(log.index(marker) for marker in order))
        status = self.status()
        self.assertEqual((status['state'], status['stage'], status['errors']), ('validating', 'solving', []))
        self.assertEqual(status['solve_timing']['iterations'], 1)

    def test_other_modes_run_one_session_without_a_phase(self):
        for mode in ('solve', 'mesh-only'):
            with self.subTest(mode=mode):
                self.reset()
                self.plan(mode)

                def single(star):
                    (self.out / 'complete.json').write_text('{}')
                    yield 'FIR_JOB_MACRO_COMPLETE'
                self.scripts = [single]
                self.assertEqual(self.run_job(), 0)
                self.assertEqual(len(self.launched), 1)
                self.assertEqual(self.launched[0].argv, self.command)
                self.assertNotIn('FIR_PHASE', self.launched[0].env)
                self.assertNotIn('FIR_SESSION_NONCE', self.launched[0].env)

    def test_a_solve_is_not_started_when_staging_used_up_its_time(self):
        self.plan('solve')
        with patch.object(run_job, 'star_wall_seconds', return_value=299), patch.object(run_job, 'SOLVE_LAUNCH_MIN_SECONDS', 300):
            self.assertNotEqual(self.run_job(), 0)
        self.assertEqual(self.launched, [])
        self.assertEqual(self.status()['state'], 'failed')
        self.assertIn('Walltime guard: too little time left to start STAR and load the file; the solve was not started.',
                      self.status()['errors'])

    def assert_no_solve(self, error, launches=1):
        self.assertNotEqual(self.run_job(), 0)
        self.assertEqual(len(self.launched), launches, 'the solve session must not start')
        status = self.status()
        self.assertEqual(status['state'], 'failed')
        self.assertIn(error, status['errors'])
        if launches == 1:
            self.assertNotIn('FIR_SOLVE_SESSION_START', self.log())

    def test_a_failed_setup_session_never_starts_the_solve(self):
        self.plan()

        def failed(star):
            yield 'MESH_STAGE:meshing:Automated Mesh'
            yield 'MESH_FAILED:IllegalStateException'
            yield 1
        self.scripts = [failed]
        self.assert_no_solve('Mesh and solve setup session failed; the solve session was not started.')
        self.assertEqual(self.status()['stage'], 'meshing:Automated Mesh')

    def test_a_setup_session_without_its_record_or_with_completion_never_starts_the_solve(self):
        self.plan()

        def silent(star):
            yield 'FIR_SAVE_COMPLETE: checkpoint-0.sim'
        self.scripts = [silent]
        self.assert_no_solve('Mesh and solve setup session failed; the solve session was not started.')
        self.reset()
        self.scripts = [self.setup_script(after=lambda: (self.out / 'complete.json').write_text('{}'))]
        self.assert_no_solve('Mesh and solve setup session failed; the solve session was not started.')

    def test_evidence_left_by_an_earlier_attempt_in_a_reused_folder_is_refused(self):
        self.plan()
        setup_failed = 'Mesh and solve setup session failed; the solve session was not started.'
        # An earlier attempt's checkpoint and record, both an hour old.
        self.record('e' * 32)
        old = time.time() - 3600
        os.utime(self.out / 'checkpoint-0.sim', (old, old))

        def mesh_failed_exit_zero(star):
            yield 'MESH_STAGE:meshing:Automated Mesh'
            yield 'MESH_FAILED:IllegalStateException'
            yield 'FIR_SOLVE_HANDOFF: file=checkpoint-0.sim bytes=32 cells=99967'

        def no_new_record(star):
            yield 'MESH_STAGE:solving'
            yield 'FIR_SOLVE_HANDOFF: file=checkpoint-0.sim bytes=32 cells=99967'

        def old_checkpoint_new_record(star):
            self.record(star.env['FIR_SESSION_NONCE'], state=None)
            yield 'FIR_SOLVE_HANDOFF: file=checkpoint-0.sim bytes=32 cells=99967'

        for label, script, error in [
            ('MESH_FAILED with exit 0', mesh_failed_exit_zero, setup_failed),
            ('the earlier record', no_new_record, 'Solve handoff record is not from this setup session; the solve session was not started.'),
            ('the earlier checkpoint', old_checkpoint_new_record, 'Saved setup state predates this setup session; the solve session was not started.'),
        ]:
            with self.subTest(label):
                self.reset()
                self.scripts = [script]
                self.assert_no_solve(error)

    def test_a_stale_or_partial_checkpoint_0_is_never_loaded(self):
        self.plan()
        differs = 'Saved setup state differs from the file the setup session wrote; the solve session was not started.'
        for label, after, changes, error in [
            ('same size, other bytes', lambda: (self.out / 'checkpoint-0.sim').write_bytes(b'INITIALIZED ITERATION-ZERO STATE'), {}, differs),
            ('truncated', lambda: (self.out / 'checkpoint-0.sim').write_bytes(b'initialized'), {}, differs),
            ('other mtime', None, {'file.modified.ms': str(time.time_ns() // 1_000_000 + 60_000)}, differs),
            ('missing', lambda: (self.out / 'checkpoint-0.sim').unlink(), {}, 'Saved setup state is missing; the solve session was not started.'),
            ('another job', None, {'job.id': '124'}, 'Solve handoff record belongs to another job or plan; the solve session was not started.'),
            ('another plan', None, {'plan.id': 'b' * 36}, 'Solve handoff record belongs to another job or plan; the solve session was not started.'),
            ('another file', None, {'file': 'meshed.sim'}, 'Solve handoff record belongs to another job or plan; the solve session was not started.'),
        ]:
            with self.subTest(label):
                self.reset()
                self.scripts = [self.setup_script(after=after, **changes)]
                self.assert_no_solve(error)

    def test_the_setup_process_group_must_exit_before_the_solve_starts(self):
        self.plan()
        self.group_alive = True
        self.scripts = [self.setup_script()]
        self.assert_no_solve('Setup-session STAR processes did not exit; the solve session was not started.')
        self.assertIn((5000, KILL), self.signals)

    def test_ranks_on_another_node_must_be_confirmed_ended_before_the_solve(self):
        self.plan()
        os.environ['SLURM_JOB_NUM_NODES'] = '2'
        with patch.object(run_job, 'job_steps', return_value=['123.0']):
            self.scripts = [self.setup_script()]
            self.assert_no_solve('Setup-session STAR ranks are still running on another node; the solve session was not started.')
        # Steps that cannot be listed are not confirmed ended: no launch.
        self.reset()
        with patch.object(run_job, 'job_steps', return_value=None):
            self.scripts = [self.setup_script()]
            self.assert_no_solve('Setup-session STAR ranks on other nodes could not be confirmed ended '
                                 '(Slurm job steps could not be listed); the solve session was not started.')
        self.assertIn('FIR_SESSION_STEPS_UNKNOWN', self.log())
        # Unknown, then confirmed within the bound: the solve starts.
        self.reset()
        answers = [None, ['123.0'], []]
        with patch.object(run_job, 'TEARDOWN_SECONDS', 10), patch.object(run_job, 'job_steps', lambda job, timeout: answers.pop(0)):
            self.scripts = [self.setup_script(), self.solve_script()]
            self.assertEqual(self.run_job(), 0)
        self.assertEqual((len(self.launched), answers), (2, []))
        self.assertRegex(self.log(), r'FIR_SESSION_RELEASED: Setup-session at \S+; process group ended in \d+\.\d s; '
                                     r'other-node steps confirmed ended after 3 queries; teardown \d+\.\d s\n'
                                     r'FIR_SOLVE_SESSION_START:')

    def test_only_licence_checkout_refusals_count(self):
        for line in ('Error: License checkout failed for ccmppower', 'FlexNet Licensing error:-15,10',
                     'Failed to check out license feature ccmpsuite', 'Licensed number of users already reached.',
                     'Unable to check out a license', 'Unable to checkout license'):
            self.assertTrue(run_job.LICENCE_FAILURE.search(line), line)
        for line in ('Unable to list features for license file /home/cfdops/.licenses/ansys.lic.',
                     'Checking license file: [REDACTED]', 'This version of the code requires license version 2025.06 or greater.',
                     'License build date: 28 October 2024'):
            self.assertIsNone(run_job.LICENCE_FAILURE.search(line), line)

    def test_job_steps_counts_only_a_reply_that_shows_this_allocation(self):
        calls = []

        def squeue(stdout, returncode=0):
            def run(argv, **options):
                calls.append((argv, options))
                return type('Result', (), dict(returncode=returncode, stdout=stdout))()
            return run
        with patch.dict(os.environ, dict(SQUEUE_USERS='someone-else', SQUEUE_PARTITION='debug', SQUEUE_STATES='PD',
                                         SQUEUE_FORMAT='%j', SLURM_CLUSTERS='other', SLURM_TIME_FORMAT='relative',
                                         SLURM_CONF='/etc/slurm/slurm.conf', SLURM_CONF_SERVER='slurmctld:6817')):
            self.assertEqual(run_job.job_steps('123', run=squeue('123.batch\n123.extern\n'), timeout=7), [])
        argv, options = calls[-1]
        self.assertEqual(argv, ['squeue', '--noheader', '--steps', '--all', '--jobs=123', '--format=%i'])
        self.assertEqual(options['timeout'], 7)
        self.assertEqual(sorted(key for key in options['env'] if key.startswith(('SQUEUE_', 'SLURM_'))),
                         ['SLURM_CONF', 'SLURM_CONF_SERVER'])
        self.assertEqual(options['env']['SLURM_CONF_SERVER'], 'slurmctld:6817')
        # The step manager can omit running steps: unknown, without a query, read from the job environment.
        calls.clear()
        with patch.dict(os.environ, dict(SLURM_STEPMGR='node105')):
            self.assertIsNone(run_job.job_steps('123', run=squeue('123.batch\n123.extern\n')))
        self.assertEqual(calls, [])
        for stdout, expected in [
            ('123.batch\n123.extern\n123.0\n123.7\n', ['123.0', '123.7']),
            ('123.extern\n123.2\n', ['123.2']),
            ('', None),                              # a filter hid the allocation: unknown, not 'none left'
            ('123.0\n', None),                       # no .batch/.extern: not shown to be this allocation
            ('123.batch\n1234.1\n', None),           # another job's step
            ('123.batch\nJOBID\n', None),            # a header or other format
            ('123.batch 123.extern 123.0+0', None),  # unexpected step form
        ]:
            with self.subTest(stdout=stdout):
                self.assertEqual(run_job.job_steps('123', run=squeue(stdout)), expected)
        self.assertIsNone(run_job.job_steps('123', run=squeue('123.batch\n', returncode=1)))
        self.assertIsNone(run_job.job_steps('', run=squeue('123.batch\n')))
        calls.clear()
        self.assertIsNone(run_job.job_steps('123', run=squeue('123.batch\n'), timeout=0), 'no time left: no query')
        self.assertEqual(calls, [])

        def missing(*args, **kwargs):
            raise FileNotFoundError('squeue')
        self.assertIsNone(run_job.job_steps('123', run=missing))

    def test_teardown_has_one_deadline_and_caps_every_query_and_sleep(self):
        self.plan()
        os.environ['SLURM_JOB_NUM_NODES'] = '2'
        timeouts = []

        def hanging(job, timeout):
            # A step query that blocks for as long as it is allowed, then cannot answer.
            timeouts.append(timeout)
            time.sleep(timeout)
            return None
        alive_until = time.monotonic() + 0.6

        def killpg(pid, sig):
            if sig == 0 and time.monotonic() < alive_until:
                return
            if sig == 0:
                raise ProcessLookupError
            self.signals.append((pid, sig))
        with patch.object(run_job, 'TEARDOWN_SECONDS', 1.5), patch.object(run_job, 'job_steps', hanging), \
                patch.object(run_job.os, 'killpg', killpg, create=True):
            self.scripts = [self.setup_script()]
            start = time.monotonic()
            alive_until = start + 0.6
            code, elapsed = self.bounded()
        self.assertNotEqual(code, 0)
        self.assertLess(elapsed, 1.5 + 1.0, 'process wait and step polling share one 1.5 s budget')
        self.assertTrue(timeouts and all(0 < timeout <= 1.5 for timeout in timeouts), timeouts)
        self.assertLessEqual(timeouts[0], 1.5 - 0.5, 'the step query gets only what the process wait left')
        self.assertIn('Setup-session STAR ranks on other nodes could not be confirmed ended (Slurm job steps could not be listed); '
                      'the solve session was not started.', self.status()['errors'])
        # The job deadline caps the same budget.
        self.reset()
        timeouts.clear()
        with patch.object(run_job, 'star_wall_seconds', return_value=1), patch.object(run_job, 'TEARDOWN_SECONDS', 1.5), \
                patch.object(run_job, 'job_steps', hanging):
            self.scripts = [self.setup_script()]
            code, elapsed = self.bounded()
        self.assertLess(elapsed, 1 + 1.0)
        self.assertTrue(all(timeout <= 1 for timeout in timeouts), timeouts)
        self.assertIn('Walltime guard reached while confirming the Setup-session STAR ranks on other nodes ended; '
                      'the solve session was not started.', self.status()['errors'])

    def test_a_licence_refused_before_the_solve_macro_starts_is_retried(self):
        self.plan()
        self.scripts = [self.setup_script(), self.refused, self.solve_script()]
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(len(self.launched), 3)
        self.assertEqual(self.launched[1].argv, self.launched[2].argv)
        status = self.status()
        # Recorded errors are never cleared by a retry; the job still finishes.
        self.assertEqual((status['state'], status['errors']), ('validating', ['Solver reported a license checkout failure.']))
        self.assertIn('The solve session licence checkout was retried.', status['warnings'])
        self.assertIn('FIR_SOLVE_SESSION_RETRY: licence checkout refused on attempt 1', self.log())
        # The refused group was ended (SIGTERM) before the retry.
        self.assertIn((self.launched[1].pid, signal.SIGTERM), self.signals)

    def test_a_retry_needs_the_refused_session_confirmed_ended(self):
        self.plan()
        os.environ['SLURM_JOB_NUM_NODES'] = '2'
        answers = [[], ['123.3']]
        # Setup ranks gone; the refused session's ranks stay listed on every poll.
        with patch.object(run_job, 'job_steps', lambda job, timeout: answers.pop(0) if len(answers) > 1 else answers[0]):
            self.scripts = [self.setup_script(), self.refused, self.solve_script()]
            self.assert_no_solve('Refused solve-session STAR ranks are still running on another node; the solve session was not retried.', 2)

    def test_checkpoint_0_is_rechecked_before_every_solve_launch(self):
        self.plan()

        def refused_then_replaced(star):
            # Same bytes, same size, a different file: only its identity differs.
            path = self.out / 'checkpoint-0.sim'
            data = path.read_bytes()
            (self.out / 'replacement.sim').write_bytes(data)
            os.replace(self.out / 'replacement.sim', path)
            yield from self.refused(star)
        self.scripts = [self.setup_script(), refused_then_replaced, self.solve_script()]
        self.assert_no_solve('Saved setup state changed after it was verified; the solve session was not started.', 2)

    def test_licence_retries_are_bounded_and_only_a_refusal_that_ended_the_session_is_retried(self):
        self.plan()
        self.scripts = [self.setup_script()] + [self.refused] * run_job.SOLVE_LAUNCH_ATTEMPTS
        self.assertNotEqual(self.run_job(), 0)
        self.assertEqual(len(self.launched), 1 + run_job.SOLVE_LAUNCH_ATTEMPTS)
        self.assertIn('The solve session stopped before its macro started (STAR start-up or loading checkpoint-0.sim).', self.status()['errors'])

        def started_then_refused(star):
            yield 'FIR_SOLVE_SESSION_STARTED'
            yield 'Error: License checkout failed for ccmppower'
            yield 1

        def load_failed(star):
            # Printed by every STAR start on Fir (job 9496616); it is not a checkout refusal.
            yield 'Unable to list features for license file /home/cfdops/.licenses/ansys.lic.'
            yield 'Loading simulation: checkpoint-0.sim'
            yield 'java.lang.OutOfMemoryError: Java heap space'
            yield 1

        def refused_then_out_of_memory(star):
            yield 'FlexNet Licensing error:-15,10'
            yield 'Loading simulation: checkpoint-0.sim'
            yield 'java.lang.OutOfMemoryError: Java heap space'
            yield 1

        def refused_then_killed(star):
            yield 'FlexNet Licensing error:-15,10'
            yield -9

        def refused_then_load_error(star):
            yield 'Error: License checkout failed for ccmppower'
            yield 'Error: unable to read checkpoint-0.sim'
            yield 1

        def refused_then_loading(star):
            yield 'Error: License checkout failed for ccmppower'
            yield 'Loading simulation: checkpoint-0.sim'
            yield 1

        def refused_then_wrapper_sigkill(star):
            yield 'Error: License checkout failed for ccmppower'
            yield 137

        def refused_output_held_open(star):
            # Run with hold_open: STAR exits 1 but its output never reaches EOF.
            yield 'Error: License checkout failed for ccmppower'
            yield 1

        def refused_read_error_refused_again(star):
            # The read error vetoes the retry for good; a later licence line cannot re-enable it.
            yield 'Error: License checkout failed for ccmppower'
            yield 'Error: unable to read checkpoint-0.sim'
            yield 'Error: License checkout failed for ccmppower'
            yield 1

        def refused_then_output_read_failed(star):
            # STAR exited 1, but reading its output failed instead of reaching a clean EOF.
            yield 'Error: License checkout failed for ccmppower'
            star.code = 1
            raise OSError('read failed')

        for label, script, options in [
                ('refusal, read error, refusal again', refused_read_error_refused_again, {}),
                ('refusal then an output read failure', refused_then_output_read_failed, {}),
                ('after the macro started', started_then_refused, {}), ('load failure', load_failed, {}),
                ('refusal then out of memory', refused_then_out_of_memory, {}), ('refusal then a signal', refused_then_killed, {}),
                ('refusal then a checkpoint read error', refused_then_load_error, {}), ('refusal then loading', refused_then_loading, {}),
                ('refusal then exit 137', refused_then_wrapper_sigkill, {}),
                ('refusal with output held open', refused_output_held_open, dict(hold_open=self.released))]:
            with self.subTest(label), patch.object(run_job, 'OUTPUT_DRAIN_SECONDS', 0.3):
                self.reset()
                self.options = {}
                self.scripts = [self.setup_script(), script]

                def popen(argv, launch=self.popen, options=options, **kwargs):
                    self.options = options if len(self.launched) == 1 else {}
                    return launch(argv, **kwargs)
                with patch.object(run_job.subprocess, 'Popen', popen):
                    code, _ = self.bounded()
                self.assertNotEqual(code, 0)
                self.assertEqual(len(self.launched), 2, label)
                self.assertNotIn('FIR_SOLVE_SESSION_RETRY', self.log())
        self.options = {}

    def test_a_slurm_termination_during_setup_prevents_the_solve(self):
        self.plan()

        def terminated(star):
            yield 'MESH_STAGE:solving'
            self.record(star.env['FIR_SESSION_NONCE'])
            self.handlers[signal.SIGTERM](signal.SIGTERM, None)
            yield 'FIR_SOLVE_HANDOFF: file=checkpoint-0.sim'
        self.scripts = [terminated]
        self.assert_no_solve('Job cancelled during the mesh and solve setup session; the solve session was not started.')

    def test_a_termination_between_the_sessions_prevents_the_solve(self):
        self.plan()
        os.environ['SLURM_JOB_NUM_NODES'] = '2'

        def steps(job, timeout):
            self.handlers[signal.SIGTERM](signal.SIGTERM, None)
            return []
        with patch.object(run_job, 'job_steps', steps):
            self.scripts = [self.setup_script(), self.solve_script()]
            self.assert_no_solve('Job cancelled between the setup and solve sessions; the solve session was not started.')

    def test_a_termination_while_the_solve_session_launches_reaches_it_and_is_never_cleared(self):
        self.plan()
        self.scripts = [self.setup_script(), self.solve_script(complete=False), self.solve_script()]

        def cancel_during_solve_popen():
            if len(self.launched) == 1:
                # Delivered while Popen runs: the handler still sees the setup session's (ended) group.
                self.handlers[signal.SIGTERM](signal.SIGTERM, None)
        self.before_popen = cancel_during_solve_popen
        code, _ = self.bounded()
        self.assertNotEqual(code, 0)
        self.assertEqual(len(self.launched), 2, 'no session after a stop')
        solve = self.launched[1]
        self.assertIn((solve.pid, signal.SIGTERM), self.signals, 'the new group is signalled as soon as it exists')
        self.assertEqual(solve.code, -signal.SIGTERM)
        self.assertNotIn('FIR_SOLVE_CHUNK', self.log())
        status = self.status()
        self.assertEqual(status['state'], 'failed')
        self.assertIn('Job cancelled during the solve session; retained latest completed checkpoint.', status['errors'])

    def test_one_walltime_guard_covers_both_sessions(self):
        self.plan()
        with patch.object(run_job, 'star_wall_seconds', return_value=1), patch.object(run_job, 'SESSION_GAP_SECONDS', 2):
            self.scripts = [self.setup_script()]
            self.assertNotEqual(self.run_job(), 0)
        self.assertEqual(len(self.launched), 1, 'no solve session after the shared deadline')
        self.assertIn('Walltime guard reached between the setup and solve sessions; the solve session was not started.', self.status()['errors'])
        # A launch that cannot fit before the deadline is refused.
        self.reset()
        with patch.object(run_job, 'SOLVE_LAUNCH_MIN_SECONDS', 3600):
            self.scripts = [self.setup_script()]
            self.assert_no_solve('Walltime guard reached between the setup and solve sessions; the solve session was not started.')

    def test_waits_between_and_inside_sessions_do_not_overrun_the_deadline(self):
        self.plan()
        wall, grace = 2, 0.5
        overrun = run_job.STOP_KILL_SECONDS
        with patch.object(run_job, 'star_wall_seconds', return_value=wall), patch.object(run_job, 'STOP_KILL_SECONDS', grace), \
                patch.object(run_job, 'OUTPUT_DRAIN_SECONDS', grace), patch.object(run_job, 'UNRESPONSIVE_SECONDS', grace):
            # A setup session that ignores SIGTERM and whose output stays open after SIGKILL ends it.
            def endless(star):
                while True:
                    yield 'MESH_STAGE:meshing:Automated Mesh'
                    time.sleep(0.05)
            self.options = dict(ignore_term=True, hold_open=self.released)
            self.scripts = [endless]
            code, elapsed = self.bounded()
            self.assertNotEqual(code, 0)
            self.assertLess(elapsed, wall + 3 * grace + 2.5, 'bounded by the deadline plus the kill grace and output drain')
            self.assertIn((5000, KILL), self.signals)
            self.assertIn('FIR_SESSION_OUTPUT_OPEN', self.log())
            self.assertIn('Walltime guard reached; retained latest completed checkpoint.', self.status()['errors'])
            # Teardown polling between the sessions stops at the deadline, well before its own 30 s limit.
            self.reset()
            self.options = {}
            self.group_alive = True

            def late_setup(star):
                time.sleep(wall - 0.8)
                yield from self.setup_script()(star)
            with patch.object(run_job, 'TEARDOWN_SECONDS', 30):
                self.scripts = [late_setup]
                code, elapsed = self.bounded()
            self.assertNotEqual(code, 0)
            self.assertLess(elapsed, wall + 2.5)
            self.assertIn('Walltime guard reached while ending the Setup-session STAR processes; the solve session was not started.',
                          self.status()['errors'])
        self.assertEqual(run_job.STOP_KILL_SECONDS, overrun)

    def test_an_abandoned_star_gets_one_kill_budget_across_the_session_and_final_cleanup(self):
        # Every mode: a STAR that survives SIGKILL is abandoned once, not waited for again by the final cleanup.
        self.plan('solve')
        wall, grace, budget = 1, 0.5, 2

        def stuck(star):
            while not self.released.is_set():
                yield 'still running'
                time.sleep(0.05)
        self.options = dict(ignore_term=True, ignore_kill=True)
        with patch.object(run_job, 'star_wall_seconds', return_value=wall), patch.object(run_job, 'STOP_KILL_SECONDS', grace), \
                patch.object(run_job, 'UNRESPONSIVE_SECONDS', budget):
            self.scripts = [stuck]
            code, elapsed = self.bounded()
        self.assertNotEqual(code, 0)
        self.assertIn('FIR_SESSION_UNRESPONSIVE', self.log())
        # deadline + SIGTERM grace + one SIGKILL budget (+ loop granularity); a second stop/kill wait would add 2.5 s.
        self.assertLess(elapsed, wall + grace + budget + 1.2)
        self.assertIn((5000, KILL), self.signals)

    def test_the_launch_threshold_is_rechecked_immediately_before_the_solve_popen(self):
        self.plan()
        original, checked = run_job.check_loaded, []

        def slow_check(*args):
            original(*args)
            checked.append(time.monotonic())
            time.sleep(1.2)  # the re-read crosses the threshold
        with patch.object(run_job, 'star_wall_seconds', return_value=3), patch.object(run_job, 'SOLVE_LAUNCH_MIN_SECONDS', 2), \
                patch.object(run_job, 'check_loaded', slow_check):
            self.scripts = [self.setup_script(), self.solve_script()]
            self.assert_no_solve('Walltime guard reached between the setup and solve sessions; the solve session was not started.')
        self.assertEqual(len(checked), 1, 'the first threshold check passed; the one before Popen refused')

    def test_a_termination_while_the_solve_environment_is_prepared_prevents_the_launch(self):
        self.plan()
        original = run_job.report_environment

        def environment(plan=None):
            env = original(plan)
            if len(self.launched) == 1:
                self.handlers[signal.SIGTERM](signal.SIGTERM, None)
            return env
        with patch.object(run_job, 'report_environment', environment):
            self.scripts = [self.setup_script(), self.solve_script()]
            self.assert_no_solve('Job cancelled between the setup and solve sessions; the solve session was not started.')

    def hooked_log(self, hook):
        """A solver log that runs hook right after the solve-session start announcement is written."""
        class Log:
            def __init__(log, out):
                log.file = (out / 'star.log').open('a', encoding='utf-8')

            def write(log, text):
                log.file.write(text)
                if text.startswith('FIR_SOLVE_SESSION_START:'):
                    hook()

            def flush(log):
                log.file.flush()

            def close(log):
                log.file.close()
        return patch.object(run_job, 'open_solver_log', Log)

    def test_the_start_announcement_is_written_before_the_last_stop_and_time_checks(self):
        self.plan()
        for label, hook, changes, error in [
                ('SIGTERM while the announcement is written', lambda: self.handlers[signal.SIGTERM](signal.SIGTERM, None), {},
                 'Job cancelled between the setup and solve sessions; the solve session was not started.'),
                ('a slow write crosses the threshold', lambda: time.sleep(1.2), dict(wall=3, need=2),
                 'Walltime guard reached between the setup and solve sessions; the solve session was not started.')]:
            with self.subTest(label), self.hooked_log(hook), \
                    patch.object(run_job, 'star_wall_seconds', return_value=changes.get('wall', 3600)), \
                    patch.object(run_job, 'SOLVE_LAUNCH_MIN_SECONDS', changes.get('need', 0)):
                self.reset()
                self.scripts = [self.setup_script(), self.solve_script()]
                self.assertNotEqual(self.run_job(), 0)
                self.assertEqual(len(self.launched), 1, 'no STAR launch after the announcement')
                self.assertIn('FIR_SOLVE_SESSION_START:', self.log())
                self.assertIn(error, self.status()['errors'])

    def test_the_step_manager_leaves_other_node_ranks_unconfirmed(self):
        self.plan()
        os.environ.update(SLURM_JOB_NUM_NODES='2', SLURM_STEPMGR='node105')
        with patch.object(run_job, 'job_steps', lambda job, timeout: []):
            self.scripts = [self.setup_script(), self.solve_script()]
            self.assert_no_solve('Setup-session STAR ranks on other nodes could not be confirmed ended (the Slurm step manager '
                                 'is enabled for this job, so its steps cannot be listed reliably); the solve session was not started.')

    def test_a_descendant_surviving_sigkill_ends_the_process_wait_one_budget_after_the_first_kill(self):
        # The setup PID exited normally, but its group stays: the wait ends at first SIGKILL + 45 s, not the 180 s deadline.
        self.plan()
        self.group_alive = True
        grace, budget = 0.3, 0.5
        with patch.object(run_job, 'TEARDOWN_SECONDS', 10), patch.object(run_job, 'STOP_KILL_SECONDS', grace), \
                patch.object(run_job, 'UNRESPONSIVE_SECONDS', budget):
            self.scripts = [self.setup_script()]
            start = time.monotonic()
            self.assert_no_solve('Setup-session STAR processes did not exit; the solve session was not started.')
            elapsed = time.monotonic() - start
        self.assertLess(elapsed, grace + budget + 1.0, 'bounded by the first SIGKILL + its budget, not the teardown deadline')
        self.assertIn((5000, KILL), self.signals)

    def test_solve_command_replaces_only_the_staged_input(self):
        loaded = self.out / 'checkpoint-0.sim'
        self.assertEqual(run_job.solve_command(self.command, self.work / 'input.sim', loaded)[-1], str(loaded))
        for bad in ([], self.command[:-1], self.command[:-1] + [str(self.work / 'other.sim')]):
            with self.assertRaises(run_job.HandoffError):
                run_job.solve_command(bad, self.work / 'input.sim', loaded)

    def test_a_slurm_termination_in_single_session_modes_records_cancel_error(self):
        for mode, expected in (('solve', 'Job cancelled during the solve; retained latest completed checkpoint.'),
                               ('mesh-only', 'Job cancelled during meshing.')):
            with self.subTest(mode=mode):
                self.reset()
                self.plan(mode=mode)
                def cancelled(star):
                    yield 'MESH_STAGE:solving'
                    self.handlers[signal.SIGTERM](signal.SIGTERM, None)
                self.scripts = [cancelled]
                code = self.run_job()
                self.assertNotEqual(code, 0)
                self.assertIn(expected, self.status()['errors'])

    def test_sigterm_during_multinode_step_poll_aborts_teardown_with_cancel_error(self):
        self.plan()
        os.environ['SLURM_JOB_NUM_NODES'] = '2'
        calls = [0]

        def polling(job, timeout):
            calls[0] += 1
            if calls[0] == 1:
                self.handlers[signal.SIGTERM](signal.SIGTERM, None)
            return ['123.0']

        with patch.object(run_job, 'TEARDOWN_SECONDS', 30), patch.object(run_job, 'STEP_POLL_SECONDS', 10), \
                patch.object(run_job, 'job_steps', polling):
            self.scripts = [self.setup_script(), self.solve_script()]
            code, elapsed = self.bounded()
        self.assertNotEqual(code, 0)
        self.assertEqual(calls[0], 1, 'must stop polling immediately after SIGTERM')
        self.assertLess(elapsed, 2.0, 'must not wait out STEP_POLL_SECONDS or TEARDOWN_SECONDS')
        self.assertEqual(len(self.launched), 1, 'solve session must not launch after SIGTERM')
        self.assertIn('Job cancelled between the setup and solve sessions; '
                      'the solve session was not started.', self.status()['errors'])


if __name__ == '__main__':
    unittest.main()
