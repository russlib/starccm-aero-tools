"""Owner-run, Linux POSIX ACL setup for the fixed dashboard reader only.

Usage: python3 monitoring_access.py --package /scratch/OWNER/aero/desktop-UUID
       python3 monitoring_access.py --results /scratch/OWNER/aero/desktop-UUID/results/JOBID
Shares only designated monitoring files and the exact redacted results/JOBID/star.log.
Never recursively shares a package, results, simulations or configuration.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

READER = 'cfdreader'
UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
FILES = frozenset(('status.json', 'resources.json', 'monitors.csv', 'pressure.png',
                   'velocity.png', 'status.json.tmp', 'resources.tmp',
                   'variables.json', 'variables.json.tmp',
                   'mesh-cells.json', 'mesh-cells.json.tmp',
                   'complete-cells.json', 'complete-cells.json.tmp'))
MAX_VARIABLE_BYTES = 512 * 1024
MAX_CELL_BYTES = 128 * 1024
CELL_FILES = {'mesh-summary.json': 'mesh-cells.json', 'complete.json': 'complete-cells.json'}


def cell_bytes(raw, job_id, *, strict=False):
    """Only four validated scalars may cross the monitoring ACL boundary."""
    def record(pairs):
        value = dict(pairs)
        if strict and (len(pairs) != 4 or set(value) != {'job_id', 'cells', 'input_sha256', 'state'}):
            raise RuntimeError('Invalid mesh cell evidence')
        return value

    value = json.loads(raw, object_pairs_hook=record)
    if (not isinstance(value, dict)
            or value.get('job_id') != job_id
            or value.get('state') != 'completed' or type(value.get('cells')) is not int
            or not 0 < value['cells'] <= 10**15 or not isinstance(value.get('input_sha256'), str)
            or not re.fullmatch(r'[a-f0-9]{64}', value['input_sha256'])):
        raise RuntimeError('Invalid mesh cell evidence')
    return (json.dumps({key: value[key] for key in ('job_id', 'cells', 'input_sha256', 'state')},
                       separators=(',', ':')) + '\n').encode('utf-8')


def bits(value):
    if not re.fullmatch(r'[r-][w-][x-]', value):
        raise RuntimeError('Invalid ACL permissions')
    return sum(bit for char, bit in zip(value, (4, 2, 1)) if char != '-')


def permissions(value):
    return ''.join(char if value & bit else '-' for char, bit in zip('rwx', (4, 2, 1)))


def parse_acl(text):
    result = {}
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        fields = line.split(':')
        default = fields[0] == 'default'
        if default:
            fields = fields[1:]
        if len(fields) != 3 or fields[0] not in ('user', 'group', 'mask', 'other'):
            raise RuntimeError('Unsupported ACL entry')
        kind, identity, value = fields
        if identity and (kind not in ('user', 'group') or not identity.isdecimal()):
            raise RuntimeError('Unsupported ACL identity')
        key = (default, kind, identity)
        if key in result:
            raise RuntimeError('Duplicate ACL entry')
        result[key] = bits(value)
    for default in (False, True):
        entries = [key for key in result if key[0] == default]
        if not entries and default:
            continue
        if any((default, kind, '') not in result for kind in ('user', 'group', 'other')):
            raise RuntimeError('Incomplete ACL')
    return result


def acl_changes(acl, reader_uid, grant, default=False):
    """Refuse mask expansions that would activate any unrelated old grant."""
    prefix = 'default:' if default else ''
    target = (default, 'user', str(reader_uid))
    old_mask = acl.get((default, 'mask', ''), acl[(default, 'group', '')])
    grant |= acl.get(target, 0) & old_mask
    new_mask = old_mask | grant
    for key, value in acl.items():
        scope, kind, identity = key
        if scope == default and key != target and (kind == 'group' or kind == 'user' and identity):
            if value & new_mask != value & old_mask:
                raise RuntimeError('ACL mask expansion would expose another existing grant; owner review required')
    return [prefix + 'user:' + str(reader_uid) + ':' + permissions(grant),
            prefix + 'mask::' + permissions(new_mask)]


class Access:
    def __init__(self):
        if sys.platform != 'linux' or not hasattr(os, 'O_NOFOLLOW'):
            raise RuntimeError('Monitoring access requires Linux POSIX ACLs')
        import pwd
        self.owner = pwd.getpwuid(os.geteuid())
        self.reader = pwd.getpwnam(READER)
        self.reader_groups = set(os.getgrouplist(self.reader.pw_name, self.reader.pw_gid))
        self.getfacl = shutil.which('getfacl')
        self.setfacl = shutil.which('setfacl')
        if not self.getfacl or not self.setfacl:
            raise RuntimeError('Monitoring access requires getfacl and setfacl on PATH')

    def command(self, executable, fd, *args):
        result = subprocess.run([executable, *args, '--', '/proc/self/fd/' + str(fd)],
                                pass_fds=(fd,), capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise RuntimeError('Monitoring ACL operation failed; verify filesystem ACL support and ownership')
        return result.stdout

    def read(self, fd):
        return parse_acl(self.command(self.getfacl, fd, '--omit-header', '--numeric', '--absolute-names'))

    def directory(self, parent, name, stack, create=False, owned=True, monitoring=False):
        if create:
            try:
                os.mkdir(name, mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        if owned and info.st_uid != self.owner.pw_uid:
            raise RuntimeError('Monitoring path is not owned by the signed-in account')
        acl = self.read(fd)
        if owned:
            mask = acl.get((False, 'mask', ''), 7)
            for (default, kind, identity), value in acl.items():
                if not default and ((kind == 'other' and value & 2) or
                    ((kind == 'group' or kind == 'user' and identity) and value & mask & 2)):
                    raise RuntimeError('Monitoring path is writable by another account')
            if not monitoring:
                self.private_defaults(acl)
        return fd, acl

    def private_defaults(self, acl):
        """A private launcher path cannot inherit non-owner default grants."""
        mask = acl.get((True, 'mask', ''), 7)
        for (default, kind, identity), value in acl.items():
            if default and ((kind == 'other' and value) or
                ((kind == 'group' or kind == 'user' and identity) and value & mask)):
                raise RuntimeError('Unsafe inherited default ACL on private launcher path')

    def reader_permissions(self, acl, info):
        if info.st_uid == self.reader.pw_uid:
            return acl[(False, 'user', '')]
        mask = acl.get((False, 'mask', ''), 7)
        named = acl.get((False, 'user', str(self.reader.pw_uid)))
        if named is not None:
            return named & mask
        groups = []
        if info.st_gid in self.reader_groups:
            groups.append(acl[(False, 'group', '')])
        groups += [value for (default, kind, identity), value in acl.items()
                   if not default and kind == 'group' and identity and int(identity) in self.reader_groups]
        if groups:
            value = 0
            for grant in groups:
                value |= grant
            return value & mask
        return acl[(False, 'other', '')]

    def solver_log_acl(self, fd):
        """Validate the exact log inode without reading a potentially GB-sized file."""
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner.pw_uid or info.st_nlink != 1:
            raise RuntimeError('Unsafe solver log')
        acl = self.read(fd)
        mask = acl.get((False, 'mask', ''), 7)
        for (default, kind, identity), value in acl.items():
            if not default and ((kind == 'other' and value & 2) or
                ((kind == 'group' or kind == 'user' and identity) and value & mask & 2)):
                raise RuntimeError('Solver log is writable by another account')
        if self.reader.pw_uid != self.owner.pw_uid and self.reader_permissions(acl, info) & ~4:
            raise RuntimeError('Solver log reader access must be read-only')
        return acl

    def private_entries(self, directory, stack, allowed=(), solver_log=False):
        """Inspect one level only; never chmod existing nontelemetry artifacts."""
        for name in os.listdir(directory):
            try:
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode):
                fd, acl = self.directory(directory, name, stack, monitoring=name in allowed and name == 'monitoring')
                if name in allowed:
                    continue
            else:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                stack.callback(os.close, fd)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner.pw_uid or info.st_nlink != 1:
                    raise RuntimeError('Unsafe nontelemetry launcher artifact')
                acl = self.read(fd)
                if solver_log and name == 'star.log':
                    self.solver_log_acl(fd)
                    continue
            if self.reader.pw_uid != self.owner.pw_uid and self.reader_permissions(acl, os.fstat(fd)):
                raise RuntimeError('Reader-accessible nontelemetry launcher artifact; owner review required')

    def audit_results(self, directory, stack):
        self.private_entries(directory, stack, allowed=tuple(
            name for name in os.listdir(directory) if re.fullmatch(r'[1-9][0-9]*', name)))
        for name in os.listdir(directory):
            if not re.fullmatch(r'[1-9][0-9]*', name):
                continue
            fd, acl = self.directory(directory, name, stack)
            if self.reader.pw_uid == self.owner.pw_uid or self.reader_permissions(acl, os.fstat(fd)) & 1:
                self.private_entries(fd, stack, allowed=('monitoring',), solver_log=True)

    def apply(self, planned):
        # Plan every affected ACL before the first mutation. --no-mask prevents
        # setfacl silently recalculating masks and activating unrelated grants.
        for fd, changes in planned:
            self.command(self.setfacl, fd, '--no-mask', '--modify=' + ','.join(changes))
            actual = self.read(fd)
            for change in changes:
                fields = change.split(':')
                default = fields[0] == 'default'
                if default:
                    fields = fields[1:]
                if actual.get((default, fields[0], fields[1])) != bits(fields[2]):
                    raise RuntimeError('Monitoring ACL verification failed')

    def files(self, monitor, stack, job_id):
        planned = []
        invalid_cells = []
        for name in os.listdir(monitor):
            if name not in FILES:
                raise RuntimeError('Unexpected file in designated monitoring directory')
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=monitor)
            except FileNotFoundError:
                # An atomic publisher may rename its temporary between list/open.
                continue
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner.pw_uid or info.st_nlink != 1:
                raise RuntimeError('Monitoring file must be a regular, owner-owned, single-link file')
            # Validate existing captures independently of source publication.
            # Missing or legacy sources must not let stale oversized files gain ACLs.
            if name in ('variables.json', 'variables.json.tmp'):
                limit = MAX_VARIABLE_BYTES
            elif name.removesuffix('.tmp') in CELL_FILES.values():
                limit = MAX_CELL_BYTES
            else:
                limit = None
            if limit is not None and info.st_size > limit:
                raise RuntimeError('Monitoring capture exceeds size cap')
            if name.removesuffix('.tmp') in CELL_FILES.values():
                with os.fdopen(os.dup(fd), 'rb') as stream:
                    raw = stream.read(MAX_CELL_BYTES + 1)
                if len(raw) > MAX_CELL_BYTES:
                    raise RuntimeError('Monitoring capture exceeds size cap')
                try:
                    cell_bytes(raw, job_id, strict=True)
                except (ValueError, RuntimeError):
                    invalid_cells.append((name, info))
                    continue
            planned.append((fd, acl_changes(self.read(fd), self.reader.pw_uid, 4)))
        # Audit every entry before removing malformed captures. The directory is
        # pinned and not writable by other accounts; refuse a concurrent replacement.
        for name, before in invalid_cells:
            current = os.stat(name, dir_fd=monitor, follow_symlinks=False)
            if (not stat.S_ISREG(current.st_mode) or current.st_uid != self.owner.pw_uid
                    or current.st_nlink != 1 or current.st_size > MAX_CELL_BYTES
                    or (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino)):
                raise RuntimeError('Unsafe changed monitoring cell capture')
            os.unlink(name, dir_fd=monitor)
        return planned

    def variables(self, directory, name='variables.json', limit=MAX_VARIABLE_BYTES):
        """Read only the bounded, owner-owned original; never alter its ACL."""
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner.pw_uid or
                    info.st_nlink != 1 or info.st_size > limit):
                raise RuntimeError('Unsafe captured variables original')
            raw = stream.read(limit + 1)
            if len(raw) > limit:
                raise RuntimeError('Captured variables exceed size cap')
            return raw

    def publish_variables(self, monitor, raw, name='variables.json', limit=MAX_VARIABLE_BYTES):
        # A crashed capture can leave a partial temporary. Never follow links
        # or remove anything except a bounded, owner-owned, single-link file.
        try:
            stale = os.stat(name + '.tmp', dir_fd=monitor, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if (not stat.S_ISREG(stale.st_mode) or stale.st_uid != self.owner.pw_uid or
                    stale.st_nlink != 1 or stale.st_size > limit):
                raise RuntimeError('Unsafe captured variables temporary')
            os.unlink(name + '.tmp', dir_fd=monitor)
        # O_EXCL refuses concurrent or linked temporaries. Mode 0666 lets the default
        # ACL supply reader access even when the owner's umask is 077.
        fd = os.open(name + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o666, dir_fd=monitor)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name + '.tmp', name, src_dir_fd=monitor, dst_dir_fd=monitor)
        finally:
            try:
                os.unlink(name + '.tmp', dir_fd=monitor)
            except FileNotFoundError:
                pass

    def setup(self, location, results=False):
        raw = str(location)
        pattern = r'/scratch/' + re.escape(self.owner.pw_name) + r'/aero/desktop-' + UUID
        if results:
            pattern += r'/results/[1-9][0-9]*'
        if not re.fullmatch(pattern, raw):
            raise RuntimeError('Expected exact /scratch/OWNER/aero/desktop-UUID' + ('/results/JOBID' if results else '') + ' path')
        with ExitStack() as stack:
            root = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
            stack.callback(os.close, root)
            scratch, _ = self.directory(root, 'scratch', stack, owned=False)
            parent = scratch
            planned = []
            parts = Path(raw).parts[2:]
            package = None
            result_parent = None
            for index, part in enumerate(parts):
                parent, acl = self.directory(parent, part, stack)
                planned.append((parent, acl_changes(acl, self.reader.pw_uid, 1)))
                if index == 2:
                    package = parent
                elif index == 3:
                    result_parent = parent
            self.private_entries(package, stack, allowed=('results',))
            if not results:
                # Probe the actual package filesystem's access + default ACLs,
                # including creation with restrictive umask, before sbatch.
                probe = tempfile.mkdtemp(prefix='.monitoring-acl-', dir='/proc/self/fd/' + str(parent))
                failed = False
                try:
                    with ExitStack() as probe_stack:
                        probe_fd, probe_acl = self.directory(parent, Path(probe).name, probe_stack)
                        changes = acl_changes(probe_acl, self.reader.pw_uid, 5)
                        changes += ['default:user::rwx', 'default:group::---', 'default:other::---',
                                    'default:user:' + str(self.reader.pw_uid) + ':r-x', 'default:mask::r-x']
                        self.apply([(probe_fd, changes)])
                        previous_umask = os.umask(0o077)
                        try:
                            fd = os.open('check', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666, dir_fd=probe_fd)
                        finally:
                            os.umask(previous_umask)
                        probe_stack.callback(os.close, fd)
                        inherited = self.read(fd)
                        if inherited.get((False, 'user', str(self.reader.pw_uid)), 0) & inherited.get((False, 'mask', ''), 0) != 4:
                            raise RuntimeError('Monitoring ACL inheritance is unavailable')
                        os.unlink('check', dir_fd=probe_fd)
                except BaseException:
                    failed = True
                    raise
                finally:
                    try:
                        try:
                            os.unlink(probe + '/check')
                        except FileNotFoundError:
                            pass
                        os.rmdir(probe)
                    except OSError:
                        if not failed:
                            raise
                parent, acl = self.directory(parent, 'results', stack, create=True)
                planned.append((parent, acl_changes(acl, self.reader.pw_uid, 1)))
                self.audit_results(parent, stack)
            else:
                self.audit_results(result_parent, stack)
                self.private_entries(parent, stack, allowed=('monitoring',), solver_log=True)
                # Only this exact regular file gets a new read ACL. Missing logs
                # in legacy/pre-solver runs are harmless; never create or copy one.
                try:
                    log = os.open('star.log', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                except FileNotFoundError:
                    pass
                else:
                    stack.callback(os.close, log)
                    planned.append((log, acl_changes(self.solver_log_acl(log), self.reader.pw_uid, 4)))
                variables = self.variables(parent)
                cells = {}
                for source, destination in CELL_FILES.items():
                    captured = self.variables(parent, source, MAX_CELL_BYTES)
                    if captured is not None:
                        try:
                            cells[destination] = cell_bytes(captured, parts[-1])
                        except (ValueError, RuntimeError):
                            # Invalid optional contents must not block telemetry repair.
                            # Unsafe-file failures from variables() still abort above.
                            continue
                monitor, acl = self.directory(parent, 'monitoring', stack, create=True, monitoring=True)
                changes = acl_changes(acl, self.reader.pw_uid, 5)
                if any(key[0] for key in acl):
                    changes += acl_changes(acl, self.reader.pw_uid, 5, default=True)
                else:
                    changes += ['default:user::rwx', 'default:group::---', 'default:other::---',
                                'default:user:' + str(self.reader.pw_uid) + ':r-x', 'default:mask::r-x']
                planned.append((monitor, changes))
                # One directory level only; unknown files, directories, links,
                # foreign ownership and shared hardlinks fail before mutation.
                planned += self.files(monitor, stack, parts[-1])
            self.apply(planned)
            if results:
                if variables is not None:
                    self.publish_variables(monitor, variables)
                for name, captured in cells.items():
                    self.publish_variables(monitor, captured, name, MAX_CELL_BYTES)
                # Cover a replacement created before the directory default was
                # installed. Every later ordinary replacement inherits that ACL.
                with ExitStack() as files_stack:
                    self.apply(self.files(monitor, files_stack, parts[-1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--package')
    group.add_argument('--results')
    args = parser.parse_args()
    try:
        Access().setup(args.results or args.package, results=bool(args.results))
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Monitoring access unavailable: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
