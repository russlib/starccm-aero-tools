"""Sample this Slurm job's memory cgroup, including file cache, when exposed."""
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
                            return
        except (OSError, ValueError):
            pass

    def sample(self):
        data = dict(available=False, scope='single-node Slurm job cgroup, including file cache',
                    sampled_at_unix=time.time())
        try:
            if self.directory:
                current = int((self.directory / self.current_name).read_text())
                self.sampled_peak = max(self.sampled_peak, current)
                try:
                    peak = int((self.directory / self.peak_name).read_text())
                except OSError:
                    peak = None
                limit_name = 'memory.limit_in_bytes' if self.current_name == 'memory.usage_in_bytes' else 'memory.max'
                limit = int((self.directory / limit_name).read_text())
                data.update(available=True, current_bytes=current, limit_bytes=limit,
                            sampled_peak_bytes=self.sampled_peak, kernel_peak_bytes=peak)
            temporary = self.target.with_suffix('.tmp')
            temporary.write_text(json.dumps(data), encoding='utf-8')
            os.replace(temporary, self.target)
        except (OSError, ValueError):
            pass

        return data
