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

MEMORY_LIMIT_BYTES = 650 * 1024**3
SAMPLE_SECONDS = 5


def memory_exceeded(sample):
    """Job cgroup includes MPI/client descendants and cached memory; no RSS sum."""
    return sample.get('available') is True and any(
        type(sample.get(key)) is int and sample[key] >= MEMORY_LIMIT_BYTES
        for key in ('current_bytes', 'kernel_peak_bytes', 'sampled_peak_bytes'))


def run(command):
    if not os.environ.get('LM_PROJECT') or not os.environ.get('CDLMD_LICENSE_FILE'):
        raise SystemExit('Missing existing license environment')
    output = Path(os.environ['AERO_RENDER_OUTPUT'])
    (output / 'monitoring').mkdir(exist_ok=True)
    resources = ResourceUsage(output)
    def check_resources(sample):
        exceeded = memory_exceeded(sample)
        record = dict(available=sample.get('available') is True, limit_bytes=MEMORY_LIMIT_BYTES,
                      scope='single-node Slurm job cgroup, including file cache',
                      status='limit_reached' if exceeded else 'within_limit' if sample.get('available') is True else 'unavailable',
                      current_bytes=sample.get('current_bytes') if sample.get('available') is True else None)
        (output / 'monitoring' / 'resource-guard.json').write_text(json.dumps(record)+'\n')
        return exceeded
    first_sample = resources.sample()
    if check_resources(first_sample):
        raise SystemExit('650 GiB total job cgroup memory guard reached before child start')
    if first_sample.get('available') is not True:
        raise SystemExit('Required cgroup guard unavailable')
    secrets = [os.environ[k] for k in ('LM_PROJECT', 'CDLMD_LICENSE_FILE') if os.environ.get(k)]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors='replace', start_new_session=True)
    except OSError:
        raise SystemExit('STAR process could not be started') from None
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
    deadline = time.monotonic() + int(os.environ['AERO_STAR_DEADLINE_S'])
    eof = False
    try:
        while not (eof and proc.poll() is not None):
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
