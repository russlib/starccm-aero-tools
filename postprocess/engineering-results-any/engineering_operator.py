"""Local prepare is offline. Other commands are explicit operator-only Fir calls."""
import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from target_config import NAMES, digest, job_id, run_dir, validate, source_user, FIR_USERS

HERE = Path(__file__).resolve().parent


def ssh_route(user):
    """The SSH connection you already opened for this account (ControlMaster socket ~/.ssh/cluster-USER)."""
    home = Path.home() / '.ssh'
    return ['ssh', '-S', str(home / f'cluster-{user}'), '-o', 'BatchMode=yes',
            '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes', '-o',
            f'UserKnownHostsFile={home / "known_hosts"}', '-o', 'ProxyCommand=false',
            '-o', 'ControlMaster=no', '-o', 'ServerAliveInterval=10', '-o',
            'ServerAliveCountMax=2', f'{user}@login.cluster.example']


class RouteUnavailable(OSError):
    """No remote invocation was possible; safe to retry without submission cost."""


def submission_route(target):
    route = ssh_route(source_user(target))
    if '-S' in route and not Path(route[route.index('-S') + 1]).exists():
        raise RouteUnavailable('SSH control socket unavailable')
    return route


def write_json(path, value):
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def prepare(target, state):
    validate(target)
    directory = state/target['job_id']
    directory.mkdir(parents=True)  # No replacement of any earlier target plan/journal.
    rows = []
    for name in NAMES:
        if name == 'target.json':
            body = (json.dumps(target, sort_keys=True, indent=2)+'\n').encode()
        else:
            text = (HERE/name).read_text(encoding='utf-8').replace('\r\n', '\n')
            if name == 'job.sh':
                text = text.replace('@JOB_ID@', target['job_id'])
            body = text.encode()
        (directory/name).write_bytes(body)
        rows.append(dict(name=name, bytes=len(body), sha256=hashlib.sha256(body).hexdigest()))
    plan = dict(target=target, digest=digest(rows), files=rows, run_dir=run_dir(target),
                state='pending-remote-completion-and-result-check',
                source_identity='guard-computes-SHA256-on-Fir-before-copy; optional operator pin')
    write_json(directory/'plan.json', plan)
    return plan


def request(operation, directory, artifact=None):
    plan = json.loads((directory/'plan.json').read_text(encoding='utf-8'))
    validate(plan['target'])
    assert digest(plan['files']) == plan['digest']
    route = submission_route(plan['target'])
    r = dict(operation=operation, target=plan['target'], digest=plan['digest'])
    if operation == 'submit':
        if (directory/'local-submit-receipt.json').exists():
            raise FileExistsError('Target has a receipt; never resubmit')
        rows = []
        for row in plan['files']:
            body = (directory/row['name']).read_bytes()
            assert len(body) == row['bytes'] and hashlib.sha256(body).hexdigest() == row['sha256']
            rows.append(dict(row, base64=base64.b64encode(body).decode()))
        assert tuple(row['name'] for row in rows) == NAMES
        r['files'] = rows
        write_json(directory/'local-submit-intent.json', dict(digest=r['digest']))
    if artifact is not None:
        from remote_operator import FETCH
        if artifact not in FETCH:
            raise ValueError('Artifact is not allowlisted')
        r['artifact'] = artifact
    # Install the fixed configuration module before executing the fixed helper.
    # Only bounded validated source-file bodies and metadata cross this transport.
    source = ('import sys,types,json\nconfig=types.ModuleType("target_config")\n'
              'sys.modules["target_config"]=config\nexec('+repr((HERE/'target_config.py').read_text())+',config.__dict__)\n'
              + (HERE/'remote_operator.py').read_text()+'\nprint(json.dumps(execute('+repr(r)+')))\n')
    p = subprocess.run(route+['python3', '-'], input=source.encode(), capture_output=True, timeout=100)
    if p.returncode or len(p.stdout) > 4*1024*1024:
        sys.stderr.write(p.stderr.decode('utf-8', errors='replace')[-4000:])
        raise RuntimeError('Operation unresolved; retain intent and use recover, never resubmit')
    result = json.loads(p.stdout)
    if operation in ('submit', 'recover'):
        for name, value in (('local-submit-receipt.json', result['receipt']),
                            ('package-inspection.json', result['inspection'])):
            path = directory/name
            if path.exists():
                assert json.loads(path.read_text()) == value
            else:
                write_json(path, value)
    if operation == 'fetch':
        body = base64.b64decode(result['base64'], validate=True)
        assert len(body) <= 2*1024*1024 and hashlib.sha256(body).hexdigest() == result['sha256']
        output = directory/('extraction-'+job_id(result['job_id']))
        output.mkdir(exist_ok=True)
        with (output/artifact).open('xb') as stream:
            stream.write(body)
        return dict(job_id=result['job_id'], artifact=str(output/artifact), sha256=result['sha256'])
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=HERE/'.state')
    sub = parser.add_subparsers(dest='operation', required=True)
    p = sub.add_parser('prepare', help='offline package/plan only; remote readiness is pending')
    p.add_argument('job_id', type=job_id)
    p.add_argument('--date', default=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d'))
    p.add_argument('--fir-user', choices=FIR_USERS, default='cfdreader')
    p.add_argument('--result-path')
    p.add_argument('--expected-size', type=int)
    p.add_argument('--expected-sha256')
    p.add_argument('--expected-iteration', type=int)
    p.add_argument('--expected-cells', type=int)
    p.add_argument('--names-json', type=Path, help='exact saved object names by role')
    for operation in ('submit', 'status', 'recover', 'fetch'):
        p = sub.add_parser(operation)
        p.add_argument('job_id', type=job_id)
        if operation == 'fetch':
            p.add_argument('artifact')
    a = parser.parse_args()
    if a.operation == 'prepare':
        target = dict(job_id=a.job_id, date=a.date, result_path=a.result_path,
                      expected_size=a.expected_size, expected_sha256=a.expected_sha256,
                      expected_iteration=a.expected_iteration, expected_cells=a.expected_cells,
                      names=json.loads(a.names_json.read_text()) if a.names_json else {})
        if a.fir_user != 'cfdreader':
            target['fir_user'] = a.fir_user
        result = prepare(target, a.state)
    else:
        result = request(a.operation, a.state/a.job_id, getattr(a, 'artifact', None))
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    try:
        main()
    except RouteUnavailable:
        sys.exit(75)  # Reserved for failures before any remote invocation.
