"""Portable policy tests; real Linux ACL tests additionally require root + acl tools.

Run the real tests in isolated Linux (e.g. WSL): sudo python3 test_monitoring_access.py.
They use fresh UUID packages under /scratch/root/aero and nobody as the reader.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import signal
import time
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'templates'))
import monitoring_access as access
import run_job

BASE = 'user::rwx\ngroup::---\nother::---\n'


class Policy(unittest.TestCase):
    def test_only_captured_variables_and_minimal_cells_extend_the_telemetry_allowlist(self):
        self.assertEqual(access.FILES, frozenset(('status.json', 'resources.json', 'monitors.csv',
            'pressure.png', 'velocity.png', 'status.json.tmp', 'resources.tmp',
            'variables.json', 'variables.json.tmp', 'mesh-cells.json', 'mesh-cells.json.tmp',
            'complete-cells.json', 'complete-cells.json.tmp')))

    def test_cell_projection_has_only_validated_scalars(self):
        value = dict(job_id='12345', cells=254574767, input_sha256='a' * 64, state='completed')
        private = dict(value, operations=['/scratch/private/user'], username='private', licence='private')
        raw = access.cell_bytes(json.dumps(private).encode('utf-8'), '12345')
        self.assertEqual(json.loads(raw), value)
        self.assertNotIn(b'private', raw)
        for change in (dict(job_id='12346'), dict(cells=True), dict(cells=0), dict(cells=10**15+1),
                       dict(cells=1.5), dict(input_sha256='/private'), dict(state='failed')):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                access.cell_bytes(json.dumps(dict(value, **change)).encode('utf-8'), '12345')

    def test_named_grants_preserve_existing_mask(self):
        acl = access.parse_acl(BASE)
        self.assertEqual(access.acl_changes(acl, 123, 1), ['user:123:--x', 'mask::--x'])
        acl = access.parse_acl('user::rwx\nuser:456:rwx\ngroup::r-x\nmask::r-x\nother::---\n')
        self.assertEqual(access.acl_changes(acl, 123, 1), ['user:123:--x', 'mask::r-x'])

    def test_mask_expansion_refuses_other_users_and_groups(self):
        for row in ('user:456:rwx', 'group:456:rwx', 'group::rwx'):
            acl = access.parse_acl('user::rwx\n' + ('' if row.startswith('group::') else 'group::---\n') + row + '\nmask::---\nother::---\n')
            with self.assertRaisesRegex(RuntimeError, 'mask expansion'):
                access.acl_changes(acl, 123, 5)
            defaults = {(True, kind, identity): value for (_, kind, identity), value in acl.items()}
            with self.assertRaisesRegex(RuntimeError, 'mask expansion'):
                access.acl_changes(defaults, 123, 5, default=True)

    def test_replacing_reader_grant_does_not_expand_others(self):
        acl = access.parse_acl(BASE + 'user:123:rwx\nmask::---\n')
        self.assertEqual(access.acl_changes(acl, 123, 4), ['user:123:r--', 'mask::r--'])
        acl = access.parse_acl(BASE + 'user:123:rwx\nmask::r-x\n')
        self.assertEqual(access.acl_changes(acl, 123, 1), ['user:123:r-x', 'mask::r-x'])

    def test_invalid_acl_fails_closed(self):
        for raw in ('user::rwx\n', BASE + 'user:alice:r--\n', BASE + 'other::r--\n', BASE + 'mask::bad\n'):
            with self.assertRaises(RuntimeError):
                access.parse_acl(raw)

    def test_strict_paths_before_open(self):
        helper = object.__new__(access.Access)
        helper.owner = SimpleNamespace(pw_name='owner')
        base = '/scratch/owner/aero/desktop-12345678-1234-4234-8234-123456789012'
        for raw, results in [(base + '/', False), (base + '/results/0', True),
                             (base + '/results/001', True), (base + '/results/12/../34', True),
                             (base.replace('owner', 'foreign'), False), (base + '/results/12', False),
                             (base.replace('4234', 'xxxx'), False)]:
            with self.subTest(raw=raw), patch('os.open', side_effect=AssertionError('Must not touch filesystem')):
                with self.assertRaisesRegex(RuntimeError, 'Expected exact'):
                    helper.setup(raw, results=results)

    @unittest.skipUnless(sys.platform == 'linux', 'Linux only prerequisites')
    def test_missing_tools_or_reader_fails_before_mutation(self):
        import pwd
        with patch('shutil.which', return_value=None), patch.object(pwd, 'getpwnam', return_value=pwd.getpwuid(os.geteuid())):
            with self.assertRaisesRegex(RuntimeError, 'getfacl and setfacl'):
                access.Access()
        with patch.object(pwd, 'getpwnam', side_effect=KeyError('reader')):
            with self.assertRaises(KeyError):
                access.Access()


REAL = (sys.platform == 'linux' and os.geteuid() == 0 and
        all(shutil.which(name) for name in ('getfacl', 'setfacl', 'setpriv')))


@unittest.skipUnless(sys.platform == 'linux', 'Linux solver log writer')
class SolverLogWriter(unittest.TestCase):
    def test_missing_nonempty_linked_and_nonregular_logs_are_never_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary)
            log = out / 'star.log'
            with self.assertRaises(FileNotFoundError):
                run_job.open_solver_log(out)
            self.assertFalse(log.exists())
            target = out / 'private'
            target.write_text('private')
            for kind in ('nonempty', 'symlink', 'hardlink', 'directory', 'fifo'):
                with self.subTest(kind=kind):
                    if kind == 'nonempty': log.write_text('prior solver history')
                    elif kind == 'symlink': log.symlink_to(target)
                    elif kind == 'hardlink': os.link(target, log)
                    elif kind == 'directory': log.mkdir()
                    else: os.mkfifo(log)
                    before = log.lstat()
                    with self.assertRaises((OSError, RuntimeError)):
                        run_job.open_solver_log(out)
                    self.assertEqual(log.lstat(), before)
                    self.assertEqual(target.read_text(), 'private')
                    if kind == 'directory': log.rmdir()
                    else: log.unlink()


@unittest.skipUnless(REAL, 'Requires root in isolated Linux plus acl and setpriv')
class LinuxACL(unittest.TestCase):
    def setUp(self):
        import pwd
        self.owner = pwd.getpwuid(os.geteuid())
        self.reader = pwd.getpwnam('nobody')
        self.reader_patch = patch.object(access, 'READER', 'nobody')
        self.reader_patch.start()
        self.addCleanup(self.reader_patch.stop)
        base = Path('/scratch') / self.owner.pw_name / 'aero'
        for directory in (base.parent.parent, base.parent, base):
            if not directory.exists():
                directory.mkdir(mode=0o755 if str(directory) == '/scratch' else 0o700)
                self.addCleanup(directory.rmdir)
            elif directory != base.parent.parent:
                original = subprocess.check_output(['getfacl', '-cpn', str(directory)], text=True)
                self.addCleanup(lambda p=directory, acl=original: subprocess.run(['setfacl', '--set-file=-', str(p)], input=acl, text=True, check=True))
        self.package = base / ('desktop-' + str(uuid.uuid4()))
        self.package.mkdir(mode=0o700)
        self.addCleanup(shutil.rmtree, self.package)
        self.helper = access.Access()
        self.results = self.package / 'results' / '12345'

    def run_reader(self, code, target):
        return subprocess.run(['setpriv', '--reuid=' + str(self.reader.pw_uid),
                               '--regid=' + str(self.reader.pw_gid), '--clear-groups',
                               sys.executable, '-c', code, str(target)], capture_output=True, text=True)

    def write(self, path, value='telemetry'):
        previous = os.umask(0o077)
        try:
            path.write_bytes(value if isinstance(value, bytes) else value.encode('utf-8'))
        finally:
            os.umask(previous)

    def prepare(self):
        self.helper.setup(str(self.package))
        self.results.mkdir(mode=0o700)
        (self.results / 'monitoring').mkdir(mode=0o700)

    def test_solver_log_repair_growth_and_repeat_package_audit(self):
        self.prepare()
        log = self.results / 'star.log'
        self.write(log, 'redacted solver history\n')
        private = self.results / 'slurm-12345.out'
        self.write(private, 'private')
        # A multi-GB sparse log must be granted by metadata alone, never copied.
        with log.open('ab') as stream:
            stream.truncate(3 * 1024**3)
        inode = log.stat().st_ino
        before = private.read_bytes(), subprocess.check_output(['getfacl', '-cpn', str(private)])
        for location, results in ((self.results, True), (self.results, True), (self.package, False)):
            self.helper.setup(str(location), results=results)
        self.assertEqual(log.stat().st_ino, inode)
        read = 'import sys;f=open(sys.argv[1]);assert f.readline()=="redacted solver history\\n"'
        self.assertEqual(self.run_reader(read, log).returncode, 0)
        self.assertNotEqual(self.run_reader('import sys;open(sys.argv[1],"a")', log).returncode, 0)
        self.assertEqual(self.run_reader('import os,sys;assert not os.access(sys.argv[1],os.X_OK)', log).returncode, 0)
        self.assertNotEqual(self.run_reader('import os,sys;os.listdir(sys.argv[1])', self.results).returncode, 0)
        self.assertNotEqual(self.run_reader('import sys;open(sys.argv[1])', private).returncode, 0)
        self.assertEqual((private.read_bytes(), subprocess.check_output(['getfacl', '-cpn', str(private)])), before)
        with log.open('ab') as stream:
            stream.write(b'new solver history\n')
        self.assertEqual(self.run_reader('import sys;f=open(sys.argv[1],"rb");f.seek(-19,2);assert f.read()==b"new solver history\\n"', log).returncode, 0)

    def test_new_solver_writer_preserves_shared_inode_and_acl(self):
        self.prepare()
        log = self.results / 'star.log'
        self.write(log, '')
        self.helper.setup(str(self.results), results=True)
        before = log.stat().st_ino, subprocess.check_output(['getfacl', '-cpn', str(log)])
        with run_job.open_solver_log(self.results) as stream:
            stream.write('solver output\n')
        self.assertEqual((log.stat().st_ino, subprocess.check_output(['getfacl', '-cpn', str(log)])), before)
        self.assertEqual(self.run_reader('import sys;assert open(sys.argv[1]).read()=="solver output\\n"', log).returncode, 0)
        # Sibling audits accept this exact read-only log without widening access.
        second = self.results.parent / '12346'
        second.mkdir(mode=0o700)
        self.write(second / 'star.log', 'sibling history')
        self.helper.setup(str(second), results=True)
        self.helper.setup(str(self.results), results=True)

    def test_unsafe_solver_logs_abort_before_any_acl_mutation(self):
        self.prepare()
        log = self.results / 'star.log'
        private = self.package / 'input.sim'
        self.write(private, 'private')
        for kind in ('symlink', 'hardlink', 'foreign', 'directory', 'fifo', 'writable', 'reader-execute', 'mask'):
            with self.subTest(kind=kind):
                if kind == 'symlink': log.symlink_to(private)
                elif kind == 'hardlink': os.link(private, log)
                elif kind == 'directory': log.mkdir(mode=0o700)
                elif kind == 'fifo': os.mkfifo(log)
                else:
                    self.write(log, 'solver history')
                    if kind == 'foreign': os.chown(log, self.reader.pw_uid, self.reader.pw_gid)
                    elif kind == 'writable': log.chmod(0o620)
                    elif kind == 'reader-execute':
                        subprocess.run(['setfacl', '-m', 'u:' + str(self.reader.pw_uid) + ':r-x', str(log)], check=True)
                    elif kind == 'mask':
                        subprocess.run(['setfacl', '-m', 'u:12345:r--,m::---', str(log)], check=True)
                with patch.object(self.helper, 'apply', wraps=self.helper.apply) as apply:
                    with self.assertRaises((OSError, RuntimeError)):
                        self.helper.setup(str(self.results), results=True)
                    apply.assert_not_called()
                self.assertEqual(private.read_text(), 'private')
                if kind == 'directory': log.rmdir()
                else: log.unlink()

    def test_solver_log_exception_is_only_for_exact_job_path(self):
        self.prepare()
        for folder, name in ((self.package, 'star.log'), (self.results, 'other.log')):
            target = folder / name
            self.write(target, 'private')
            subprocess.run(['setfacl', '-m', 'u:' + str(self.reader.pw_uid) + ':r--', str(target)], check=True)
            with patch.object(self.helper, 'apply', wraps=self.helper.apply) as apply:
                with self.assertRaisesRegex(RuntimeError, 'nontelemetry'):
                    self.helper.setup(str(self.results), results=True)
                apply.assert_not_called()
            target.unlink()

    def test_missing_solver_log_and_owner_is_reader(self):
        self.prepare()
        self.helper.setup(str(self.results), results=True)
        self.assertFalse((self.results / 'star.log').exists())
        log = self.results / 'star.log'
        self.write(log, 'existing history')
        with patch.object(access, 'READER', self.owner.pw_name):
            access.Access().setup(str(self.results), results=True)
        self.assertEqual(log.read_text(), 'existing history')

    def test_live_files_atomic_rewrites_and_private_simulations(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        for name in ('status.json', 'resources.json', 'monitors.csv', 'pressure.png', 'velocity.png'):
            self.write(monitor / name)
        for path in (self.package / 'input.sim', self.results / 'result.sim', self.package / 'job.sh'):
            self.write(path, 'private')
        self.helper.setup(str(self.results), results=True)
        self.helper.setup(str(self.results), results=True)
        for name in ('status.json', 'resources.json', 'monitors.csv', 'pressure.png', 'velocity.png'):
            self.assertEqual(self.run_reader('import pathlib,sys;print(pathlib.Path(sys.argv[1]).read_text())', monitor / name).returncode, 0)
        for name, temporary in (('status.json', 'status.json.tmp'), ('resources.json', 'resources.tmp')):
            self.write(monitor / temporary, 'replacement')
            os.replace(monitor / temporary, monitor / name)
            self.assertEqual(self.run_reader('import pathlib,sys;assert pathlib.Path(sys.argv[1]).read_text()=="replacement"', monitor / name).returncode, 0)
        for path in (self.package / 'input.sim', self.results / 'result.sim', self.package / 'job.sh'):
            self.assertNotEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_text()', path).returncode, 0)
            acl = subprocess.check_output(['getfacl', '-cpn', str(path)], text=True)
            self.assertNotIn('user:' + str(self.reader.pw_uid) + ':', acl)
        for path in (self.package, self.results):
            self.assertNotEqual(self.run_reader('import os,sys;os.listdir(sys.argv[1])', path).returncode, 0)
        self.assertNotEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).write_text("bad")', monitor / 'status.json').returncode, 0)
        self.assertEqual(self.run_reader('import os,sys;assert not os.access(sys.argv[1], os.X_OK)', monitor / 'status.json').returncode, 0)
        self.assertFalse(list(self.package.glob('.monitoring-acl-*')))

    def test_atomic_replacement_before_defaults_uses_current_rescan(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        self.write(monitor / 'status.json', 'old')
        self.write(monitor / 'resources.tmp', 'transient')
        original_apply = self.helper.apply
        original_open = os.open
        replaced = False

        def disappearing_open(name, *args, **kwargs):
            if name == 'resources.tmp':
                (monitor / 'resources.tmp').unlink(missing_ok=True)
                raise FileNotFoundError(name)
            return original_open(name, *args, **kwargs)

        def racing_apply(planned):
            nonlocal replaced
            if not replaced:
                replaced = True
                self.write(monitor / 'status.json.tmp', 'replacement-before-defaults')
                os.replace(monitor / 'status.json.tmp', monitor / 'status.json')
            original_apply(planned)

        with patch.object(self.helper, 'apply', side_effect=racing_apply), patch('os.open', side_effect=disappearing_open):
            self.helper.setup(str(self.results), results=True)
        self.assertEqual(self.run_reader('import pathlib,sys;assert pathlib.Path(sys.argv[1]).read_text()=="replacement-before-defaults"', monitor / 'status.json').returncode, 0)

    def test_repair_shares_identical_variables_without_changing_original(self):
        self.prepare()
        source = self.results / 'variables.json'
        self.write(source, '{"job_id":"12345","settings":"exact bytes"}\n')
        before = subprocess.check_output(['getfacl', '-cpn', str(source)], text=True)
        monitor = self.results / 'monitoring'
        # Both the published name and its temporary are accepted by the audit.
        self.write(monitor / 'variables.json', 'old copy')
        self.write(monitor / 'variables.json.tmp', 'partial capture left by a crash')
        self.helper.setup(str(self.results), results=True)
        self.assertEqual((monitor / 'variables.json').read_bytes(), source.read_bytes())
        self.assertFalse((monitor / 'variables.json.tmp').exists())
        self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(source)], text=True), before)
        self.assertEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', monitor / 'variables.json').returncode, 0)
        self.assertNotEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', source).returncode, 0)
        # Repaired copies and later atomic replacements retain reader access.
        self.helper.setup(str(self.results), results=True)
        self.write(monitor / 'variables.json.tmp', 'later capture')
        with ExitStack() as stack:
            fd = os.open(monitor, os.O_RDONLY | os.O_DIRECTORY)
            stack.callback(os.close, fd)
            self.helper.apply(self.helper.files(fd, stack, '12345'))
        os.replace(monitor / 'variables.json.tmp', monitor / 'variables.json')
        self.assertEqual(self.run_reader('import pathlib,sys;assert pathlib.Path(sys.argv[1]).read_text()=="later capture"', monitor / 'variables.json').returncode, 0)

    def test_repair_publishes_minimal_cells_and_preserves_private_originals(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        value = dict(job_id='12345', state='completed', cells=254574767, input_sha256='a' * 64)
        originals = {}
        for source, destination in access.CELL_FILES.items():
            path = self.results / source
            self.write(path, json.dumps(dict(value, operations=['/scratch/private/owner'], licence='private')).encode('utf-8'))
            originals[source] = (path.read_bytes(), subprocess.check_output(['getfacl', '-cpn', str(path)]))
            (monitor / (destination + '.tmp')).write_bytes(b'partial')
        self.helper.setup(str(self.results), results=True)
        self.helper.setup(str(self.results), results=True)
        for source, destination in access.CELL_FILES.items():
            path = self.results / source
            self.assertEqual((path.read_bytes(), subprocess.check_output(['getfacl', '-cpn', str(path)])), originals[source])
            shared = monitor / destination
            self.assertEqual(json.loads(shared.read_bytes()), value)
            self.assertFalse((monitor / (destination + '.tmp')).exists())
            self.assertEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', shared).returncode, 0)
            self.assertNotEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', path).returncode, 0)
        # Later ordinary creates inherit the default reader ACL under umask 077.
        previous = os.umask(0o077)
        try:
            for destination in access.CELL_FILES.values():
                tmp = monitor / (destination + '.tmp')
                tmp.write_bytes(b'next')
                os.replace(tmp, monitor / destination)
                self.assertEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', monitor / destination).returncode, 0)
        finally:
            os.umask(previous)

    def test_legacy_cells_without_job_id_preserve_shared_telemetry(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        self.write(self.results / 'variables.json', 'captured variables')
        self.write(monitor / 'status.json', 'monitoring status')
        legacy = dict(state='completed', cells=254574767, input_sha256='a' * 64)
        for source in access.CELL_FILES:
            self.write(self.results / source, json.dumps(legacy))
        self.helper.setup(str(self.results), results=True)
        for name in ('status.json', 'variables.json'):
            self.assertEqual(self.run_reader(
                'import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', monitor / name).returncode, 0)
        for destination in access.CELL_FILES.values():
            self.assertFalse((monitor / destination).exists())

    def test_safe_invalid_cell_contents_do_not_block_telemetry_repair(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        self.write(self.results / 'variables.json', 'captured variables')
        self.write(monitor / 'status.json', 'monitoring status')
        valid = dict(job_id='12345', state='completed', cells=254574767, input_sha256='a' * 64)
        legacy = {key: value for key, value in valid.items() if key != 'job_id'}
        invalid = [json.dumps(value).encode('utf-8') for value in
                   (legacy, dict(valid, job_id='12346'), dict(valid, cells=True),
                    dict(valid, input_sha256='invalid'), dict(valid, state='failed'), [])]
        invalid += [b'{broken', b'\xff', b'[' * 2000 + b']' * 2000]
        for source, destination in access.CELL_FILES.items():
            for raw in invalid:
                with self.subTest(source=source, raw=raw[:80]):
                    for name, shared in access.CELL_FILES.items():
                        self.write(self.results / name, raw if name == source else json.dumps(valid))
                        (monitor / shared).unlink(missing_ok=True)
                    original = self.results / source
                    before = subprocess.check_output(['getfacl', '-cpn', str(original)])
                    self.helper.setup(str(self.results), results=True)
                    for name, text in (('status.json', 'monitoring status'), ('variables.json', 'captured variables')):
                        self.assertEqual(self.run_reader(
                            'import pathlib,sys;assert pathlib.Path(sys.argv[1]).read_text()==' + repr(text),
                            monitor / name).returncode, 0)
                    self.assertFalse((monitor / destination).exists())
                    for name, shared in access.CELL_FILES.items():
                        if name != source:
                            self.assertEqual(json.loads((monitor / shared).read_bytes()), valid)
                    self.assertEqual(original.read_bytes(), raw)
                    self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(original)]), before)
                    self.assertNotEqual(self.run_reader(
                        'import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()', original).returncode, 0)

    def test_existing_cell_captures_require_exact_job_records_before_reader_access(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        self.write(monitor / 'status.json', 'monitoring status')
        valid = dict(job_id='12345', cells=254574767, input_sha256='a' * 64, state='completed')
        invalid = [json.dumps(value).encode('utf-8') for value in (
            {key: value for key, value in valid.items() if key != 'job_id'},
            dict(valid, job_id='12346'), dict(valid, cells=True), dict(valid, cells=0),
            dict(valid, cells=10**15 + 1), dict(valid, input_sha256='invalid'),
            dict(valid, state='failed'), dict(valid, private_path='/scratch/private'), [])]
        invalid += [b'{broken', b'\xff', b'[' * 2000 + b']' * 2000]
        invalid += [b'{"cells":"/scratch/private",' + json.dumps(valid).encode('utf-8')[1:]]
        read = 'import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()'
        for source_state in ('absent', 'legacy'):
            for source in access.CELL_FILES:
                if source_state == 'legacy':
                    self.write(self.results / source, json.dumps({'cells':123, 'state':'completed'}))
            for destination in access.CELL_FILES.values():
                for suffix in ('', '.tmp'):
                    target = monitor / (destination + suffix)
                    for raw in invalid:
                        with self.subTest(source=source_state, name=target.name, raw=raw[:80]):
                            self.write(target, raw)
                            target.chmod(0o600) # Disable inherited reader grants on this stale capture.
                            self.assertNotEqual(self.run_reader(read, target).returncode, 0)
                            original_apply = self.helper.apply
                            def check_before_grant(planned):
                                self.assertFalse(target.exists())
                                original_apply(planned)
                            with patch.object(self.helper, 'apply', side_effect=check_before_grant):
                                self.helper.setup(str(self.results), results=True)
                            self.assertFalse(target.exists())
                            self.assertNotEqual(self.run_reader(read, target).returncode, 0)
                            self.assertEqual(self.run_reader(read, monitor / 'status.json').returncode, 0)
                    # An exact record is retained byte-for-byte and becomes readable.
                    raw = (json.dumps(valid, indent=2) + '\n').encode('utf-8')
                    self.write(target, raw)
                    target.chmod(0o600)
                    self.helper.setup(str(self.results), results=True)
                    self.assertEqual(target.read_bytes(), raw)
                    self.assertEqual(self.run_reader(read, target).returncode, 0)
                    target.unlink()

    def test_unsafe_existing_cell_files_are_never_removed_or_shared(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        private = self.package / 'input.sim'
        self.write(private, b'private')
        for destination in access.CELL_FILES.values():
            target = monitor / destination
            for kind in ('symlink', 'foreign', 'hardlink', 'directory', 'fifo'):
                with self.subTest(name=destination, kind=kind):
                    if kind == 'symlink': target.symlink_to(private)
                    elif kind == 'hardlink': os.link(private, target)
                    elif kind == 'directory': target.mkdir(mode=0o700)
                    elif kind == 'fifo': os.mkfifo(target)
                    else:
                        self.write(target, b'private')
                        os.chown(target, self.reader.pw_uid, self.reader.pw_gid)
                    before = target.lstat()
                    with patch.object(self.helper, 'apply', wraps=self.helper.apply) as apply:
                        with self.assertRaises((OSError, RuntimeError)):
                            self.helper.setup(str(self.results), results=True)
                        apply.assert_not_called()
                    self.assertEqual(target.lstat(), before)
                    self.assertEqual(private.read_bytes(), b'private')
                    if kind == 'directory': target.rmdir()
                    else: target.unlink()

    def test_oversized_monitoring_captures_fail_before_any_acl_change(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        # Permit traversal without a default ACL so the reader denial below
        # measures the existing file's access, not an inaccessible ancestor.
        for directory in (self.results, monitor):
            subprocess.run(['setfacl', '-m', 'u:' + str(self.reader.pw_uid) + ':r-x', str(directory)], check=True)
        legacy = dict(state='completed', cells=254574767, input_sha256='a' * 64)
        names = {'variables.json': access.MAX_VARIABLE_BYTES,
                 **{name: access.MAX_CELL_BYTES for name in access.CELL_FILES.values()}}
        paths = (self.package.parent.parent, self.package.parent, self.package,
                 self.results.parent, self.results, monitor)
        for source_state in ('legacy', 'absent', 'valid'):
            for source in access.CELL_FILES:
                path = self.results / source
                if source_state == 'absent':
                    path.unlink(missing_ok=True)
                else:
                    value = dict(legacy, job_id='12345') if source_state == 'valid' else legacy
                    self.write(path, json.dumps(value))
            variables = self.results / 'variables.json'
            if source_state == 'valid':
                self.write(variables, 'captured variables')
            else:
                variables.unlink(missing_ok=True)
            for name, limit in names.items():
                for suffix in ('', '.tmp'):
                    with self.subTest(source=source_state, name=name + suffix):
                        target = monitor / (name + suffix)
                        self.write(target, b'x' * (limit + 1))
                        before = {path: subprocess.check_output(['getfacl', '-cpn', str(path)])
                                  for path in (*paths, target)}
                        read = 'import pathlib,sys;pathlib.Path(sys.argv[1]).read_bytes()'
                        self.assertNotEqual(self.run_reader(read, target).returncode, 0)
                        with self.assertRaisesRegex(RuntimeError, 'size cap'):
                            self.helper.setup(str(self.results), results=True)
                        for path, acl in before.items():
                            self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(path)]), acl)
                        self.assertEqual(target.read_bytes(), b'x' * (limit + 1))
                        self.assertNotEqual(self.run_reader(read, target).returncode, 0)
                        target.unlink()

    def test_unsafe_temporaries_with_skipped_sources_abort_before_acl_changes(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        private = self.package / 'input.sim'
        self.write(private, b'private')
        legacy = dict(state='completed', cells=254574767, input_sha256='a' * 64)
        for source in access.CELL_FILES:
            self.write(self.results / source, json.dumps(legacy))
        for name in (*access.CELL_FILES.values(), 'variables.json'):
            path = monitor / (name + '.tmp')
            for kind in ('symlink', 'foreign', 'hardlink', 'directory', 'fifo'):
                with self.subTest(name=name, kind=kind):
                    if kind == 'symlink': path.symlink_to(private)
                    elif kind == 'hardlink': os.link(private, path)
                    elif kind == 'directory': path.mkdir(mode=0o700)
                    elif kind == 'fifo': os.mkfifo(path)
                    else:
                        self.write(path, b'private')
                        os.chown(path, self.reader.pw_uid, self.reader.pw_gid)
                    before = path.lstat()
                    with patch.object(self.helper, 'apply', wraps=self.helper.apply) as apply:
                        with self.assertRaises((OSError, RuntimeError)):
                            self.helper.setup(str(self.results), results=True)
                        apply.assert_not_called()
                    self.assertEqual(path.lstat(), before)
                    self.assertEqual(private.read_bytes(), b'private')
                    if kind == 'directory': path.rmdir()
                    else: path.unlink()

    def test_unsafe_cell_originals_and_temporaries_are_preserved(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        private = self.package / 'input.sim'
        self.write(private, b'private')
        for source, destination in access.CELL_FILES.items():
            for temporary in (False, True):
                path = monitor / (destination + '.tmp') if temporary else self.results / source
                for kind in ('symlink', 'foreign', 'hardlink', 'oversized', 'directory', 'fifo'):
                    with self.subTest(source=source, temporary=temporary, kind=kind):
                        if kind == 'symlink': path.symlink_to(private)
                        elif kind == 'hardlink': os.link(private, path)
                        elif kind == 'directory': path.mkdir(mode=0o700)
                        elif kind == 'fifo': os.mkfifo(path)
                        else:
                            self.write(path, b'x' * (access.MAX_CELL_BYTES + 1) if kind == 'oversized' else b'private')
                            if kind == 'foreign': os.chown(path, self.reader.pw_uid, self.reader.pw_gid)
                        before = path.lstat()
                        acl = subprocess.check_output(['getfacl', '-cpn', str(monitor)])
                        with self.assertRaises((OSError, RuntimeError)):
                            if temporary:
                                with ExitStack() as stack:
                                    fd = os.open(monitor, os.O_RDONLY | os.O_DIRECTORY)
                                    stack.callback(os.close, fd)
                                    self.helper.publish_variables(fd, b'new', destination, access.MAX_CELL_BYTES)
                            else:
                                self.helper.setup(str(self.results), results=True)
                        self.assertEqual(path.lstat(), before)
                        self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(monitor)]), acl)
                        self.assertEqual(private.read_bytes(), b'private')
                        self.assertFalse((monitor / destination).exists())
                        if kind == 'directory': path.rmdir()
                        else: path.unlink()

    def test_unsafe_stale_variables_temporary_is_never_removed(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        temporary = monitor / 'variables.json.tmp'
        private = self.package / 'input.sim'
        self.write(private, 'private')
        fd = os.open(monitor, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        for kind in ('symlink', 'foreign', 'hardlink', 'oversized', 'directory', 'fifo'):
            with self.subTest(kind=kind):
                if kind == 'symlink': temporary.symlink_to(private)
                elif kind == 'hardlink': os.link(private, temporary)
                elif kind == 'directory': temporary.mkdir(mode=0o700)
                elif kind == 'fifo': os.mkfifo(temporary)
                else:
                    self.write(temporary, 'x' * (access.MAX_VARIABLE_BYTES + 1) if kind == 'oversized' else 'private')
                    if kind == 'foreign': os.chown(temporary, self.reader.pw_uid, self.reader.pw_gid)
                before = temporary.lstat()
                with self.assertRaisesRegex(RuntimeError, 'Unsafe captured variables temporary'):
                    self.helper.publish_variables(fd, b'new capture')
                self.assertEqual(temporary.lstat(), before)
                self.assertEqual(private.read_text(), 'private')
                self.assertFalse((monitor / 'variables.json').exists())
                if kind == 'directory': temporary.rmdir()
                else: temporary.unlink()

    def test_unsafe_variables_originals_rejected_before_acl_changes(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        source = self.results / 'variables.json'
        private = self.package / 'input.sim'
        self.write(private, 'private')
        for kind in ('symlink', 'foreign', 'hardlink', 'oversized', 'directory', 'fifo'):
            with self.subTest(kind=kind):
                if kind == 'symlink': source.symlink_to(private)
                elif kind == 'hardlink': os.link(private, source)
                elif kind == 'directory': source.mkdir(mode=0o700)
                elif kind == 'fifo': os.mkfifo(source)
                else:
                    self.write(source, 'x' * (access.MAX_VARIABLE_BYTES + 1) if kind == 'oversized' else 'private')
                    if kind == 'foreign': os.chown(source, self.reader.pw_uid, self.reader.pw_gid)
                before = subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True)
                with self.assertRaises((OSError, RuntimeError)):
                    self.helper.setup(str(self.results), results=True)
                self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True), before)
                self.assertFalse((monitor / 'variables.json').exists())
                if kind == 'directory': source.rmdir()
                else: source.unlink()

    def test_world_readable_nontelemetry_refused_without_chmod(self):
        self.prepare()
        for folder, name in ((self.package, 'input.sim'), (self.package, 'transport-plan.json'),
                             (self.package, 'slurm-12345.out'), (self.results, 'result.sim')):
            with self.subTest(name=name):
                target = folder / name
                previous = os.umask(0o022)
                try:
                    target.write_text('private metadata or simulation')
                finally:
                    os.umask(previous)
                before = subprocess.check_output(['getfacl', '-cpn', str(self.package)], text=True)
                with self.assertRaisesRegex(RuntimeError, 'nontelemetry'):
                    self.helper.setup(str(self.results), results=True)
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)
                self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(self.package)], text=True), before)
                target.unlink()

    def test_open_defaults_private_links_and_multiple_jobs(self):
        self.prepare()
        for directory in (self.package, self.results.parent, self.results):
            with self.subTest(default_directory=directory):
                subprocess.run(['setfacl', '-m', 'd:u::rwx,d:g::r-x,d:o::---', str(directory)], check=True)
                with self.assertRaisesRegex(RuntimeError, 'default ACL'):
                    self.helper.setup(str(self.results), results=True)
                subprocess.run(['setfacl', '-k', str(directory)], check=True)
        private = self.package / 'input.sim'
        private.symlink_to('/etc/passwd')
        with self.assertRaises(OSError):
            self.helper.setup(str(self.results), results=True)
        private.unlink()
        self.helper.setup(str(self.results), results=True)
        second = self.results.parent / '12346'
        second.mkdir(mode=0o700)
        self.write(second / 'result.sim', 'private')
        self.helper.setup(str(second), results=True)
        self.helper.setup(str(self.results), results=True)
        self.write(second / 'monitoring' / 'status.json')
        self.assertEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_text()', second / 'monitoring' / 'status.json').returncode, 0)
        self.assertNotEqual(self.run_reader('import pathlib,sys;pathlib.Path(sys.argv[1]).read_text()', second / 'result.sim').returncode, 0)

    def test_owner_is_reader_and_existing_reader_access_preserved(self):
        with patch.object(access, 'READER', self.owner.pw_name):
            helper = access.Access()
            helper.setup(str(self.package))
            self.results.mkdir(mode=0o700)
            self.write(self.package / 'input.sim')
            helper.setup(str(self.results), results=True)
        # Prior reader r-x on an ancestor is an existing authorization.
        subprocess.run(['setfacl', '-m', 'u:' + str(self.reader.pw_uid) + ':r-x', str(self.package)], check=True)
        self.helper.setup(str(self.results), results=True)
        acl = access.parse_acl(subprocess.check_output(['getfacl', '-cpn', str(self.package)], text=True))
        self.assertEqual(acl[(False, 'user', str(self.reader.pw_uid))], 5)

    def test_unsafe_entries_fail_before_acl_changes(self):
        for kind in ('symlink', 'hardlink', 'directory', 'unknown', 'foreign', 'fifo'):
            with self.subTest(kind=kind):
                self.prepare()
                monitor = self.results / 'monitoring'
                file = monitor / 'status.json'
                private = self.package / 'input.sim'
                self.write(private, 'private')
                if kind == 'symlink': file.symlink_to(private)
                elif kind == 'hardlink': os.link(private, file)
                elif kind == 'directory': file.mkdir()
                elif kind == 'unknown': self.write(monitor / 'secret.sim')
                elif kind == 'fifo': os.mkfifo(file)
                else:
                    self.write(file)
                    os.chown(file, self.reader.pw_uid, self.reader.pw_gid)
                before = subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True)
                with self.assertRaises((OSError, RuntimeError)):
                    self.helper.setup(str(self.results), results=True)
                self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True), before)
                shutil.rmtree(self.results)
                private.unlink()

    def test_unsafe_ancestor_and_mask_expansion_fail(self):
        self.prepare()
        monitor = self.results / 'monitoring'
        subprocess.run(['setfacl', '-m', 'u:12345:rwx,m::---', str(monitor)], check=True)
        before = subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True)
        with self.assertRaisesRegex(RuntimeError, 'mask expansion'):
            self.helper.setup(str(self.results), results=True)
        self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True), before)
        subprocess.run(['setfacl', '-b', str(monitor)], check=True)
        subprocess.run(['setfacl', '-m', 'd:u::rwx,d:g::---,d:o::---,d:u:12345:rwx,d:m::---', str(monitor)], check=True)
        before = subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True)
        with self.assertRaisesRegex(RuntimeError, 'mask expansion'):
            self.helper.setup(str(self.results), results=True)
        self.assertEqual(subprocess.check_output(['getfacl', '-cpn', str(monitor)], text=True), before)
        subprocess.run(['setfacl', '-k', str(monitor)], check=True)
        os.chown(self.results, self.reader.pw_uid, self.reader.pw_gid)
        with self.assertRaisesRegex(RuntimeError, 'not owned'):
            self.helper.setup(str(self.results), results=True)
        os.chown(self.results, self.owner.pw_uid, self.owner.pw_gid)
        self.results.chmod(0o722)
        with self.assertRaisesRegex(RuntimeError, 'writable'):
            self.helper.setup(str(self.results), results=True)
        self.results.chmod(0o700)
        shutil.rmtree(self.results)
        self.results.symlink_to('/tmp')
        with self.assertRaises(OSError):
            self.helper.setup(str(self.results), results=True)
        self.results.unlink()


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('bash'), 'Linux Bash failure-flow fixture')
class JobFailureFlow(unittest.TestCase):
    def test_acl_setup_failure_runs_exit_trap_without_starting_modules(self):
        template = Path(__file__).resolve().parents[1] / 'templates' / 'job.template.sh'
        if not template.is_file():
            self.skipTest('Copy job.template.sh alongside monitoring_access.py for this fixture')
        with tempfile.TemporaryDirectory(prefix='aero-job-acl-failure-') as temporary:
            root = Path(temporary)
            home = root / 'home'
            (home / '.config' / 'starccm').mkdir(parents=True)
            (home / '.config' / 'starccm' / 'pod-env.sh').touch()
            package = root / 'package'
            package.mkdir()
            node = root / 'node'
            node.mkdir()
            binary = root / 'bin'
            binary.mkdir()
            module = binary / 'module'
            module.write_text('#!/bin/sh\ntouch "$AERO_COMPUTE_MARKER"\n')
            module.chmod(0o700)
            (package / 'monitoring_access.py').write_text('''import os,pathlib,stat
log=pathlib.Path(os.environ['FIR_RESULTS'])/'star.log'
assert log.read_bytes()==b''
assert stat.S_IMODE(log.stat().st_mode)==0o600
raise SystemExit(23)
''')
            (package / 'guard.py').write_text('''import json,os,pathlib,sys
if sys.argv[1]=='input': print('unchanged-input')
elif sys.argv[1]=='status':
    target=pathlib.Path(os.environ['FIR_RESULTS'])/'monitoring'/'status.json'
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps({'state':'failed','code':int(sys.argv[2])}))
''')
            shell = template.read_text().replace('@@CORES@@', '2').replace('@@RAM@@', '1').replace('share_monitoring=no', 'share_monitoring=yes')
            environment = dict(os.environ, HOME=str(home), SLURM_SUBMIT_DIR=str(package),
                SLURM_JOB_NUM_NODES='1', SLURM_CPUS_PER_TASK='2', SLURM_MEM_PER_NODE='1024',
                SLURM_TMPDIR=str(node), SLURM_JOB_ID='12345', PATH=str(binary) + ':' + os.environ['PATH'],
                AERO_COMPUTE_MARKER=str(root / 'compute-called'))
            ran = subprocess.run(['bash'], input=shell, text=True, capture_output=True, env=environment, timeout=15)
            self.assertEqual(ran.returncode, 23, ran.stdout + ran.stderr)
            self.assertFalse((root / 'compute-called').exists())
            status = json.loads((package / 'results' / '12345' / 'monitoring' / 'status.json').read_text())
            self.assertEqual(status, {'state': 'failed', 'code': 23})

    def test_sigterm_skips_guard_complete_and_waits_for_run_job_cancel_status(self):
        template = Path(__file__).resolve().parents[1] / 'templates' / 'job.template.sh'
        if not template.is_file():
            self.skipTest('Copy job.template.sh alongside monitoring_access.py for this fixture')
        with tempfile.TemporaryDirectory(prefix='aero-job-sigterm-') as temporary:
            root = Path(temporary)
            home, package, node, binary = root / 'home', root / 'package', root / 'node', root / 'bin'
            (home / '.config' / 'starccm').mkdir(parents=True)
            (home / '.config' / 'starccm' / 'pod-env.sh').write_text('export LM_PROJECT=fake CDLMD_LICENSE_FILE=fake\n')
            for d in (package, node, binary):
                d.mkdir()
            for name, body in (
                ('module', '#!/bin/sh\nexit 0\n'),
                ('slurm_hl2hl.py', '#!/bin/sh\necho "node1:2"\n'),
                ('nproc', '#!/bin/sh\necho 2\n'),
                ('getconf', '#!/bin/sh\necho 2\n'),
            ):
                p = binary / name
                p.write_text(body)
                p.chmod(0o700)
            for name in ('input.sim', 'FirRun.java', 'run.properties', 'mesh-operations.txt'):
                (package / name).write_text('x')
            (package / 'monitoring_access.py').write_text('pass\n')
            (package / 'guard.py').write_text('''import json, os, pathlib, sys
cmd = sys.argv[1]
out = pathlib.Path(os.environ['FIR_RESULTS']) if 'FIR_RESULTS' in os.environ else None
if cmd == 'input':
    print('unchanged-input')
elif cmd == 'complete':
    (out / 'complete-was-called').write_text('bad')
    raise SystemExit(99)
elif cmd == 'status':
    target = out / 'monitoring' / 'status.json'
    target.parent.mkdir(exist_ok=True)
    try:
        data = json.loads(target.read_text())
    except (OSError, ValueError):
        data = {'schema_version': 1, 'errors': []}
    data['state'] = 'finished' if sys.argv[2] == '0' else 'failed'
    data['guard_code'] = int(sys.argv[2])
    target.write_text(json.dumps(data))
''')
            (package / 'run_job.py').write_text('''import json, os, pathlib, signal, time
out = pathlib.Path(os.environ['FIR_RESULTS'])
got = [False]
def on_term(sig, frame):
    got[0] = True
signal.signal(signal.SIGTERM, on_term)
(out / 'ready').write_text('1')
deadline = time.monotonic() + 10
while not got[0] and time.monotonic() < deadline:
    time.sleep(0.05)
time.sleep(0.25)
target = out / 'monitoring' / 'status.json'
target.parent.mkdir(exist_ok=True)
target.write_text(json.dumps({
    'state': 'failed',
    'errors': ['Job cancelled during the solve; retained latest completed checkpoint.'],
}))
raise SystemExit(1)
''')
            shell = template.read_text().replace('@@JOB_NAME@@', 'test-cancel').replace('@@CORES@@', '2').replace('@@RAM@@', '1')
            script = package / 'job.sh'
            script.write_text(shell)
            environment = dict(os.environ, HOME=str(home), SLURM_SUBMIT_DIR=str(package),
                SLURM_JOB_NUM_NODES='1', SLURM_CPUS_PER_TASK='2', SLURM_MEM_PER_NODE='1024',
                SLURM_TMPDIR=str(node), SLURM_JOB_ID='9511019', PATH=str(binary) + ':' + os.environ['PATH'])
            proc = subprocess.Popen(['bash', str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=environment)
            ready = package / 'results' / '9511019' / 'ready'
            deadline = time.monotonic() + 10
            while not ready.is_file() and time.monotonic() < deadline:
                self.assertIsNone(proc.poll(), 'job exited before run_job.py started')
                time.sleep(0.05)
            self.assertTrue(ready.is_file(), 'run_job.py did not become ready')
            proc.send_signal(signal.SIGTERM)
            stdout, stderr = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 143, stdout + stderr)
            results = package / 'results' / '9511019'
            self.assertFalse((results / 'complete-was-called').exists(), 'guard.py complete must not run on SIGTERM')
            status = json.loads((results / 'monitoring' / 'status.json').read_text())
            self.assertEqual(status['state'], 'failed')
            self.assertEqual(status['guard_code'], 143)
            self.assertIn('Job cancelled during the solve; retained latest completed checkpoint.', status['errors'])

    def test_sigterm_during_final_validation_skips_complete_and_exits_143(self):
        template = Path(__file__).resolve().parents[1] / 'templates' / 'job.template.sh'
        if not template.is_file():
            self.skipTest('Copy job.template.sh alongside monitoring_access.py for this fixture')
        with tempfile.TemporaryDirectory(prefix='aero-job-sigterm-val-') as temporary:
            root = Path(temporary)
            home, package, node, binary = root / 'home', root / 'package', root / 'node', root / 'bin'
            (home / '.config' / 'starccm').mkdir(parents=True)
            (home / '.config' / 'starccm' / 'pod-env.sh').write_text('export LM_PROJECT=fake CDLMD_LICENSE_FILE=fake\n')
            for d in (package, node, binary):
                d.mkdir()
            for name, body in (
                ('module', '#!/bin/sh\nexit 0\n'),
                ('slurm_hl2hl.py', '#!/bin/sh\necho "node1:2"\n'),
                ('nproc', '#!/bin/sh\necho 2\n'),
                ('getconf', '#!/bin/sh\necho 2\n'),
            ):
                p = binary / name
                p.write_text(body)
                p.chmod(0o700)
            for name in ('input.sim', 'FirRun.java', 'run.properties', 'mesh-operations.txt'):
                (package / name).write_text('x')
            (package / 'monitoring_access.py').write_text('pass\n')
            (package / 'guard.py').write_text('''import json, os, pathlib, sys, time
cmd = sys.argv[1]
out = pathlib.Path(os.environ['FIR_RESULTS']) if 'FIR_RESULTS' in os.environ else None
if cmd == 'input':
    if out and (out / 'run-job-done').is_file():
        (out / 'in-final-validation').write_text('1')
        time.sleep(0.5)
    print('unchanged-input')
elif cmd == 'complete':
    (out / 'complete-was-called').write_text('bad')
    raise SystemExit(99)
elif cmd == 'status':
    target = out / 'monitoring' / 'status.json'
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps({
        'state': 'finished' if sys.argv[2] == '0' else 'failed',
        'guard_code': int(sys.argv[2]),
    }))
''')
            (package / 'run_job.py').write_text("import os, pathlib\n(pathlib.Path(os.environ['FIR_RESULTS']) / 'run-job-done').write_text('1')\nraise SystemExit(0)\n")
            shell = template.read_text().replace('@@JOB_NAME@@', 'test-val-cancel').replace('@@CORES@@', '2').replace('@@RAM@@', '1')
            script = package / 'job.sh'
            script.write_text(shell)
            environment = dict(os.environ, HOME=str(home), SLURM_SUBMIT_DIR=str(package),
                SLURM_JOB_NUM_NODES='1', SLURM_CPUS_PER_TASK='2', SLURM_MEM_PER_NODE='1024',
                SLURM_TMPDIR=str(node), SLURM_JOB_ID='9511020', PATH=str(binary) + ':' + os.environ['PATH'])
            proc = subprocess.Popen(['bash', str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=environment)
            marker = package / 'results' / '9511020' / 'in-final-validation'
            deadline = time.monotonic() + 10
            while not marker.is_file() and time.monotonic() < deadline:
                self.assertIsNone(proc.poll(), 'job exited before final validation started')
                time.sleep(0.02)
            self.assertTrue(marker.is_file(), 'final validation did not start')
            proc.send_signal(signal.SIGTERM)
            stdout, stderr = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 143, stdout + stderr)
            results = package / 'results' / '9511020'
            self.assertFalse((results / 'complete-was-called').exists(), 'guard.py complete must not run after SIGTERM in finish')
            status = json.loads((results / 'monitoring' / 'status.json').read_text())
            self.assertEqual(status['state'], 'failed')
            self.assertEqual(status['guard_code'], 143)


if __name__ == '__main__':
    unittest.main(verbosity=2)
