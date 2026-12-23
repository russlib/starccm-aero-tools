"""Credential-redacted STAR process, rolling monitoring and bounded termination."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
from secrets import token_hex
import signal
import stat
import subprocess
import sys
import threading
import time
from monitoring import Collector, iteration_header, REPORT_DEFINITIONS, cla_report_record
from resource_usage import ResourceUsage, cpu_binding, cpu_binding_lines, combine_nodes


# Explicit native report identities and units; preserve saved signs/reference
# area. This mapping changes telemetry only, not report or checkpoint cadence.
FORCE_COLUMNS = [dict(column=name, name=name, unit=definition['unit'])
                 for name, definition in REPORT_DEFINITIONS.items()]


def report_environment(plan=None):
    # One declaration drives macro selection, marker parsing and series units.
    # Override any inherited list; arbitrary environment names cannot add reports.
    env = dict(os.environ, FIR_REPORT_ALLOWLIST='\n'.join(REPORT_DEFINITIONS))
    # The Full Car CLA report the desktop inspection found (plan.json cla_report), by its exact saved name; only a
    # validated name from this plan reaches the macro, never an inherited value.
    # A plan without an inspected record ({status: 'discover'}) lets the macro find it by the same rule.
    env.pop('FIR_CLA_REPORT', None)
    env.pop('FIR_CLA_REPORT_DISCOVER', None)
    record = cla_report_record((plan or {}).get('cla_report'))
    if record and record['status'] == 'found':
        env['FIR_CLA_REPORT'] = record['name']
    elif record and record['status'] == 'discover':
        env['FIR_CLA_REPORT_DISCOVER'] = '1'
    return env


HASH_BYTES_PER_SECOND = 150 * 1024**2
MESHED_OUTPUT_FLOOR_BYTES = 32 * 1024**3


def star_wall_seconds(plan, slurm_end_time, now):
    """STAR's stop deadline, leaving time for the post-run guard's hashes.

    The guard hashes the preserved input and the final result. A fresh mesh's
    saved result can far exceed a small unmeshed source, so mesh modes budget at
    least 32 GiB for it. When Slurm reports the actual end time, measure from it
    so time already spent staging the input is not counted twice.
    """
    source = plan['source']['size_bytes']
    output = source if plan['mode'] == 'solve' else max(source, MESHED_OUTPUT_FLOOR_BYTES)
    reserve = 120 + -(-(source + output) // HASH_BYTES_PER_SECOND)
    wall = int(plan['resources']['hours']*3600) - reserve
    try:
        remaining = int(slurm_end_time) - int(now) - reserve
    except (TypeError, ValueError):
        remaining = None
    if remaining is not None and 0 < int(slurm_end_time) - int(now) <= int(plan['resources']['hours']*3600) + 600:
        wall = min(wall, remaining)
    return max(1, wall)


CPU_BINDING_DELAY_SECONDS = 60
CPU_BINDING_ATTEMPTS = 10


def expected_ranks(command):
    """The rank count STAR was asked for (its -np value), or None if absent or invalid."""
    try:
        count = int(command[command.index('-np') + 1])
    except (ValueError, IndexError):
        return None
    return count if count > 0 else None


NODE_BINDING_TIMEOUT_SECONDS = 60


def job_nodes():
    try:
        return max(1, int(os.environ.get('SLURM_JOB_NUM_NODES', '1')))
    except ValueError:
        return 1


def all_nodes_binding(pid, nodes=None, run=subprocess.run):
    """Rank placement on every node of a multi-node job, from one overlapping srun step.

    The other nodes' ranks do not descend from STAR's process here, so each node
    reports its own; a node that does not answer is left out and the rank total
    stays short, so the check samples again.
    """
    nodes = job_nodes() if nodes is None else nodes
    found = {}
    try:
        result = run(['srun', '--overlap', f'--nodes={nodes}', '--ntasks-per-node=1', '--cpus-per-task=1',
                      sys.executable, str(Path(__file__).with_name('resource_usage.py')), '--node-binding'],
                     stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=NODE_BINDING_TIMEOUT_SECONDS)
        output = result.stdout or ''
    except (OSError, subprocess.SubprocessError):
        output = ''
    for line in output.splitlines():
        try:
            node = json.loads(line)
        except ValueError:
            continue
        if (isinstance(node, dict) and isinstance(node.get('host'), str) and isinstance(node.get('rank_cpus'), str)
                and all(type(node.get(key)) is int for key in ('ranks', 'distinct_cores', 'running_cpus'))):
            found[node['host']] = node
    return combine_nodes([found[host] for host in sorted(found)])


def check_cpu_binding(pid, write, expected=None, final=False, sample=None):
    """Log where STAR's ranks run; True once logged or impossible to check.

    Waits until all expected ranks (STAR's -np) have started, or any rank when
    the count is unknown, so a partly launched job is not reported as its
    placement. The final attempt logs whatever it sees and says what was missing.
    Monitoring only: any failure is swallowed so it can never affect the solve.
    """
    try:
        summary = (sample or cpu_binding)(pid)
        ranks = summary['ranks']
        started = ranks >= expected if expected else ranks > 0
        if not started and not final:
            return False
        for line in cpu_binding_lines(summary):
            write(line + '\n')
        if not started:
            wanted = f'of {expected} expected ' if expected else ''
            write(f'CPU_BINDING_INCOMPLETE {ranks} {wanted}STAR ranks found when sampling stopped\n')
    except Exception:
        pass
    return True


class CpuBindingCheck:
    """Resample rank placement every delay seconds until it is logged or attempts run out.

    A sample function (the multi-node srun) runs in a thread so the solver log
    and walltime guard keep running; its lines are written from poll().
    """

    def __init__(self, pid, write, expected, now,
                 delay=CPU_BINDING_DELAY_SECONDS, attempts=CPU_BINDING_ATTEMPTS, sample=None):
        self.pid, self.write, self.expected = pid, write, expected
        self.delay, self.attempts, self.made = delay, attempts, 0
        self.due = now + delay
        self.sample, self.worker, self.result = sample, None, None

    def poll(self, now):
        if self.worker is not None:
            if self.worker.is_alive():
                return
            done, lines = self.result
            self.worker = None
            for line in lines:
                self.write(line)
            self.finish(done, now)
            return
        if self.due is None or now < self.due:
            return
        self.made += 1
        final = self.made >= self.attempts
        if self.sample is None:
            self.finish(check_cpu_binding(self.pid, self.write, self.expected, final), now)
            return

        def work():
            lines = []
            self.result = (check_cpu_binding(self.pid, lines.append, self.expected, final, self.sample), lines)
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def finish(self, done, now):
        self.due = None if done else now + self.delay


def open_solver_log(out):
    """Append to the template's shared inode; never recreate or truncate a log."""
    fd = os.open(out / 'star.log', os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size != 0):
            raise RuntimeError('Expected empty owner-created solver log')
        return os.fdopen(fd, 'a', encoding='utf-8')
    except BaseException:
        os.close(fd)
        raise


# A mesh-solve job runs two STAR sessions in one allocation: "setup" meshes, prepares the solve and saves
# checkpoint-0.sim, then exits; "solve" is a new STAR process that loads that file and iterates. Measured on
# 2 x 192 cores: a fresh session loading a saved full-car mesh iterated 1.3-1.4x faster than the session that
# had generated it (jobs 9008034, 9485867 and 9502709). Every other mode runs one session, unchanged.
SETUP_PHASE, SOLVE_PHASE = 'setup', 'solve'
HANDOFF_NAME = 'solve-handoff.properties'
HANDOFF_STATE = 'checkpoint-0.sim'
FINGERPRINT_BYTES = 16 * 1024**2
SOLVE_SESSION_STARTED = 'FIR_SOLVE_SESSION_STARTED'
SOLVE_HANDOFF = 'FIR_SOLVE_HANDOFF:'
# After SIGTERM a STAR process group gets this long before SIGKILL (the single-session runner's value).
STOP_KILL_SECONDS = 15
# Once STAR has exited its output is read to EOF for at most this long, so a descendant outside the signalled group
# that inherited the pipe cannot hold the runner past the deadline.
OUTPUT_DRAIN_SECONDS = 10
# One budget from the first SIGKILL of a process group, shared by the session loop and the final cleanup: a group still
# present after it is abandoned (and reported), so final validation keeps its reserved time.
UNRESPONSIVE_SECONDS = 45
# Between sessions, one teardown budget (also capped by the job deadline) covers both confirmations: the last session's
# process group (the STAR licence holder) has exited, and on a multi-node job every other Slurm step (other nodes'
# ranks) has ended. Steps that cannot be listed are not confirmed ended. Every query and sleep is capped by what is left.
TEARDOWN_SECONDS = 180
STEP_POLL_SECONDS = 5
STEP_QUERY_SECONDS = 30
SESSION_GAP_SECONDS = 5
# The solve session is launched only with this much time left before the deadline: about twice the measured full-car
# restart (checkpoint-0.sim saved to iteration 1 done, about 2.5 min on job 9502709).
SOLVE_LAUNCH_MIN_SECONDS = 300
# A licence checkout refused just after the setup session released its licence is retried before the macro starts.
SOLVE_LAUNCH_ATTEMPTS = 3
LICENCE_RETRY_SECONDS = 60
# checkpoint-0.sim is saved minutes after the setup session starts; this allows only for clock differences.
FRESHNESS_TOLERANCE_MS = 5000
# Checkout refusals only: every STAR start on Fir prints 'Unable to list features for license file ...', which is not one.
LICENCE_FAILURE = re.compile(r'licen[cs]e\s+check-?\s?out\s+(?:has\s+)?fail|fail\w*\s+to\s+check-?\s?out|flexnet\s+licensing\s+error'
                             r'|unable\s+to\s+check-?\s?out\s+(?:a\s+)?licen[cs]e'
                             r'|licensed\s+number\s+of\s+users\s+already\s+reached|no\s+such\s+feature\s+exists', re.I)
# A later line like these means the session ended for another reason (or got as far as loading), so an earlier
# licence line is not retried: resource or signal failures, start-up failures, and any checkpoint load or read.
OTHER_FAILURE = re.compile(r'out\s*of\s*memory|bad_alloc|segmentation\s+(?:fault|violation)|floating\s+point\s+exception'
                           r'|fatal\s+error|\bkilled\b|core\s+dumped'
                           r'|loading\s+simulation|\b(?:load|loading|read|reading|open|opening)\b.*\b(?:error|fail\w*)'
                           r'|(?:error|fail\w*|unable|cannot|could\s*not)\b.*\b(?:load|read|open)'
                           r'|no\s+such\s+file|corrupt|server\s+(?:failed|did\s+not\s+start|exited\s+abnormally)|failed\s+to\s+start', re.I)
# A wrapper reports a signal as 128 + its number (137 = SIGKILL); only a plain exit below this can be a refusal.
SIGNAL_EXIT_BASE = 128
READ_ERROR = object()


class HandoffError(Exception):
    """The next solve session must not start; the message is the status error."""


def fingerprint(path):
    """SHA-256 of a file's first and last 16 MiB (overlapping when shorter); FirRun.java computes the same.

    A sampled identity check, not a whole-file integrity guarantee: size, device, inode and modification time are
    checked with it, and the final guards hash the saved result in full.
    """
    value = hashlib.sha256()
    with open(path, 'rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        for start, stop in ((0, min(size, FINGERPRINT_BYTES)), (max(0, size - FINGERPRINT_BYTES), size)):
            stream.seek(start)
            remaining = stop - start
            while remaining:
                block = stream.read(min(remaining, 1024 * 1024))
                if not block:
                    raise HandoffError('Saved setup state is shorter than its size; the solve session was not started.')
                value.update(block)
                remaining -= len(block)
    return value.hexdigest()


def read_handoff(path):
    """The setup session's java.util.Properties record; only its plain key=value lines are read here."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
        raise HandoffError('Solve handoff record is missing; the solve session was not started.')
    record = {}
    for line in path.read_text(encoding='latin-1').splitlines():
        if line.startswith(('#', '!')) or '=' not in line:
            continue
        key, value = line.split('=', 1)
        record[key] = value
    return record


def file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def verify_handoff(out, work, plan, job_id, nonce, not_before_ms):
    """checkpoint-0.sim exactly as this setup attempt recorded it, else HandoffError.

    Returns (path, identity, fingerprint) for check_loaded() before each solve launch. The record must carry this
    attempt's nonce and the file must be no older than the attempt, so a record or checkpoint left from an earlier
    attempt in a reused folder is refused.
    """
    try:
        record = read_handoff(work / HANDOFF_NAME)
    except FileNotFoundError:
        raise HandoffError('Solve handoff record is missing; the solve session was not started.') from None
    if (record.get('schema') != '1' or record.get('job.id') != job_id or record.get('plan.id') != plan['id']
            or record.get('input.sha256') != plan['source']['sha256'] or record.get('file') != HANDOFF_STATE):
        raise HandoffError('Solve handoff record belongs to another job or plan; the solve session was not started.')
    if not nonce or record.get('attempt.nonce') != nonce:
        raise HandoffError('Solve handoff record is not from this setup session; the solve session was not started.')
    path = out / HANDOFF_STATE
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise HandoffError('Saved setup state is missing; the solve session was not started.') from None
    modified = record.get('file.modified.ms', '')
    if not re.fullmatch(r'\d{1,16}', modified) or int(modified) < not_before_ms - FRESHNESS_TOLERANCE_MS:
        raise HandoffError('Saved setup state predates this setup session; the solve session was not started.')
    if (not stat.S_ISREG(info.st_mode) or str(info.st_size) != record.get('file.bytes')
            or info.st_mtime_ns // 1_000_000 != int(modified) or fingerprint(path) != record.get('file.fingerprint')):
        raise HandoffError('Saved setup state differs from the file the setup session wrote; the solve session was not started.')
    return path, file_identity(info), record['file.fingerprint']


def check_loaded(path, identity, digest):
    """Before every solve launch, retries included: the verified file, unchanged (identity, mtime, sampled hash)."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise HandoffError('Saved setup state is missing; the solve session was not started.') from None
    if not stat.S_ISREG(info.st_mode) or file_identity(info) != identity or fingerprint(path) != digest:
        raise HandoffError('Saved setup state changed after it was verified; the solve session was not started.')


def solve_command(command, staged, loaded):
    """The setup command with the staged input (its last argument) replaced by the saved setup state."""
    if not command or not command[-1].endswith('.sim') or Path(command[-1]).resolve() != Path(staged).resolve():
        raise HandoffError('Unexpected STAR command; the solve session was not started.')
    return command[:-1] + [str(loaded)]


def squeue_environment(environ=None):
    """The caller's environment without SQUEUE_* or SLURM_* settings (output format, sorting, user, partition, state
    or cluster filters), keeping only SLURM_CONF and SLURM_CONF_SERVER so squeue still finds the cluster configuration."""
    environ = os.environ if environ is None else environ
    return {key: value for key, value in environ.items()
            if not key.startswith(('SQUEUE_', 'SLURM_')) or key in ('SLURM_CONF', 'SLURM_CONF_SERVER')}


def step_manager():
    """True when Slurm's step manager runs this job's steps (SLURM_STEPMGR, read from the job environment, not the
    scrubbed query environment): squeue --steps can then omit a running step, so no reply confirms none are left.
    Not enabled on Fir (SlurmctldParameters without enable_stepmgr, checked Dec 9 2026)."""
    return bool(os.environ.get('SLURM_STEPMGR'))


def job_steps(job_id, run=subprocess.run, timeout=STEP_QUERY_SECONDS):
    """Numbered Slurm steps still running in this job (other nodes' STAR ranks), or None when unknown.

    The answer counts only when it shows this allocation: Fir lists a running job's .batch and .extern steps (Slurm
    26.05, checked Dec 9 2026), so a successful reply without them, or with any line that is not one of this job's
    steps, is unknown (treated as still running), never 'none left'.
    """
    if not re.fullmatch(r'\d+', job_id or '') or timeout <= 0 or step_manager():
        return None
    try:
        result = run(['squeue', '--noheader', '--steps', '--all', f'--jobs={job_id}', '--format=%i'], stdin=subprocess.DEVNULL,
                     capture_output=True, text=True, timeout=timeout, env=squeue_environment())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if result.returncode != 0 or not isinstance(result.stdout, str):
        return None
    lines = result.stdout.split()
    if not all(re.fullmatch(re.escape(job_id) + r'\.(?:\d+|batch|extern)', line) for line in lines):
        return None
    if f'{job_id}.batch' not in lines and f'{job_id}.extern' not in lines:
        return None
    return [step for step in lines if re.fullmatch(re.escape(job_id) + r'\.\d+', step)]


def run(command):
    out = Path(os.environ['FIR_RESULTS'])
    plan = json.loads((Path(__file__).resolve().parent/'plan.json').read_text())
    wall = star_wall_seconds(plan, os.environ.get('SLURM_JOB_END_TIME'), time.time())
    collector = Collector(out, os.environ.get('SLURM_JOB_ID', ''), wall, FORCE_COLUMNS)
    collector.status['mode'] = plan['mode']
    # Half car / full domain from the desktop inspection (absent: undetermined). No STAR query on Fir.
    collector.set_domain(plan.get('simulated_domain'))
    # The live whole-car ClA source: the saved Full Car CLA report (absent from older plans: today's derived trend).
    if 'cla_report' in plan:
        collector.set_cla_report(plan['cla_report'], plan.get('simulated_domain'))
    collector.status['engineering_accepted'] = False
    collector.publish()
    resources = ResourceUsage(out)
    resources.sample()
    secrets = [os.environ[k] for k in ('LM_PROJECT', 'CDLMD_LICENSE_FILE') if os.environ.get(k)]
    if len(secrets) != 2:
        raise SystemExit('Missing existing license environment')
    job_id = os.environ.get('SLURM_JOB_ID', '')
    # One allocation, one walltime guard, one collector and one solver log across both sessions of a mesh-solve job.
    # wall already excludes the final guards' reserve; every wait between sessions is charged to this deadline.
    deadline = time.monotonic()+wall
    # Echoed by the setup macro into its handoff record and checked by both sessions: evidence from this attempt only.
    nonce = token_hex(16)
    # stopping is sticky: once set (signal, walltime, fatal output) nothing clears it and no further session starts.
    # killed is when the current process group first got SIGKILL: one shared budget for abandoning it.
    job = dict(proc=None, stopping=None, terminated=False, log=None, killed=None)

    def group_signal(sig):
        if job['proc'] is None:
            return
        if sig == signal.SIGKILL and job['killed'] is None:
            job['killed'] = time.monotonic()
        try:
            os.killpg(job['proc'].pid, sig)
        except ProcessLookupError:
            pass

    def stop(sig, frame):
        if job['stopping'] is None:
            job['stopping'] = time.monotonic()
        group_signal(signal.SIGTERM)

    def terminate(sig, frame):
        # Slurm or an operator: no further session may start.
        job['terminated'] = True
        stop(sig, frame)

    def note(text):
        if job['log'] is None:
            job['log'] = open_solver_log(out)
        job['log'].write(text)
        job['log'].flush()
        print(text, end='', flush=True)

    def session(argv, phase=None, need=0, announce=None):
        """Run one STAR process until it exits (bounded by the deadline); what it reported, as a dict.

        Not launched (launched False) when a stop was requested or, with need, less than need seconds remain before
        the deadline; both are checked again after the announcement is written, immediately before Popen.
        drained is True only when STAR's output reached a clean EOF; vetoed (sticky) when a start-up or load failure
        line was printed, so no later licence line can make the session a retryable refusal.
        """
        result = dict(code=None, failed=True, launched=False, late=False, drained=False, started=False, licence=False,
                      vetoed=False, mesh_failed=False, handoff=False)
        env = report_environment(plan)
        env.pop('FIR_PHASE', None)
        env.pop('FIR_SESSION_NONCE', None)
        if phase:
            env['FIR_PHASE'], env['FIR_SESSION_NONCE'] = phase, nonce

        def blocked():
            if job['stopping'] is not None:
                return True
            remaining = deadline-time.monotonic()
            result['late'] = bool(need and (remaining <= 0 or remaining < need))
            return result['late']
        if blocked():
            return result
        if announce:
            note(announce)
            # A stop or the deadline can arrive while the announcement is written.
            if blocked():
                return result
        result['failed'], result['launched'] = False, True
        launched = time.monotonic()
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors='replace', start_new_session=True, env=env)
        except OSError:
            raise SystemExit('STAR process could not be started') from None
        job['proc'], job['killed'] = proc, None
        # A stop requested while Popen ran went to the previous group; this group gets it now.
        if job['stopping'] is not None:
            group_signal(signal.SIGTERM)
        lines = queue.Queue(maxsize=256)

        def reader():
            # None marks a clean EOF; READ_ERROR an output read that failed (not drained).
            try:
                for line in proc.stdout:
                    lines.put(line)
            except Exception:
                lines.put(READ_ERROR)
            else:
                lines.put(None)

        threading.Thread(target=reader, daemon=True).start()
        if job['log'] is None:
            job['log'] = open_solver_log(out)
        sample_at = time.monotonic()+5
        eof = walltime = read_failed = False
        exited = header = None
        binding = CpuBindingCheck(proc.pid, note, expected_ranks(argv), time.monotonic(),
                                  sample=all_nodes_binding if job_nodes() > 1 else None)
        while True:
            now = time.monotonic()
            if proc.poll() is not None:
                if eof:
                    result['drained'] = not read_failed
                    break
                exited = now if exited is None else exited
                if now - exited >= OUTPUT_DRAIN_SECONDS:
                    note('FIR_SESSION_OUTPUT_OPEN: STAR exited but its output stayed open; continuing without it\n')
                    break
            if now >= deadline and not walltime:
                walltime = result['failed'] = True
                collector.error('Walltime guard reached; retained latest completed checkpoint.')
                stop(signal.SIGTERM, None)
            if job['stopping'] is not None and proc.poll() is None:
                kill_at = max(job['stopping'], launched)+STOP_KILL_SECONDS
                if now >= kill_at:
                    group_signal(signal.SIGKILL)
                if job['killed'] is not None and now >= job['killed']+UNRESPONSIVE_SECONDS:
                    note('FIR_SESSION_UNRESPONSIVE: STAR did not exit after SIGKILL\n')
                    break
            try:
                line = lines.get(timeout=1)
            except queue.Empty:
                line = ''
            if line is None:
                eof = True
            elif line is READ_ERROR:
                eof = read_failed = True
            elif line:
                for secret in secrets:
                    line = line.replace(secret, '[REDACTED]')
                job['log'].write(line)
                job['log'].flush()
                print(line, end='', flush=True)
                collector.consume(line)
                parsed = iteration_header(line.strip())
                if parsed:
                    header = parsed
                if line.strip() == SOLVE_SESSION_STARTED:
                    result['started'] = True
                elif LICENCE_FAILURE.search(line):
                    result['licence'] = (result['licence'] or not result['started']) and not result['vetoed']
                elif OTHER_FAILURE.search(line):
                    result['licence'], result['vetoed'] = False, True
                if line.startswith('MESH_FAILED'):
                    result['mesh_failed'] = True
                elif line.startswith(SOLVE_HANDOFF):
                    result['handoff'] = True
                if (re.search(r'floating point exception|fatal error', line, re.I) or
                    (header and re.match(r'^\s*\d+\s', line) and re.search(r'\b(?:nan|[+-]?inf(?:inity)?)\b', line, re.I))):
                    result['failed'] = True
                    collector.error('Non-finite iteration output or fatal STAR error; solve stopped.')
                    stop(signal.SIGTERM, None)
                if line.startswith('MESH_STAGE:'):
                    collector.status['stage'] = line.strip().split(':', 1)[1]
            binding.poll(time.monotonic())
            if time.monotonic() >= sample_at:
                resources.sample()
                collector.publish()
                sample_at = time.monotonic()+5
        result['code'] = proc.poll()
        return result

    def released(who, after):
        """Confirm the last session is gone: its process group here (the licence holder) and, on a multi-node job,
        every other Slurm step (other nodes' ranks). One teardown deadline, min(TEARDOWN_SECONDS, job deadline), covers
        both, and every query and sleep is capped by what is left of it. The process-group wait also ends
        UNRESPONSIVE_SECONDS after the group's first SIGKILL. Unknown is not gone; HandoffError."""
        start = time.monotonic()
        until = min(start+TEARDOWN_SECONDS, deadline)
        walltime = deadline <= start+TEARDOWN_SECONDS
        group_signal(signal.SIGTERM)
        while True:
            if job['terminated']:
                group_signal(signal.SIGKILL)
                raise HandoffError(f'Job cancelled between the setup and solve sessions; {after}')
            try:
                os.killpg(job['proc'].pid, 0)
            except ProcessLookupError:
                break
            now = time.monotonic()
            if now-start >= STOP_KILL_SECONDS:
                group_signal(signal.SIGKILL)
            limit = until if job['killed'] is None else min(until, job['killed']+UNRESPONSIVE_SECONDS)
            if now >= limit:
                group_signal(signal.SIGKILL)
                if walltime and limit == until:
                    raise HandoffError(f'Walltime guard reached while ending the {who} STAR processes; {after}')
                raise HandoffError(f'{who} STAR processes did not exit; {after}')
            time.sleep(min(1, limit-now))
        ended, queries = time.monotonic(), 0
        if job_nodes() > 1:
            if job['terminated']:
                raise HandoffError(f'Job cancelled between the setup and solve sessions; {after}')
            if step_manager():
                # Unknown for good: squeue can omit running steps, so waiting cannot confirm them ended.
                raise HandoffError(f'{who} STAR ranks on other nodes could not be confirmed ended (the Slurm step manager '
                                   f'is enabled for this job, so its steps cannot be listed reliably); {after}')
            noted = False
            while True:
                if job['terminated']:
                    raise HandoffError(f'Job cancelled between the setup and solve sessions; {after}')
                steps = job_steps(job_id, timeout=min(STEP_QUERY_SECONDS, until-time.monotonic()))
                if job['terminated']:
                    raise HandoffError(f'Job cancelled between the setup and solve sessions; {after}')
                queries += 1
                if steps == []:
                    break
                if steps is None and not noted:
                    noted = True
                    note('FIR_SESSION_STEPS_UNKNOWN: job steps could not be listed; waiting for confirmation\n')
                now = time.monotonic()
                if now >= until:
                    if walltime:
                        raise HandoffError(f'Walltime guard reached while confirming the {who} STAR ranks on other nodes ended; {after}')
                    if steps is None:
                        raise HandoffError(f'{who} STAR ranks on other nodes could not be confirmed ended '
                                           f'(Slurm job steps could not be listed); {after}')
                    raise HandoffError(f'{who} STAR ranks are still running on another node; {after}')
                sleep_until = min(now + STEP_POLL_SECONDS, until)
                while time.monotonic() < sleep_until and not job['terminated']:
                    time.sleep(min(0.5, max(0, sleep_until - time.monotonic())))
        steps = f'other-node steps confirmed ended after {queries} queries' if queries else 'single node'
        note(f'FIR_SESSION_RELEASED: {who} at {time.strftime("%Y-%m-%dT%H:%M:%S%z")}; process group ended in '
             f'{ended-start:.1f} s; {steps}; teardown {time.monotonic()-start:.1f} s\n')

    def pause(seconds):
        until = min(time.monotonic()+seconds, deadline)
        while time.monotonic() < until and job['stopping'] is None:
            time.sleep(max(0, min(1, until-time.monotonic())))

    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)
    try:
        if plan['mode'] != 'mesh-solve':
            # Staging the input can use up the time a solve needs just to load it.
            last = session(command, need=SOLVE_LAUNCH_MIN_SECONDS if plan['mode'] == 'solve' else 0)
            if last['late']:
                collector.error('Walltime guard: too little time left to start STAR and load the file; the solve was not started.')
            if job['terminated']:
                collector.error('Job cancelled during the solve; retained latest completed checkpoint.'
                                if plan['mode'] == 'solve' else 'Job cancelled during meshing.')
        else:
            work = Path(os.environ['FIR_STAGED_INPUT']).parent
            setup_started_ms = time.time_ns() // 1_000_000
            last = session(command, SETUP_PHASE)
            # The setup session's own evidence: exit 0, no MESH_FAILED, its handoff line, and no stop.
            if not (last['code'] == 0 and not last['failed'] and not last['mesh_failed'] and last['handoff']
                    and job['stopping'] is None and (work/HANDOFF_NAME).is_file() and not (out/'complete.json').exists()):
                collector.error('Job cancelled during the mesh and solve setup session; the solve session was not started.'
                                if job['terminated'] else 'Mesh and solve setup session failed; the solve session was not started.')
                last['failed'] = True
            else:
                try:
                    released('Setup-session', 'the solve session was not started.')
                    loaded, identity, digest = verify_handoff(out, work, plan, job_id, nonce, setup_started_ms)
                    argv = solve_command(command, os.environ['FIR_STAGED_INPUT'], loaded)
                except HandoffError as error:
                    collector.error(str(error))
                    last['failed'] = True
                else:
                    pause(SESSION_GAP_SECONDS)
                    for attempt in range(1, SOLVE_LAUNCH_ATTEMPTS+1):
                        last['failed'] = True
                        if job['stopping'] is not None:
                            if job['terminated']:
                                collector.error('Job cancelled between the setup and solve sessions; the solve session was not started.')
                            break
                        late = 'Walltime guard reached between the setup and solve sessions; the solve session was not started.'
                        remaining = deadline-time.monotonic()
                        if remaining <= 0 or remaining < SOLVE_LAUNCH_MIN_SECONDS:
                            collector.error(late)
                            break
                        try:
                            check_loaded(loaded, identity, digest)
                        except HandoffError as error:
                            collector.error(str(error))
                            break
                        # The stop flag and the launch threshold are checked again immediately before Popen.
                        last = session(argv, SOLVE_PHASE, need=SOLVE_LAUNCH_MIN_SECONDS, announce=(
                            f'FIR_SOLVE_SESSION_START: loading {HANDOFF_STATE} in a new STAR session\n' if attempt == 1 else None))
                        if not last['launched']:
                            if last['late']:
                                collector.error(late)
                            elif job['terminated']:
                                collector.error('Job cancelled between the setup and solve sessions; the solve session was not started.')
                            break
                        # Retried only when a refused checkout is why it ended: before the macro, a confirmed normal exit
                        # (output drained, code 1-127, so no signal or wrapper-reported signal), no later failure, load or
                        # start-up line, and no stop. Recorded errors are kept.
                        if (last['drained'] and last['code'] is not None and 0 < last['code'] < SIGNAL_EXIT_BASE
                                and not last['failed'] and not last['started'] and last['licence'] and not last['vetoed']
                                and job['stopping'] is None and attempt < SOLVE_LAUNCH_ATTEMPTS):
                            collector.warn('The solve session licence checkout was retried.')
                            collector.publish()
                            note(f'FIR_SOLVE_SESSION_RETRY: licence checkout refused on attempt {attempt}; '
                                 f'retrying in {LICENCE_RETRY_SECONDS} s\n')
                            try:
                                released('Refused solve-session', 'the solve session was not retried.')
                            except HandoffError as error:
                                collector.error(str(error))
                                last['failed'] = True
                                break
                            pause(LICENCE_RETRY_SECONDS)
                            continue
                        if job['terminated']:
                            collector.error('Job cancelled during the solve session; retained latest completed checkpoint.')
                        elif not last['started']:
                            collector.error('The solve session stopped before its macro started (STAR start-up or loading checkpoint-0.sim).')
                        break
        code = last['code']
        success = (code == 0 and not last['failed'] and job['stopping'] is None and not job['terminated']
                   and (out/'complete.json').is_file())
        # Source/package/final-save guards run in the shell trap after STAR exits.
        collector.status['state'] = 'validating' if success else 'failed'
        if not success:
            collector.error('Job process failed or final completion evidence is missing.')
        collector.publish()
        return 0 if success else (code if code and code > 0 else 1)
    finally:
        proc = job['proc']
        if proc is not None:
            # A group already sent SIGKILL (abandoned by the session loop or teardown) gets only what is left of its
            # one UNRESPONSIVE_SECONDS budget, so final validation keeps its reserved time.
            if job['killed'] is None:
                group_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=STOP_KILL_SECONDS)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is None:
                group_signal(signal.SIGKILL)
                try:
                    proc.wait(timeout=max(0, job['killed']+UNRESPONSIVE_SECONDS-time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
            group_signal(signal.SIGKILL)
        resources.sample()
        if job['log'] is not None:
            job['log'].close()



if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1:]))
