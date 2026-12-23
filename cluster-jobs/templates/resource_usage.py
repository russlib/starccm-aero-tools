"""Sample this Slurm job's memory cgroup, including file cache, when exposed."""
import json
import os
from pathlib import Path
import re
import socket
import sys
import time

# The sampler runs on the first node only; a multi-node job's other nodes are not in this cgroup.
SCOPE = ('single-node Slurm job cgroup, including file cache'
         if os.environ.get('SLURM_JOB_NUM_NODES', '1') in ('', '1') else
         'first node of a multi-node Slurm job cgroup, including file cache')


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
        data = dict(available=False, scope=SCOPE, sampled_at_unix=time.time())
        try:
            if self.directory:
                current = int((self.directory / self.current_name).read_text())
                self.sampled_peak = max(self.sampled_peak, current)
                try:
                    peak = int((self.directory / self.peak_name).read_text())
                except OSError:
                    peak = None
                data.update(available=True, current_bytes=current,
                            sampled_peak_bytes=self.sampled_peak, kernel_peak_bytes=peak)
            temporary = self.target.with_suffix('.tmp')
            temporary.write_text(json.dumps(data), encoding='utf-8')
            os.replace(temporary, self.target)
        except (OSError, ValueError):
            pass


# STAR server ranks report this process name. A partial Fir node's Slurm cpuset
# once left 160 of them bound to 16 cores (job 1816638), so the solve path
# checks binding once after start-up; the result is a log warning, never a stop.
STAR_RANK_NAME = 'star-ccm+'


def parse_cpu_list(text):
    """Return the CPU numbers in a kernel list such as '0-105,116-169'."""
    cpus = set()
    for part in text.strip().split(','):
        if not part:
            continue
        first, _, last = part.partition('-')
        cpus.update(range(int(first), int(last or first) + 1))
    return cpus


def format_cpu_list(cpus):
    ranges = []
    for cpu in sorted(cpus):
        if ranges and cpu == ranges[-1][1] + 1:
            ranges[-1][1] = cpu
        else:
            ranges.append([cpu, cpu])
    return ','.join(str(a) if a == b else f'{a}-{b}' for a, b in ranges)


def _process(proc, pid):
    """(name, parent pid, session, current CPU, allowed CPUs) from /proc, or None."""
    try:
        stat_text = (proc / str(pid) / 'stat').read_text()
        status = (proc / str(pid) / 'status').read_text()
        name = stat_text[stat_text.index('(') + 1:stat_text.rindex(')')]
        # Fields after the name start at field 3 (state): ppid 4, session 6, processor 39.
        fields = stat_text[stat_text.rindex(')') + 2:].split()
        allowed = None
        for line in status.splitlines():
            if line.startswith('Cpus_allowed_list:'):
                allowed = parse_cpu_list(line.split(':', 1)[1])
        return name, int(fields[1]), int(fields[3]), int(fields[36]), allowed
    except (OSError, ValueError, IndexError):
        return None  # exited or unreadable between listing and reading


def cpu_binding(root_pid, proc='/proc', self_pid=None):
    """Summarise the CPU placement of STAR ranks under root_pid.

    root_pid leads its own session (run_job starts STAR with start_new_session),
    so ranks count if they descend from it or share its session, which also
    covers ranks reparented after an intermediate launcher exits.
    """
    proc = Path(proc)
    processes = {}
    for entry in proc.iterdir():
        if entry.name.isdigit():
            info = _process(proc, int(entry.name))
            if info is not None:
                processes[int(entry.name)] = info
    children = {}
    for pid, (_, parent, _, _, _) in processes.items():
        children.setdefault(parent, []).append(pid)
    members = {pid for pid, info in processes.items() if info[2] == root_pid}
    seen, pending = set(), [root_pid]
    while pending:
        pid = pending.pop()
        if pid not in seen:
            seen.add(pid)
            members.update(children.get(pid, ()))
            pending.extend(children.get(pid, ()))
    ranks = [processes[pid] for pid in sorted(members) if processes[pid][0] == STAR_RANK_NAME]
    allowed = set()
    for *_, cpus in ranks:
        allowed |= cpus or set()
    own = _process(proc, os.getpid() if self_pid is None else self_pid)
    return dict(ranks=len(ranks), distinct_cores=len(allowed),
                running_cpus=len({info[3] for info in ranks}),
                cpuset=format_cpu_list(own[4]) if own and own[4] else 'unknown')


def _owner(proc, pid):
    try:
        for line in (proc / str(pid) / 'status').read_text().splitlines():
            if line.startswith('Uid:'):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def node_binding(proc='/proc', uid=None, host=None):
    """The same summary for every STAR rank this user runs on this node.

    For a multi-node job, where the other nodes' ranks are started by srun and
    do not descend from run_job. Its nodes are exclusive, so every STAR rank of
    this user on them belongs to this job. rank_cpus is the union of the ranks'
    allowed CPUs: the sampler's own cpuset is its one-CPU srun step, not the job's
    (probe job 6766337 printed cpuset=0 on each node).
    """
    proc = Path(proc)
    uid = os.getuid() if uid is None else uid
    ranks = []
    for entry in proc.iterdir():
        if entry.name.isdigit():
            info = _process(proc, int(entry.name))
            if info is not None and info[0] == STAR_RANK_NAME and _owner(proc, int(entry.name)) == uid:
                ranks.append(info)
    allowed = set()
    for *_, cpus in ranks:
        allowed |= cpus or set()
    return dict(host=host or socket.gethostname().split('.')[0], ranks=len(ranks), distinct_cores=len(allowed),
                running_cpus=len({info[3] for info in ranks}), rank_cpus=format_cpu_list(allowed) or 'none')


def combine_nodes(nodes):
    """Totals over per-node summaries, keeping each node for the log."""
    return dict(ranks=sum(n['ranks'] for n in nodes), distinct_cores=sum(n['distinct_cores'] for n in nodes),
                running_cpus=sum(n['running_cpus'] for n in nodes), cpuset='per-node', nodes=nodes)


def cpu_binding_lines(summary):
    """One summary line, plus a warning when ranks share fewer cores than ranks.

    A multi-node summary adds one line per node, and warns per node.
    """
    lines = ['CPU_BINDING ranks={ranks} distinct_cores={distinct_cores} cpuset={cpuset} '
             'running_cpus={running_cpus}'.format(**summary)]
    if 'nodes' in summary:
        lines[0] += f" nodes={len(summary['nodes'])}"
        for node in summary['nodes']:
            lines.append('CPU_BINDING_NODE host={host} ranks={ranks} distinct_cores={distinct_cores} '
                         'rank_cpus={rank_cpus} running_cpus={running_cpus}'.format(**node))
            if node['distinct_cores'] < node['ranks']:
                lines.append(f"CPU_BINDING_OVERSUBSCRIBED {node['ranks']} STAR ranks on {node['host']} may run on only "
                             f"{node['distinct_cores']} cores; check -cpubind, SRUN_CPUS_PER_TASK and the Slurm cpuset")
        return lines
    if summary['distinct_cores'] < summary['ranks']:
        lines.append(f"CPU_BINDING_OVERSUBSCRIBED {summary['ranks']} STAR ranks may run on only "
                     f"{summary['distinct_cores']} cores; check -cpubind and the Slurm cpuset")
    return lines


if __name__ == '__main__' and sys.argv[1:] == ['--node-binding']:
    # One JSON line for this node; run_job starts this on every node with srun.
    print(json.dumps(node_binding()), flush=True)
