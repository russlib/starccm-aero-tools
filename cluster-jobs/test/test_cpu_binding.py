"""STAR rank CPU-binding self-check against fixture /proc trees (no real processes)."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'templates'))
import resource_usage
from resource_usage import cpu_binding, cpu_binding_lines, format_cpu_list, parse_cpu_list
import run_job

# Job 1816638: the Slurm cpuset on shared node fc30668 and the 16 cores its
# 160 ranks were stacked on (10 per core).
CPUSET = '0-105,116-169'
STACKED = [1, 24, 25, 48, 49, 72, 73, 96, 97, 120, 121, 144, 145, 168, 169, 0]
ROOT = 5000  # run_job's STAR child, leader of its own session


class FakeProc:
    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name)

    def add(self, pid, name, ppid, session, cpu, allowed, stat_extra=''):
        directory = self.path / str(pid)
        directory.mkdir()
        # Fields 7-38 are irrelevant here; field 39 is the CPU last run on.
        (directory / 'stat').write_text(
            f'{pid} ({name}) R {ppid} {session} {session} ' + ' '.join(['0'] * 32) + f' {cpu} 0 0{stat_extra}\n')
        (directory / 'status').write_text(
            f'Name:\t{name}\nPid:\t{pid}\nCpus_allowed:\tffff\nCpus_allowed_list:\t{allowed}\nMems_allowed_list:\t0-7\n')

    def launcher(self):
        """run_job (self), bash starccm+ script, mpirun, and a foreign STAR job."""
        self.add(4000, 'python3', 1, 4000, 0, CPUSET)
        self.add(ROOT, 'starccm+', 4000, ROOT, 2, CPUSET)
        self.add(5001, 'mpirun', ROOT, ROOT, 3, CPUSET)
        self.add(5002, 'java', ROOT, ROOT, 4, CPUSET)
        # Another user's (or job's) STAR rank on the same node is never counted.
        self.add(9000, 'star-ccm+', 1, 9000, 110, '106-115')

    def ranks(self, count, allowed, cpu, start=6000, parent=5001):
        for index in range(count):
            self.add(start + index, 'star-ccm+', parent, ROOT, cpu(index), allowed(index))

    def summary(self):
        return cpu_binding(ROOT, proc=self.path, self_pid=4000)

    def close(self):
        self.temporary.cleanup()


class CpuBinding(unittest.TestCase):
    def setUp(self):
        self.proc = FakeProc()
        self.addCleanup(self.proc.close)
        self.proc.launcher()
        self.cores = sorted(parse_cpu_list(CPUSET))

    def test_cpu_lists_round_trip(self):
        self.assertEqual(len(parse_cpu_list(CPUSET)), 160)
        self.assertEqual(format_cpu_list(parse_cpu_list(CPUSET)), CPUSET)
        self.assertEqual(parse_cpu_list('3'), {3})
        self.assertEqual(format_cpu_list({7, 1, 2, 3, 9}), '1-3,7,9')
        self.assertEqual(parse_cpu_list('\n'), set())

    def test_job_1816638_stacking_is_reported_as_oversubscribed(self):
        self.proc.ranks(160, lambda i: str(STACKED[i % 16]), lambda i: STACKED[i % 16])
        summary = self.proc.summary()
        self.assertEqual(summary, dict(ranks=160, distinct_cores=16, running_cpus=16, cpuset=CPUSET))
        lines = cpu_binding_lines(summary)
        self.assertEqual(lines[0], f'CPU_BINDING ranks=160 distinct_cores=16 cpuset={CPUSET} running_cpus=16')
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith('CPU_BINDING_OVERSUBSCRIBED 160 STAR ranks may run on only 16 cores'))

    def test_one_rank_per_core_inside_the_cpuset_is_correct(self):
        self.proc.ranks(160, lambda i: str(self.cores[i]), lambda i: self.cores[i])
        summary = self.proc.summary()
        self.assertEqual(summary, dict(ranks=160, distinct_cores=160, running_cpus=160, cpuset=CPUSET))
        self.assertEqual(cpu_binding_lines(summary),
                         [f'CPU_BINDING ranks=160 distinct_cores=160 cpuset={CPUSET} running_cpus=160'])

    def test_unbound_ranks_within_the_cgroup_are_correct(self):
        # -cpubind off: every rank may use the whole cpuset; the kernel places them.
        self.proc.ranks(160, lambda i: CPUSET, lambda i: self.cores[(i * 7) % 160])
        summary = self.proc.summary()
        self.assertEqual((summary['ranks'], summary['distinct_cores']), (160, 160))
        self.assertEqual(len(cpu_binding_lines(summary)), 1)

    def test_whole_node_binding_is_correct(self):
        self.proc.ranks(192, lambda i: str(i), lambda i: i)
        summary = self.proc.summary()
        self.assertEqual((summary['ranks'], summary['distinct_cores']), (192, 192))
        self.assertEqual(len(cpu_binding_lines(summary)), 1)

    def test_ranks_are_found_by_descent_or_session_only(self):
        self.proc.ranks(3, lambda i: str(self.cores[i]), lambda i: self.cores[i])
        # A rank reparented to init after its launcher exited stays in STAR's session.
        self.proc.add(7000, 'star-ccm+', 1, ROOT, 50, '50')
        # A descendant that started its own session is still found by ancestry.
        self.proc.add(7001, 'star-ccm+', 5001, 7001, 51, '51')
        # Odd process names cannot confuse the stat parser.
        self.proc.add(7002, 'a) b (c', 5001, ROOT, 52, CPUSET)
        self.assertEqual(self.proc.summary()['ranks'], 5)

    def test_vanished_or_malformed_processes_are_skipped(self):
        self.proc.ranks(2, lambda i: str(self.cores[i]), lambda i: self.cores[i])
        (self.proc.path / '7100').mkdir()  # exited between listing and reading
        self.proc.add(7101, 'star-ccm+', 5001, ROOT, 0, '0')
        (self.proc.path / '7101' / 'stat').write_text('7101 (star-ccm+) R\n')
        (self.proc.path / 'self').mkdir()
        self.assertEqual(self.proc.summary()['ranks'], 2)

    def test_unknown_cpuset_when_own_process_is_unreadable(self):
        self.proc.ranks(1, lambda i: '0', lambda i: 0)
        summary = cpu_binding(ROOT, proc=self.proc.path, self_pid=1)
        self.assertEqual(summary['cpuset'], 'unknown')


class RunJobCheck(unittest.TestCase):
    def check(self, summary=None, error=None, final=False, expected=None):
        written = []
        effect = error if error else None
        with patch.object(run_job, 'cpu_binding', return_value=summary, side_effect=effect):
            done = run_job.check_cpu_binding(ROOT, written.append, expected, final)
        return done, written

    def test_waits_for_ranks_then_logs_once(self):
        empty = dict(ranks=0, distinct_cores=0, running_cpus=0, cpuset=CPUSET)
        self.assertEqual(self.check(empty), (False, []))
        self.assertEqual(self.check(empty, final=True),
                         (True, [f'CPU_BINDING ranks=0 distinct_cores=0 cpuset={CPUSET} running_cpus=0\n',
                                 'CPU_BINDING_INCOMPLETE 0 STAR ranks found when sampling stopped\n']))

    def test_expected_rank_count_comes_from_np(self):
        command = ['starccm+', '-power', '-np', '160', '-mpi', 'openmpi40', '-cpubind', 'off']
        self.assertEqual(run_job.expected_ranks(command), 160)
        for bad in (['starccm+'], ['starccm+', '-np'], ['starccm+', '-np', 'x'], ['starccm+', '-np', '0']):
            with self.subTest(command=bad):
                self.assertIsNone(run_job.expected_ranks(bad))

    def test_partly_started_ranks_are_resampled(self):
        partial = dict(ranks=40, distinct_cores=40, running_cpus=40, cpuset=CPUSET)
        self.assertEqual(self.check(partial, expected=160), (False, []))
        full = dict(ranks=160, distinct_cores=160, running_cpus=160, cpuset=CPUSET)
        self.assertEqual(self.check(full, expected=160),
                         (True, [f'CPU_BINDING ranks=160 distinct_cores=160 cpuset={CPUSET} running_cpus=160\n']))

    def test_final_attempt_logs_what_it_saw_and_the_shortfall(self):
        partial = dict(ranks=40, distinct_cores=16, running_cpus=16, cpuset=CPUSET)
        done, written = self.check(partial, expected=160, final=True)
        self.assertTrue(done)
        self.assertEqual(written[0], f'CPU_BINDING ranks=40 distinct_cores=16 cpuset={CPUSET} running_cpus=16\n')
        self.assertTrue(written[1].startswith('CPU_BINDING_OVERSUBSCRIBED 40 STAR ranks'))
        self.assertEqual(written[2], 'CPU_BINDING_INCOMPLETE 40 of 160 expected STAR ranks found when sampling stopped\n')

    def schedule(self, counts, expected=160, attempts=4):
        """Poll CpuBindingCheck every second; each sample sees the next rank count."""
        samples = iter(counts)

        def summary(pid):
            ranks = next(samples)
            return dict(ranks=ranks, distinct_cores=ranks, running_cpus=ranks, cpuset=CPUSET)
        written, sampled_at = [], []
        check = run_job.CpuBindingCheck(ROOT, written.append, expected, 0, delay=60, attempts=attempts)
        with patch.object(run_job, 'cpu_binding', side_effect=summary):
            for now in range(60 * (attempts + 3)):
                before = check.made
                check.poll(now)
                if check.made != before:
                    sampled_at.append(now)
        return written, sampled_at

    def test_check_resamples_each_minute_until_all_ranks_start(self):
        written, sampled_at = self.schedule([0, 40, 160])
        self.assertEqual(sampled_at, [60, 120, 180])
        self.assertEqual(written, [f'CPU_BINDING ranks=160 distinct_cores=160 cpuset={CPUSET} running_cpus=160\n'])

    def test_check_stops_at_its_attempt_cap_and_reports_the_shortfall(self):
        written, sampled_at = self.schedule([40] * 10, attempts=4)
        self.assertEqual(sampled_at, [60, 120, 180, 240])
        self.assertEqual(written, [f'CPU_BINDING ranks=40 distinct_cores=40 cpuset={CPUSET} running_cpus=40\n',
                                   'CPU_BINDING_INCOMPLETE 40 of 160 expected STAR ranks found when sampling stopped\n'])

    def test_unknown_rank_count_logs_at_the_first_rank(self):
        written, sampled_at = self.schedule([0, 3, 160], expected=None)
        self.assertEqual(sampled_at, [60, 120])
        self.assertEqual(len(written), 1)
        self.assertTrue(written[0].startswith('CPU_BINDING ranks=3 '))

    def test_oversubscription_is_a_warning_line_only(self):
        done, written = self.check(dict(ranks=160, distinct_cores=16, running_cpus=16, cpuset=CPUSET))
        self.assertTrue(done)
        self.assertEqual(len(written), 2)
        self.assertTrue(written[1].startswith('CPU_BINDING_OVERSUBSCRIBED '))
        self.assertTrue(all(line.endswith('\n') for line in written))

    def test_failures_never_reach_the_solve(self):
        for error in (FileNotFoundError('/proc'), PermissionError('denied'), ValueError('bad'), RuntimeError('x')):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(self.check(error=error), (True, []))

    def test_missing_proc_is_treated_as_unavailable(self):
        missing = Path(tempfile.gettempdir()) / 'no-such-proc-for-cpu-binding'
        with self.assertRaises(OSError):
            resource_usage.cpu_binding(ROOT, proc=missing)
        with patch.object(run_job, 'cpu_binding', lambda pid: resource_usage.cpu_binding(pid, proc=missing)):
            written = []
            self.assertTrue(run_job.check_cpu_binding(ROOT, written.append, 160))
            self.assertEqual(written, [])


class MultiNode(unittest.TestCase):
    """A 2-node job: the second node's ranks come from srun, so each node reports its own."""

    def node_proc(self, count, cpu, uid=1000, foreign=0):
        proc = FakeProc()
        self.addCleanup(proc.close)
        proc.add(100, 'python3', 1, 100, 0, '0-191')
        for index in range(count):
            proc.add(200 + index, 'star-ccm+', 150, 150, cpu(index), str(cpu(index)))
        for index in range(foreign):
            proc.add(900 + index, 'star-ccm+', 1, 900, 5, '5')
        for entry in proc.path.iterdir():
            status = entry / 'status'
            owner = 2000 if int(entry.name) >= 900 else uid
            status.write_text(status.read_text() + f'Uid:\t{owner}\t{owner}\t{owner}\t{owner}\n')
        return proc

    def test_node_binding_counts_this_users_ranks_on_the_node(self):
        proc = self.node_proc(192, lambda i: i, foreign=3)
        summary = resource_usage.node_binding(proc.path, uid=1000, host='fc20225')
        self.assertEqual(summary, dict(host='fc20225', ranks=192, distinct_cores=192, running_cpus=192, rank_cpus='0-191'))

    def node(self, host, ranks, cores):
        return dict(host=host, ranks=ranks, distinct_cores=cores, running_cpus=cores, rank_cpus='0-191' if cores == 192 else '0')

    def test_two_whole_nodes_report_384_ranks_and_each_node(self):
        lines = cpu_binding_lines(resource_usage.combine_nodes([self.node('fc20210', 192, 192), self.node('fc20225', 192, 192)]))
        self.assertEqual(lines, [
            'CPU_BINDING ranks=384 distinct_cores=384 cpuset=per-node running_cpus=384 nodes=2',
            'CPU_BINDING_NODE host=fc20210 ranks=192 distinct_cores=192 rank_cpus=0-191 running_cpus=192',
            'CPU_BINDING_NODE host=fc20225 ranks=192 distinct_cores=192 rank_cpus=0-191 running_cpus=192'])

    def test_stacking_on_one_node_is_reported_for_that_node(self):
        lines = cpu_binding_lines(resource_usage.combine_nodes([self.node('fc20210', 192, 192), self.node('fc20225', 192, 1)]))
        self.assertEqual(len(lines), 4)
        self.assertTrue(lines[3].startswith('CPU_BINDING_OVERSUBSCRIBED 192 STAR ranks on fc20225 may run on only 1 cores'))

    def fake_srun(self, stdout='', error=None):
        calls = []

        def run(command, **options):
            calls.append((command, options))
            if error:
                raise error
            return SimpleNamespace(stdout=stdout, returncode=0)
        return run, calls

    def test_all_nodes_binding_runs_one_overlapping_srun_step(self):
        out = '\n'.join(json.dumps(self.node(host, 192, 192)) for host in ('fc20225', 'fc20210')) + '\nnoise\n'
        run, calls = self.fake_srun(out)
        summary = run_job.all_nodes_binding(ROOT, nodes=2, run=run)
        self.assertEqual((summary['ranks'], summary['distinct_cores'], [n['host'] for n in summary['nodes']]), (384, 384, ['fc20210', 'fc20225']))
        command, options = calls[0]
        self.assertEqual(command[:5], ['srun', '--overlap', '--nodes=2', '--ntasks-per-node=1', '--cpus-per-task=1'])
        self.assertEqual(command[-2:], [str(Path(run_job.__file__).with_name('resource_usage.py')), '--node-binding'])
        self.assertEqual(options['timeout'], run_job.NODE_BINDING_TIMEOUT_SECONDS)

    def test_missing_nodes_or_srun_failures_leave_the_total_short_so_it_samples_again(self):
        run, _ = self.fake_srun(json.dumps(self.node('fc20210', 192, 192)) + '\n{"host": "fc20225", "ranks": "x"}\n')
        self.assertEqual(run_job.all_nodes_binding(ROOT, nodes=2, run=run)['ranks'], 192)
        for error in (FileNotFoundError('srun'), subprocess.TimeoutExpired('srun', 60)):
            run, _ = self.fake_srun(error=error)
            self.assertEqual(run_job.all_nodes_binding(ROOT, nodes=2, run=run), dict(ranks=0, distinct_cores=0, running_cpus=0, cpuset='per-node', nodes=[]))

    def test_threaded_check_waits_for_all_384_ranks_and_logs_from_poll(self):
        samples = iter([[self.node('fc20210', 192, 192)], [self.node('fc20210', 192, 192), self.node('fc20225', 192, 192)]])
        sample = lambda pid: resource_usage.combine_nodes(next(samples))
        written = []
        check = run_job.CpuBindingCheck(ROOT, written.append, 384, 0, delay=60, attempts=4, sample=sample)
        for now in (60, 61, 62, 130, 200, 201, 202):
            check.poll(now)
            if check.worker:
                check.worker.join()
        self.assertEqual(check.made, 2)
        self.assertIsNone(check.due)
        self.assertEqual(written[0], 'CPU_BINDING ranks=384 distinct_cores=384 cpuset=per-node running_cpus=384 nodes=2\n')
        self.assertEqual(len(written), 3)

    def test_job_nodes_reads_slurm(self):
        for value, expected in (('2', 2), ('1', 1), ('', 1), ('x', 1), ('0', 1)):
            with patch.dict(run_job.os.environ, {'SLURM_JOB_NUM_NODES': value}):
                self.assertEqual(run_job.job_nodes(), expected)


if __name__ == '__main__':
    unittest.main()
