"""Sample this Slurm job's memory cgroup, including file cache, when exposed.

working_bytes is the cgroup memory minus its active and inactive file page cache (memory.stat), the memory the
kernel cannot reclaim by dropping cached file pages; the runner's guard reads it."""
import json
import os
from pathlib import Path
import re
import time

class ResourceUsage:
    def __init__(self, results):
        self.target = Path(results) / 'monitoring' / 'resources.json'
        self.directory = None
        self.current_name = 'memory.current'
        self.peak_name = 'memory.peak'
        self.sampled_peak = 0
        self.sampled_peak_working = 0
        self.file_keys = ('active_file', 'inactive_file')
        job = os.environ.get('SLURM_JOB_ID', '')
        if not job.isdigit():
            return
        try:
            for line in Path('/proc/self/cgroup').read_text().splitlines():
                _, controllers, relative = line.split(':', 2)
                if controllers and 'memory' not in controllers.split(','):
                    continue
                root = Path('/sys/fs/cgroup/memory' if controllers else '/sys/fs/cgroup')
                parts = Path(relative).parts
                for index, part in enumerate(parts):
                    if re.fullmatch(r'job[_-]' + re.escape(job) + r'(?:\.scope)?', part):
                        candidate = root.joinpath(*parts[1:index+1])
                        current = 'memory.usage_in_bytes' if controllers else 'memory.current'
                        if (candidate / current).is_file():
                            self.directory = candidate
                            self.current_name = current
                            self.peak_name = 'memory.max_usage_in_bytes' if controllers else 'memory.peak'
                            self.file_keys = ('total_active_file', 'total_inactive_file') if controllers else ('active_file', 'inactive_file')
                            return
        except (OSError, ValueError):
            pass

    def file_cache(self):
        """Active plus inactive file pages charged to the cgroup; missing or invalid fields fail the sample."""
        values = {}
        for line in (self.directory / 'memory.stat').read_text().splitlines():
            name, _, value = line.partition(' ')
            if name in self.file_keys:
                values[name] = int(value)
        if set(values) != set(self.file_keys) or any(v < 0 for v in values.values()):
            raise ValueError('Invalid cgroup file cache')
        return sum(values.values())

    def sample(self):
        data = dict(available=False, scope='single-node Slurm job cgroup, including file cache',
                    sampled_at_unix=time.time())
        try:
            if self.directory:
                current = int((self.directory / self.current_name).read_text())
                if current < 0:
                    raise ValueError('Invalid cgroup current memory')
                working = max(0, current - self.file_cache())
                self.sampled_peak = max(self.sampled_peak, current)
                self.sampled_peak_working = max(self.sampled_peak_working, working)
                try:
                    peak = int((self.directory / self.peak_name).read_text())
                    if peak < 0:
                        peak = None
                except (OSError, ValueError):
                    peak = None
                data.update(available=True, current_bytes=current,
                            sampled_peak_bytes=self.sampled_peak, kernel_peak_bytes=peak,
                            working_bytes=working, sampled_peak_working_bytes=self.sampled_peak_working)
            temporary = self.target.with_suffix('.tmp')
            temporary.write_text(json.dumps(data), encoding='utf-8')
            os.replace(temporary, self.target)
        except (OSError, ValueError):
            pass
        return data
