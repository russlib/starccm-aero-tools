"""Bounded STAR runner, redacted output and existing 5-second cgroup sampler."""
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time
from resource_usage import ResourceUsage


MEMORY_CUTOFF = 650 * 1024**3
MIN_ALLOCATION = 725 * 1024**3


def memory_exceeded(data):
    # Losing the monitor is a reason to stop, not permission to continue blind.
    return (not data.get('available') or data['current_bytes'] >= MEMORY_CUTOFF
            or (data.get('kernel_peak_bytes') or 0) >= MEMORY_CUTOFF)


def check_headroom(data):
    if memory_exceeded(data) or data.get('limit_bytes', 0) < MIN_ALLOCATION:
        raise SystemExit('Cgroup memory monitor/allocation headroom unavailable')
    available = None
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            available = int(line.split()[1]) * 1024
    if available is None or available < MEMORY_CUTOFF:
        raise SystemExit('At least 650 GiB host MemAvailable required before STAR starts')


def run(command):
    if not os.environ.get('LM_PROJECT') or not os.environ.get('CDLMD_LICENSE_FILE'):
        raise SystemExit('Missing existing license environment')
    output = Path(os.environ['AERO_RENDER_OUTPUT'])
    (output / 'monitoring').mkdir(exist_ok=True)
    resources = ResourceUsage(output)
    check_headroom(resources.sample())
    secrets = [os.environ[k] for k in ('LM_PROJECT', 'CDLMD_LICENSE_FILE') if os.environ.get(k)]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors='replace', start_new_session=True)
    except OSError:
        raise SystemExit('STAR process could not be started') from None
    stopping = None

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
    sample_at = time.monotonic() + 5
    deadline = time.monotonic() + 2400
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
                if memory_exceeded(resources.sample()):
                    stop(signal.SIGTERM, None)
                sample_at = time.monotonic() + 5
        code = proc.wait()
        return (128 - code if code < 0 else code) if stopping is None else 143
    finally:
        # Clean remaining members even if the MPI/client leader already exited.
        group_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            group_signal(signal.SIGKILL)
            proc.wait()
        group_signal(signal.SIGKILL)
        if memory_exceeded(resources.sample()):
            raise SystemExit(137)


if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1:]))
