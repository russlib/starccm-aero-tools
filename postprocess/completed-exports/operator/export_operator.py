"""Offline prepare; explicit source-only Fir stage, submit, recover, status and fetch.

No authentication or route provisioning. Supply the existing SSH argv as JSON.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid
from export_common import *

HERE = Path(__file__).resolve().parent


# OpenSSH ssh(1) options that take an argument (its getopt string); every other letter is a flag.
SSH_ARGUMENT_OPTIONS = frozenset('BDEFIJLOPQRSWbceilmopw')
SSH_FLAG_OPTIONS = frozenset('1246AaCfGgKkMNnqsTtVvXxYy')
SSH_USER_OPTION = re.compile(r'\s*user\s*(?:=\s*|\s+)(.*?)\s*', re.I | re.S)


def ssh_route_accounts(argv):
    """Every account an SSH argv names: ``-l USER``/``-lUSER``, ``-o User=NAME`` (any of
    ssh's spellings: ``-oUser=NAME``, ``-o "User NAME"``, key in any case) and ``USER@HOST``.

    Options are read the way ssh's getopt reads them, so a socket path or another option's
    argument is never taken for an account. An option ssh doesn't know fails closed.
    """
    named, args, host = [], argv[1:], None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == '--':
            if host is None and i + 1 < len(args):
                host = args[i + 1]
            break
        if not arg.startswith('-') or arg == '-':
            if host is not None:
                break  # The remote command starts here.
            host = arg; i += 1
            continue
        j = 1
        while j < len(arg):
            letter = arg[j]
            if letter in SSH_FLAG_OPTIONS:
                j += 1
                continue
            require(letter in SSH_ARGUMENT_OPTIONS, 'SSH route has an option this helper does not know: -' + letter)
            if j + 1 < len(arg):
                value = arg[j + 1:]
            else:
                i += 1
                require(i < len(args), 'SSH route option -' + letter + ' has no value')
                value = args[i]
            if letter == 'l':
                named.append(value)
            elif letter == 'o':
                user = SSH_USER_OPTION.fullmatch(value)
                if user:
                    named.append(user[1][1:-1] if len(user[1]) >= 2 and user[1][0] == user[1][-1] == '"' else user[1])
            break
        i += 1
    if host is not None:
        if host.lower().startswith('ssh://'):
            host = host[6:]
        if '@' in host:
            named.append(host.rpartition('@')[0])
    return named


def route_user(argv):
    """The one account an SSH argv names (see ssh_route_accounts), else None.

    A named account must be allowlisted, and naming two different accounts is refused.
    A route that names none (a config alias) is still bound on Fir, where the helper
    compares its login to the run_dir owner.
    """
    named = set(ssh_route_accounts(argv))
    require(len(named) <= 1, 'SSH route names more than one account')
    return fir_user(named.pop()) if named else None


class SSHTransport:
    def __init__(self, argv, runner=subprocess.run):
        require(isinstance(argv, list) and len(argv) >= 2 and
                Path(argv[0]).name.lower() in ('ssh', 'ssh.exe') and
                all(isinstance(x, str) and x and '\0' not in x and '\n' not in x and '\r' not in x for x in argv),
                'Supply existing SSH route as an argv JSON array')
        self.argv, self.runner = argv, runner
        self.fir_user = route_user(argv)

    def __call__(self, request):
        common = (HERE / 'export_common.py').read_text(encoding='utf-8')
        remote = (HERE / 'export_remote.py').read_text(encoding='utf-8')
        code = ('import sys,types,json\nmodule=types.ModuleType("export_common")\n'
                'sys.modules["export_common"]=module\nexec(' + repr(common) + ',module.__dict__)\n' + remote +
                '\ntry:\n result=execute(' + repr(request) + ')\n print(json.dumps(result))\n'
                'except OperatorError as exc:\n print(json.dumps({"error":{"category":"validation","message":str(exc)}}))\n'
                'except FileExistsError:\n print(json.dumps({"error":{"category":"existing-state","message":"Immutable state already exists; inspect or recover without resubmitting"}}))\n'
                'except Exception:\n print(json.dumps({"error":{"category":"unresolved","message":"Remote operation unresolved; retain intent and recover; raw details suppressed"}}))\n')
        try:
            p = self.runner(self.argv + ['python3', '-'], input=code.encode(), capture_output=True, timeout=3600)
        except (OSError, subprocess.TimeoutExpired):
            raise RuntimeError('Transport unresolved; retain intent and recover, never resubmit') from None
        require(p.returncode == 0 and len(p.stdout) <= 2 * CHUNK,
                'Transport unresolved; raw stderr suppressed; recover, never resubmit')
        try:
            value = json.loads(p.stdout)
        except (ValueError, UnicodeError):
            raise RuntimeError('Malformed remote acknowledgement; retain intent and recover') from None
        require(isinstance(value, dict), 'Remote acknowledgement must be structured')
        if 'error' in value:
            error = value['error']
            require(isinstance(error, dict) and error.get('category') in ('validation', 'existing-state', 'unresolved')
                    and isinstance(error.get('message'), str) and len(error['message']) < 300,
                    'Malformed remote error')
            raise OperatorError(error['category'] + ': ' + error['message'])
        return value


def prepare(package, state, user):
    """Copy an exact generated runtime closure into a fresh immutable local state.

    ``user`` is the Fir account that will stage, submit and own the export
    (``/scratch/<user>/aero``). It is independent of the source job's account.
    """
    root = work_root(user)
    package = clean_path(Path(package).absolute()); state = Path(state).absolute()
    plan = read_json(package / 'export-plan.json'); digest = verify_package(package, plan)
    files = {p.relative_to(package).as_posix() for p in package.rglob('*') if p.is_file() or p.is_symlink()}
    require(files == {row['name'] for row in plan['files']} | {'export-plan.json'},
            'Generated package contains files outside explicit runtime closure')
    state.parent.mkdir(parents=True, exist_ok=True); clean_path(state.parent)
    state.mkdir(mode=0o700)
    payload = state / 'package'; payload.mkdir(mode=0o700)
    for row in plan['files']:
        body = file_identity(package / row['name'], PACKAGE_CAP, True)['body']
        require(len(body) == row['bytes'] and sha(body) == row['sha256'], 'Package changed preparing')
        path = payload / row['name']; path.parent.mkdir(mode=0o700, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(body)
    write_json(payload / 'export-plan.json', plan)
    operator = {'plan': plan, 'digest': digest, 'run_dir': str(PurePosixPath(root) / ('export-' + plan['source']['job_id'] +
                '-' + plan['target'] + '-' + uuid.uuid4().hex[:24]))}
    write_json(state / 'operator-plan.json', operator)
    return operator


class Operator:
    def __init__(self, state, transport):
        self.state = clean_path(Path(state).absolute()); self.transport = transport
        self.operator = read_json(self.state / 'operator-plan.json')
        self.plan = validate_plan(self.operator['plan']); self.digest = sha(canonical(self.plan))
        require(self.operator['digest'] == self.digest, 'Local plan changed')
        # Existing cfdreader states keep their recorded run_dir and account.
        self.fir_user = run_dir_user(self.operator['run_dir'])
        route = getattr(transport, 'fir_user', None)
        require(route is None or route == self.fir_user,
                'SSH route account differs from the staging account recorded at prepare')

    def send(self, operation, **kwargs):
        require(verify_package(self.state / 'package', self.plan) == self.digest, 'Local package changed')
        require(read_json(self.state / 'package' / 'export-plan.json') == self.plan, 'Local package plan changed')
        return self.transport(dict(self.operator, operation=operation, **kwargs))

    def stage(self):
        # The existence of this record forbids retransmission after a lost acknowledgement.
        write_json(self.state / 'local-stage-intent.json', self.operator)
        files = []
        for row in self.plan['files']:
            body = file_identity(self.state / 'package' / row['name'], PACKAGE_CAP, True)['body']
            require(len(body) == row['bytes'] and sha(body) == row['sha256'], 'Package changed before transport')
            files.append(dict(row, base64=base64.b64encode(body).decode()))
        value = self.send('stage', files=files)
        self._stage_receipt(value)
        return value

    def _stage_receipt(self, value):
        require(value == {'digest': self.digest, 'run_dir': self.operator['run_dir'], 'test_only': True},
                'Stage acknowledgement mismatch')
        self._same_or_create(self.state / 'local-stage-receipt.json', value)

    def recover_stage(self):
        require(read_json(self.state / 'local-stage-intent.json') == self.operator, 'Stage intent missing or changed')
        value = self.send('inspect'); self._stage_receipt(value); return value

    @staticmethod
    def _same_or_create(path, value):
        if path.exists():
            require(read_json(path) == value, 'Existing immutable receipt differs')
        else:
            write_json(path, value)

    def _receipt(self, stage_name, config, value):
        key = stage_key(self.digest, self.plan['target'], stage_name, config, auto=self.plan.get('auto_accept') is True)
        r = value['receipt']; job(r['job_id'])
        require(r['key'] == key and r['digest'] == self.digest and r['run_dir'] == self.operator['run_dir'] and
                r['stage'] == stage_name and r['config_sha256'] == config, 'Submission receipt differs from intent')
        local_intent = read_json(self.state / ('local-intent-' + key + '.json'))
        expected_inputs = {k: local_intent[k] for k in
                           ('preview_job', 'approved_config', 'render_job', 'render_dir', 'after_preview_job') if k in local_intent}
        require(r.get('inputs') == expected_inputs, 'Submission predecessor/dependency differs from local intent')
        self._same_or_create(self.state / ('local-receipt-' + key + '.json'), r)
        return value

    def submit(self, stage_name, config_sha256=None, **kwargs):
        require(not (stage_name in ENCODE_STAGES and self.plan['target'] in NO_ENCODER),
                'Stills have no video encoder')
        key = stage_key(self.digest, self.plan['target'], stage_name, config_sha256, auto=self.plan.get('auto_accept') is True)
        if 'after_preview_job' in kwargs:
            require(stage_name == 'preview', 'Preview dependency is allowed only for preview submissions')
            job(kwargs['after_preview_job'])
        require(read_json(self.state / 'local-stage-receipt.json') ==
                {'digest': self.digest, 'run_dir': self.operator['run_dir'], 'test_only': True}, 'Stage/test-only required')
        request = dict(stage=stage_name, config_sha256=config_sha256, **kwargs)
        # Durable local claim before any remote call, including validation and test-only.
        write_json(self.state / ('local-intent-' + key + '.json'), dict(self.operator, **request))
        return self._receipt(stage_name, config_sha256, self.send('submit', **request))

    def recover(self, stage_name, config_sha256=None):
        key = stage_key(self.digest, self.plan['target'], stage_name, config_sha256, auto=self.plan.get('auto_accept') is True)
        intent_path = self.state / ('local-intent-' + key + '.json')
        if not intent_path.exists():
            require(not (self.state / ('local-receipt-' + key + '.json')).exists(),
                    'Local submission receipt exists without intent')
            # Stopped between journal save and local intent write (#305): verify remotely before releasing.
            proof = self.send('check-unsubmitted', stage=stage_name, config_sha256=config_sha256)
            require(proof == {'unsubmitted': True, 'key': key}, 'Unsubmitted check mismatch')
            return proof
        intent = read_json(intent_path)
        require(all(intent[k] == self.operator[k] for k in self.operator) and intent['stage'] == stage_name and
                intent['config_sha256'] == config_sha256, 'Local recovery intent differs')
        kwargs = {'after_preview_job': intent['after_preview_job']} if 'after_preview_job' in intent else {}
        return self._receipt(stage_name, config_sha256,
                             self.send('recover', stage=stage_name, config_sha256=config_sha256, **kwargs))

    def status(self, stage_name, config_sha256=None):
        stage_key(self.digest, self.plan['target'], stage_name, config_sha256, auto=self.plan.get('auto_accept') is True)
        return self.send('status', stage=stage_name, config_sha256=config_sha256)

    def inventory(self, stage_name, job_id, config_sha256=None):
        job(job_id); stage_key(self.digest, self.plan['target'], stage_name, config_sha256, auto=self.plan.get('auto_accept') is True)
        return self.send('inventory', stage=stage_name, job_id=job_id, config_sha256=config_sha256)

    def fetch(self, stage_name, job_id, artifact, output, config_sha256=None):
        """Explicit create-only destination. Partial failures remain visible; never resume/replace."""
        cap = artifact_cap(artifact); job(job_id)
        stage_key(self.digest, self.plan['target'], stage_name, config_sha256, auto=self.plan.get('auto_accept') is True)
        args = dict(stage=stage_name, config_sha256=config_sha256, job_id=job_id, artifact=artifact)
        info = self.send('fetch-info', **args)
        require(info['artifact'] == artifact and info['job_id'] == job_id and
                type(info['bytes']) is int and 0 <= info['bytes'] <= cap, 'Invalid artifact identity')
        hash_value(info['sha256']); require(isinstance(info.get('token'), list) and len(info['token']) == 6,
                                          'Missing stable remote identity')
        identity = {k: info[k] for k in ('bytes', 'sha256', 'token')}
        output = Path(output).absolute(); clean_path(output.parent)
        # Separate completion receipt prevents a partial file being mistaken for a verified fetch.
        require(not (output.parent / (output.name + '.fetch-complete.json')).exists(), 'Fetch receipt already exists')
        digest = hashlib.sha256()
        with output.open('xb') as stream:
            for offset in range(0, info['bytes'], CHUNK):
                count = min(CHUNK, info['bytes'] - offset)
                value = self.send('fetch-chunk', **args, identity=identity, offset=offset, count=count)
                require(all(value[k] == identity[k] for k in identity) and value['offset'] == offset and
                        value['count'] == count, 'Chunk identity mismatch')
                body = base64.b64decode(value['base64'], validate=True)
                require(len(body) == count and sha(body) == value['chunk_sha256'], 'Chunk hash/size mismatch')
                stream.write(body); digest.update(body)
            stream.flush(); os.fsync(stream.fileno())
        require(digest.hexdigest() == identity['sha256'] and output.stat().st_size == identity['bytes'],
                'Fetched artifact hash/size mismatch; incomplete file retained')
        require(self.send('fetch-info', **args) == info, 'Artifact changed before transfer completion')
        receipt = dict(info, output=str(output), package_digest=self.digest)
        write_json(output.parent / (output.name + '.fetch-complete.json'), receipt)
        return receipt


def prepare_user(option, route_json=None):
    """Explicit staging account: --fir-user, else the route's USER@HOST. Never a default."""
    route = SSHTransport(read_json(route_json.absolute())).fir_user if route_json is not None else None
    user = fir_user(option) if option is not None else route
    require(user is not None, 'Staging Fir account required: pass prepare --fir-user ' + '|'.join(FIR_USERS))
    require(route in (None, user), '--fir-user differs from the SSH route account')
    return user


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ssh-argv-json', type=Path, help='Existing SSH argv array; never a shell command')
    sub = parser.add_subparsers(dest='operation', required=True)
    p = sub.add_parser('prepare'); p.add_argument('package', type=Path); p.add_argument('state', type=Path)
    p.add_argument('--fir-user', help='Staging Fir account: ' + ' or '.join(FIR_USERS) +
                   '. Required unless --ssh-argv-json names USER@HOST; both must then agree.')
    for name in ('stage', 'recover-stage', 'submit', 'recover', 'status', 'inventory', 'fetch'):
        p = sub.add_parser(name); p.add_argument('state', type=Path)
        if name in ('submit', 'recover', 'status', 'inventory', 'fetch'):
            p.add_argument('stage', choices=('preview', 'render', *ENCODE_STAGES)); p.add_argument('--config-sha256')
        if name == 'submit':
            p.add_argument('--preview-job'); p.add_argument('--approved-config')
            p.add_argument('--render-job'); p.add_argument('--render-dir')
            p.add_argument('--after-preview-job')
        if name == 'fetch':
            p.add_argument('job_id'); p.add_argument('artifact'); p.add_argument('output', type=Path)
        if name == 'inventory':
            p.add_argument('job_id')
    a = parser.parse_args()
    if a.operation == 'prepare':
        result = prepare(a.package, a.state, prepare_user(a.fir_user, a.ssh_argv_json))
    else:
        require(a.ssh_argv_json is not None, 'Explicit existing SSH route required')
        operator = Operator(a.state, SSHTransport(read_json(a.ssh_argv_json.absolute())))
        if a.operation in ('stage', 'recover-stage'):
            result = getattr(operator, a.operation.replace('-', '_'))()
        elif a.operation == 'submit':
            kwargs = {k: getattr(a, k) for k in ('preview_job', 'approved_config', 'render_job', 'render_dir', 'after_preview_job')
                      if getattr(a, k) is not None}
            result = operator.submit(a.stage, a.config_sha256, **kwargs)
        elif a.operation == 'fetch':
            result = operator.fetch(a.stage, a.job_id, a.artifact, a.output, a.config_sha256)
        elif a.operation == 'inventory':
            result = operator.inventory(a.stage, a.job_id, a.config_sha256)
        else:
            result = getattr(operator, a.operation)(a.stage, a.config_sha256)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    try:
        main()
    except OperatorError as exc:
        sys.exit(str(exc))
    except FileExistsError:
        sys.exit('existing-state: Immutable state already exists. Inspect/recover without resubmitting.')
    except FileNotFoundError:
        sys.exit('missing-state: Required package, intent, receipt or guarded predecessor is absent.')
    except Exception:
        # No exception text, server traceback, stderr or license logs cross the CLI boundary.
        sys.exit('Export operation incomplete. Preserve journals; inspect/recover without resubmitting.')
