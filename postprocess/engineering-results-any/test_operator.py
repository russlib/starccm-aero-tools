"""Small local fixtures and mocked schedulers only; never opens SSH or STAR."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import engineering_operator as local
import remote_operator as remote
import target_config as config


def target(j='65441349', day='20261017'):
    return dict(job_id=j, date=day, result_path=None, expected_size=None,
                expected_sha256=None, names={}, expected_iteration=2000, expected_cells=254574767)


class TargetTests(unittest.TestCase):
    def test_star_core_binding_is_off_inside_a_partial_node_cpuset(self):
        # STAR's own binding stacked ranks inside a partial-node cpuset (job 1816638).
        shell = (Path(__file__).resolve().parent / 'job.sh').read_text()
        select = ('cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"\n'
                  'cpus_online="$(getconf _NPROCESSORS_ONLN)"\nstar_cpubind=bandwidth\n'
                  'if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi\n')
        launch = shell.index('run_render.py" starccm+')
        self.assertEqual(shell.count(select), 1)
        self.assertLess(shell.index(select), launch)
        self.assertEqual(shell.count('-cpubind'), 1)
        self.assertIn(' -np "$RANKS" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile ', shell[launch:])

    def test_source_account_paths_are_explicit_and_legacy_paths_stay_exact(self):
        for user in ('cfdreader', 'cfdops'):
            t = dict(target(), fir_user=user, result_path='/scratch/'+user+'/aero/car/results/65441349/result.sim')
            config.validate(t)
            self.assertEqual(config.run_dir(t), '/scratch/'+user+'/aero/engineering-results-65441349-20261017')
            with self.assertRaises(ValueError):
                config.validate(dict(t, fir_user='cfdops' if user == 'cfdreader' else 'cfdreader'))
        with self.assertRaises(ValueError):
            config.validate(dict(target(), fir_user='root'))
        self.assertEqual(config.run_dir(target()), '/scratch/cfdreader/aero/engineering-results-65441349-20261017')

    def test_invalid_parameters(self):
        cases = [('job_id', v) for v in ('0', '-1', '1;ssh', 12, '1'*19)]
        cases += [('date', '20260230'), ('date', '2026-10-17'), ('expected_size', 0),
                  ('expected_size', True), ('expected_sha256', '87aaec06'),
                  ('expected_sha256', 'X'*64), ('expected_iteration', -1),
                  ('names', {'bad':'name'}), ('names', {'ground':'bad\nname'}),
                  ('result_path', '/scratch/cfdreader/aero/run/results/65483259/result.sim'),
                  ('result_path', '/scratch/cfdreader/aero/../run/results/65441349/result.sim'),
                  ('result_path', '/tmp/results/65441349/result.sim')]
        for key, value in cases:
            with self.subTest(key=key, value=value), self.assertRaises((ValueError, TypeError)):
                config.validate(dict(target(), **{key:value}))

    def test_pending_plan_offline_and_exclusive_for_all_six_targets(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(local.subprocess, 'run') as process:
            state = Path(temp)
            for j in ('65441349','65483259','65484568','65486554','65487762','65489894'):
                plan = local.prepare(target(j), state)
                self.assertEqual(plan['state'], 'pending-remote-completion-and-result-check')
                self.assertIn(j, plan['run_dir'])
                self.assertIn('--job-name=engineering-'+j, (state/j/'job.sh').read_text())
                self.assertEqual(tuple(row['name'] for row in plan['files']), config.NAMES)
                with self.assertRaises(FileExistsError):
                    local.prepare(target(j, '20261018'), state)
            process.assert_not_called()

    def test_resolved_requires_path_and_size(self):
        with self.assertRaisesRegex(ValueError, 'path and size'):
            config.validate(target(), resolved=True)


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.enterContext(patch.object(remote, 'ROOT', str(self.root)))
        self.enterContext(patch.object(remote, 'run_dir', side_effect=lambda t: str(self.root/('engineering-'+t['job_id']+'-'+t['date']))))
        self.enterContext(patch.object(remote.os, 'umask'))
        self.login = self.enterContext(patch.object(remote, 'login_user', return_value='cfdreader'))
        self.completed = self.enterContext(patch.object(remote, 'completed_target', side_effect=lambda t: dict(t,
            result_path='/scratch/cfdreader/aero/synthetic/results/'+t['job_id']+'/result.sim', expected_size=123)))
        self.process = self.enterContext(patch.object(remote.subprocess, 'run', return_value=subprocess.CompletedProcess([],0,'12345;cluster\n','')))
        self.requests = {}

    def test_source_login_mismatch_rejected_before_scheduler_or_writes(self):
        with self.assertRaisesRegex(ValueError, 'login differs'):
            remote.execute(self.request(dict(target(), fir_user='cfdops')))
        self.process.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def request(self, t=None):
        t = t or target()
        rows=[]
        for name in config.NAMES:
            body=(json.dumps(t) if name=='target.json' else 'synthetic '+name).encode()
            rows.append(dict(name=name,bytes=len(body),sha256=hashlib.sha256(body).hexdigest(),base64=base64.b64encode(body).decode()))
        entries=[{k:r[k] for k in ('name','bytes','sha256')} for r in rows]
        return dict(operation='submit',target=t,digest=config.digest(entries),files=rows)

    def test_success_is_exclusive_including_across_dates(self):
        r=self.request(); answer=remote.execute(r)
        self.assertEqual(answer['receipt']['job_id'],'12345')
        self.assertNotEqual(answer['inspection']['digest'],r['digest'])  # resolved target now included
        for retry in (r,self.request(target(day='20261018'))):
            with self.assertRaises(FileExistsError):remote.execute(retry)
        self.assertEqual(self.process.call_count,1)
        self.assertEqual(self.completed.call_count,1)

    def test_two_targets_have_separate_journals_packages_and_receipts(self):
        first=self.request(); second=self.request(target('65483259'))
        self.process.side_effect=[subprocess.CompletedProcess([],0,'12345\n',''),subprocess.CompletedProcess([],0,'12346\n','')]
        remote.execute(first);remote.execute(second)
        for r,extraction in ((first,'12345'),(second,'12346')):
            j=r['target']['job_id'];run=Path(remote.run_dir(r['target']))
            intent=json.loads((self.root/'engineering-results-intents'/(j+'.json')).read_text())
            self.assertEqual(intent['run_dir'],str(run))
            self.assertEqual(json.loads((run/'submit-receipt.json').read_text())['job_id'],extraction)

    def test_uncertain_submit_keeps_intent_and_recovery_never_resubmits(self):
        r=self.request();self.process.side_effect=subprocess.TimeoutExpired('sbatch',45)
        with self.assertRaises(subprocess.TimeoutExpired):remote.execute(r)
        with self.assertRaises(FileExistsError):remote.execute(r)
        self.assertEqual(self.process.call_count,1)
        run=Path(remote.run_dir(r['target']))
        self.process.side_effect=None
        self.process.return_value=subprocess.CompletedProcess([],0,'54321|engineering-65441349|'+str(run)+'\n','')
        r['operation']='recover';answer=remote.execute(r)
        self.assertTrue(answer['receipt']['recovered'])
        self.assertEqual(answer['receipt']['job_id'],'54321')
        self.assertEqual(self.process.call_args.args[0][0],'sacct')
        remote.execute(r)
        self.assertEqual(self.process.call_count,2)

    def test_recover_requires_exactly_one_name_directory_and_target(self):
        r=self.request();self.process.return_value=subprocess.CompletedProcess([],1,'','')
        with self.assertRaises(RuntimeError):remote.execute(r)
        r['operation']='recover';run=Path(remote.run_dir(r['target']))
        for stdout in ('',f'123|other-name|{run}\n',f'123|engineering-65441349|elsewhere\n',
                       f'123|engineering-65441349|{run}\n456|engineering-65441349|{run}\n'):
            self.process.return_value=subprocess.CompletedProcess([],0,stdout,'')
            with self.assertRaisesRegex(AssertionError,'zero or multiple'):remote.execute(r)
        self.assertFalse((run/'submit-receipt.json').exists())

    def test_corrupt_stage_leaves_no_intent_and_never_submits(self):
        r=self.request();r['files'][0]['base64']=base64.b64encode(b'changed').decode()
        with self.assertRaises(AssertionError):remote.execute(r)
        self.process.assert_not_called();self.completed.assert_not_called()
        self.assertFalse(Path(remote.run_dir(r['target'])).exists())

    def test_completed_check_fails_before_staging_and_submit(self):
        self.completed.side_effect=ValueError('Target job must be exactly COMPLETED')
        r=self.request()
        with self.assertRaisesRegex(ValueError,'COMPLETED'):remote.execute(r)
        self.assertFalse(Path(remote.run_dir(r['target'])).exists())
        self.process.assert_not_called()

    def test_status_fetch_and_mutated_package_guard(self):
        r=self.request();remote.execute(r);run=Path(remote.run_dir(r['target']))
        self.process.return_value=subprocess.CompletedProcess([],0,'COMPLETED\n','')
        r['operation']='status';self.assertFalse(remote.execute(r)['complete'])
        folder=run/'extraction-12345';folder.mkdir();(folder/'job-complete').write_text('synthetic')
        r.update(operation='fetch',artifact='job-complete')
        self.assertEqual(base64.b64decode(remote.execute(r)['base64']),b'synthetic')
        r['artifact']='result.sim'
        with self.assertRaises(AssertionError):remote.execute(r)
        p=run/'job.sh';p.chmod(0o600);p.write_text('changed')
        r['operation']='status'
        with self.assertRaises(AssertionError):remote.execute(r)


class CompletionTests(unittest.TestCase):
    def check(self, stdout, result_path=None, size=None):
        t=dict(target(),result_path=result_path,expected_size=size)
        with patch.object(remote.subprocess,'run',return_value=subprocess.CompletedProcess([],0,stdout,'')) as process:
            source=Mock();source.is_symlink.return_value=False;source.resolve.return_value=source
            source.stat.return_value=Mock(st_mode=0o100600,st_size=123)
            with patch.object(remote,'Path',return_value=source):
                answer=remote.completed_target(t)
            self.assertEqual(process.call_args.args[0][:6],['sacct','-j','65441349','-X','-n','--parsable2'])
            return answer

    def test_scheduler_completion_and_path_resolution(self):
        answer=self.check('65441349|COMPLETED|/scratch/cfdreader/aero/run|\n')
        self.assertEqual(answer['result_path'],'/scratch/cfdreader/aero/run/results/65441349/result.sim')
        self.assertEqual(answer['expected_size'],123)

    def test_pending_failed_missing_ambiguous_and_wrong_pin_rejected(self):
        for state in ('RUNNING','FAILED','CANCELLED','COMPLETED+'):
            with self.subTest(state=state),self.assertRaisesRegex(ValueError,'COMPLETED'):
                self.check('65441349|'+state+'|/scratch/cfdreader/aero/run|\n')
        with self.assertRaisesRegex(ValueError,'COMPLETED'):self.check('')
        with self.assertRaisesRegex(ValueError,'size'):self.check('65441349|COMPLETED|/scratch/cfdreader/aero/run|\n',size=124)
        with self.assertRaisesRegex(ValueError,'Pinned result path'):
            self.check('65441349|COMPLETED|/scratch/cfdreader/aero/run|\n',result_path='/scratch/cfdreader/aero/other/results/65441349/result.sim')


class LocalJournalTests(unittest.TestCase):
    def test_route_failures_leave_no_intent_and_each_account_uses_its_own_connection(self):
        for available in (False, True):
            with tempfile.TemporaryDirectory() as temp:
                state=Path(temp)
                local.prepare(dict(target(), fir_user='cfdops'),state)
                (state/'.ssh').mkdir()
                if available:
                    (state/'.ssh/cluster-cfdops').touch()
                with patch.object(local.Path,'home',return_value=state), patch.object(local.subprocess,'run',side_effect=subprocess.TimeoutExpired('mock',100)) as process:
                    with self.assertRaises(subprocess.TimeoutExpired if available else local.RouteUnavailable):
                        local.request('submit',state/'65441349')
                    self.assertEqual((state/'65441349/local-submit-intent.json').exists(),available)
                    if available:
                        argv=process.call_args.args[0]
                        self.assertEqual(argv[-3:],['cfdops@login.cluster.example','python3','-'])
                        self.assertEqual(argv[argv.index('-S')+1],str(state/'.ssh/cluster-cfdops'))
                    else:
                        process.assert_not_called()

    def test_uncertain_transport_is_never_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            state=Path(temp);local.prepare(target(),state)
            with patch.object(local, 'submission_route', return_value=local.ssh_route('cfdreader')), patch.object(local.subprocess,'run',side_effect=subprocess.TimeoutExpired('mock SSH',100)) as process:
                with self.assertRaises(subprocess.TimeoutExpired):local.request('submit',state/'65441349')
                with self.assertRaises(FileExistsError):local.request('submit',state/'65441349')
                self.assertEqual(process.call_count,1)

    def test_optimized_guards_fail_closed(self):
        for name in ('remote_operator.py','qualify_snapshot.py'):
            script='import runpy,sys;from pathlib import Path;sys.path.insert(0,str(Path(sys.argv[1]).parent));runpy.run_path(sys.argv[1])'
            p=subprocess.run([sys.executable,'-O','-c',script,str(Path(__file__).with_name(name))],capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            self.assertIn('Optimized Python is unsupported',p.stderr)


if __name__=='__main__':unittest.main()
