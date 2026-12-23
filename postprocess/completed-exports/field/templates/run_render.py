"""Bounded STAR runner, redacted output and existing 5-second cgroup sampler."""
import os
import json
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time
from resource_usage import ResourceUsage

MEMORY_LIMIT_BYTES = @@MEMORY_GUARD_GIB@@ * 1024**3
SAMPLE_SECONDS = 5
FIRST_FRAME_SECONDS = 720


def telemetry_available(sample):
    return (sample.get("available") is True and
            type(sample.get("current_bytes")) is int and sample["current_bytes"] >= 0 and
            type(sample.get("sampled_peak_bytes")) is int and sample["sampled_peak_bytes"] >= sample["current_bytes"] and
            type(sample.get("working_bytes")) is int and 0 <= sample["working_bytes"] <= sample["current_bytes"] and
            type(sample.get("sampled_peak_working_bytes")) is int and sample["sampled_peak_working_bytes"] >= sample["working_bytes"])


def memory_exceeded(sample):
    """Job cgroup memory other than its file page cache, including MPI/client descendants; no RSS sum.

    The cgroup total also counts the cached copy of the staged .sim (about 72 GB for UC27), which the kernel
    reclaims under pressure. A guard on that total stops a right-sized job whose total settles at its limit
    while its non-file memory is far below it, so the guard reads non-file memory only.
    """
    return sample.get('available') is True and any(
        type(sample.get(key)) is int and sample[key] >= MEMORY_LIMIT_BYTES
        for key in ('working_bytes', 'sampled_peak_working_bytes'))


def runner_deadline():
    """Leave 150 seconds for termination and post-STAR source/copy verification."""
    now = time.monotonic()
    end = os.environ.get('SLURM_JOB_END_TIME')
    return now + (int(end) - time.time() - 150 if end is not None else @@RUNNER_DEADLINE@@)


def run(command):
    if not os.environ.get('LM_PROJECT') or not os.environ.get('CDLMD_LICENSE_FILE'):
        raise SystemExit('Missing existing license environment')
    output = Path(os.environ['AERO_RENDER_OUTPUT'])
    (output / 'monitoring').mkdir(exist_ok=True)
    resources = ResourceUsage(output)
    def check_resources(sample):
        available = telemetry_available(sample)
        exceeded = memory_exceeded(sample)
        record = dict(available=available, limit_bytes=MEMORY_LIMIT_BYTES,
                      scope='single-node Slurm job cgroup, including file cache',
                      guarded='working_bytes: cgroup memory minus its active and inactive file page cache',
                      status='unavailable' if not available else 'limit_reached' if exceeded else 'within_limit',
                      current_bytes=sample.get('current_bytes') if available else None,
                      working_bytes=sample.get('working_bytes') if available else None)
        (output / 'monitoring' / 'resource-guard.json').write_text(json.dumps(record)+'\n')
        return not available or exceeded
    first_sample = resources.sample()
    if check_resources(first_sample):
        raise SystemExit('Required cgroup memory telemetry unavailable or memory guard reached before child start')
    deadline = runner_deadline()
    if deadline <= time.monotonic():
        raise SystemExit('Insufficient allocation time for STAR and final verification')
    secrets = [os.environ[k] for k in ('LM_PROJECT', 'CDLMD_LICENSE_FILE') if os.environ.get(k)]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors='replace', start_new_session=True)
    except OSError:
        raise SystemExit('STAR process could not be started') from None
    # 720 s at the right-sized 64 CPUs bills the same as the earlier 360 s at 128 CPUs, and allows the load to the
    # first frame twice as long on half the CPUs.
    first_frame_deadline = time.monotonic() + FIRST_FRAME_SECONDS if os.environ.get('AERO_AUTO_ACCEPT') == '1' else float('inf')
    stopping = None
    memory_stopped = False

    def group_signal(sig):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass

    def stop(sig, frame):
        nonlocal stopping
        if stopping is None:
            stopping = time.monotonic()
        group_signal(signal.SIGTERM)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    lines = queue.Queue(maxsize=128)

    def reader():
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    sample_at = time.monotonic() + SAMPLE_SECONDS
    eof = False
    try:
        while not (eof and proc.poll() is not None):
            if time.monotonic() >= first_frame_deadline and not (output / 'first-frame-accepted').is_file():
                stop(signal.SIGTERM, None)
            if time.monotonic() >= deadline:
                stop(signal.SIGTERM, None)
            if stopping is not None and time.monotonic() - stopping >= 15:
                group_signal(signal.SIGKILL)
            try:
                line = lines.get(timeout=1)
                if line is None:
                    eof = True
                elif line:
                    for secret in secrets:
                        line = line.replace(secret, '[REDACTED]')
                    print(line, end='', flush=True)
            except queue.Empty:
                pass
            if time.monotonic() >= sample_at:
                if check_resources(resources.sample()):
                    memory_stopped = True
                    stop(signal.SIGTERM, None)
                sample_at = time.monotonic() + SAMPLE_SECONDS
        code = proc.wait()
        return 137 if memory_stopped else (128 - code if code < 0 else code) if stopping is None else 143
    finally:
        # Clean remaining members even if the MPI/client leader already exited.
        group_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            group_signal(signal.SIGKILL)
            proc.wait()
        group_signal(signal.SIGKILL)
        if check_resources(resources.sample()):
            raise SystemExit(137)


if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1:]))
