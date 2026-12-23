"""Fir-side helper. Invoked only by an operator; stages source files, never SIMs."""
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from target_config import NAMES, ROOT, digest, job_id, run_dir, validate, source_user, source_root

if not __debug__:
    raise RuntimeError('Optimized Python is unsupported: validation must remain enabled')

FETCH = {'native-evidence.json', 'native-evidence.partial.json', 'engineering-candidate.json',
         'engineering-guarded.json', 'job-complete', 'source.before.json', 'source.after.json',
         'staged-copy.json', 'staged-copy.after.json', 'package.sha256', 'target.json'}


def write_json(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


def bounded(path, cap=2*1024*1024):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > cap:
        raise ValueError('Invalid regular artifact')
    body = path.read_bytes()
    if len(body) > cap:
        raise ValueError('Artifact grew')
    return body


def completed_target(target):
    """No prepare/stage is accepted on Fir until the exact solve is completed."""
    validate(target)
    j = target['job_id']
    p = subprocess.run(['sacct', '-j', j, '-X', '-n', '--parsable2',
                        '-o', 'JobIDRaw,State,WorkDir%1000'],
                       capture_output=True, text=True, timeout=20)
    if p.returncode or len(p.stdout) > 65536:
        raise ValueError('Cannot establish completed target from sacct')
    rows = [line.split('|') for line in p.stdout.splitlines() if line.split('|')[0] == j]
    if len(rows) != 1 or len(rows[0]) < 3 or rows[0][1] != 'COMPLETED':
        raise ValueError('Target job must be exactly COMPLETED before remote prepare/submit')
    path = rows[0][2].rstrip('/') + '/results/' + j + '/result.sim'
    if target.get('result_path') is not None and target['result_path'] != path:
        raise ValueError('Pinned result path differs from scheduler WorkDir')
    result = dict(target, result_path=path)
    validate(result)
    source = Path(path)
    if source.is_symlink() or source.resolve(strict=True) != source:
        raise ValueError('Completed result.sim resolves elsewhere')
    info = source.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        raise ValueError('Completed result.sim must exist as a nonempty regular file')
    if target.get('expected_size') is not None and info.st_size != target['expected_size']:
        raise ValueError('Completed result.sim size differs from operator pin')
    result['expected_size'] = info.st_size
    return validate(result, resolved=True)


def verify(run, plan_digest):
    m = json.loads(bounded(run/'operator-package.json'))
    assert m['plan_digest'] == plan_digest and m['digest'] == digest(m['files'])
    assert tuple(row['name'] for row in m['files']) == NAMES
    for row in m['files']:
        body = bounded(run/row['name'])
        assert len(body) == row['bytes'] and hashlib.sha256(body).hexdigest() == row['sha256']
    return m


def stage(run, request):
    rows = request['files']
    assert tuple(row['name'] for row in rows) == NAMES
    entries = [{k: row[k] for k in ('name', 'bytes', 'sha256')} for row in rows]
    assert digest(entries) == request['digest'] and sum(row['bytes'] for row in rows) < 1024*1024
    bodies = []
    for row in rows:
        body = base64.b64decode(row['base64'], validate=True)
        body.decode('utf-8')
        assert b'\0' not in body and len(body) == row['bytes'] and hashlib.sha256(body).hexdigest() == row['sha256']
        bodies.append(body)
    assert json.loads(bodies[-1]) == request['target']
    target = completed_target(request['target'])
    bodies[-1] = (json.dumps(target, sort_keys=True, indent=2)+'\n').encode()
    entries[-1] = dict(name='target.json', bytes=len(bodies[-1]), sha256=hashlib.sha256(bodies[-1]).hexdigest())
    run.mkdir(mode=0o700)  # Exclusive; unresolved staging is never silently replaced.
    for name, body in zip(NAMES, bodies):
        with (run/name).open('xb') as stream:
            stream.write(body)
        (run/name).chmod(0o400)
    manifest = dict(digest=digest(entries), plan_digest=request['digest'], files=entries)
    write_json(run/'operator-package.json', manifest)
    verify(run, request['digest'])
    return manifest


def login_user():
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name


def execute(r):
    os.umask(0o077)
    target = validate(r['target'])
    if login_user() != source_user(target):
        raise ValueError('Fir login differs from source account')
    run = Path(run_dir(target))
    assert run.parent.resolve(strict=True) == run.parent
    assert re.fullmatch('[0-9a-f]{64}', r['digest'])
    mode = r['operation']
    journal = Path(ROOT if source_user(target) == 'cfdreader' else source_root(target))/'engineering-results-intents'
    journal.mkdir(mode=0o700, exist_ok=True)
    assert journal.resolve(strict=True) == journal
    intent_path = journal/(target['job_id']+'.json')
    if mode == 'submit':
        if intent_path.exists() or intent_path.is_symlink():
            raise FileExistsError('Target already has an exclusive intent; use recover')
        manifest = stage(run, r)
        # One target-wide exclusive intent across every date/run directory, before sbatch.
        intent = dict(digest=manifest['digest'], plan_digest=r['digest'], run_dir=str(run),
                      started_at=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'))
        write_json(intent_path, intent)
        write_json(run/'submit-intent.json', intent)
        p = subprocess.run(['sbatch', '--parsable', 'job.sh'], cwd=run, capture_output=True, text=True, timeout=45)
        if p.returncode or not re.fullmatch(r'[1-9][0-9]*(?:;[^\s;]+)?\n?', p.stdout):
            raise RuntimeError('Submission unresolved; recover, never resubmit')
        receipt = dict(job_id=job_id(p.stdout.strip().split(';')[0]), digest=manifest['digest'])
        write_json(run/'submit-receipt.json', receipt)
        return dict(receipt=receipt, inspection=manifest)
    assert run.resolve(strict=True) == run
    manifest = verify(run, r['digest'])
    intent = json.loads(bounded(intent_path))
    assert intent['run_dir'] == str(run) and intent['digest'] == manifest['digest'] and intent['plan_digest'] == r['digest']
    receipt_path = run/'submit-receipt.json'
    if mode == 'recover' and not receipt_path.exists():
        start = intent['started_at']
        assert re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d', start)
        name = 'engineering-'+target['job_id']
        p = subprocess.run(['sacct', '-u', source_user(target), '--name='+name, '-S', start,
                            '--format=JobIDRaw,JobName%80,WorkDir%300', '--parsable2', '--noheader'],
                           capture_output=True, text=True, timeout=20, env=dict(os.environ, TZ='UTC'))
        assert p.returncode == 0 and len(p.stdout) < 1024*1024
        ids = set()
        for line in p.stdout.splitlines():
            fields = line.split('|')
            if len(fields) >= 3 and re.fullmatch('[1-9][0-9]{0,17}', fields[0]) and fields[1] == name and fields[2] == str(run):
                ids.add(fields[0])
        assert len(ids) == 1, 'Recovery unresolved: zero or multiple exact matches; never resubmit'
        write_json(receipt_path, dict(job_id=ids.pop(), digest=manifest['digest'], recovered=True))
    receipt = json.loads(bounded(receipt_path))
    j = job_id(receipt['job_id'])
    assert receipt['digest'] == manifest['digest']
    if mode == 'recover':
        return dict(receipt=receipt, inspection=manifest)
    if mode == 'status':
        p = subprocess.run(['sacct', '-j', j, '--format=JobID,State,Elapsed,MaxRSS,ExitCode', '--parsable2', '--noheader'], capture_output=True, text=True, timeout=20)
        q = subprocess.run(['squeue', '-j', j, '-h', '-o', '%i|%T|%R|%S'], capture_output=True, text=True, timeout=20)
        folder = run/f'extraction-{j}'
        tail = ''
        log = folder/'star.log'
        if log.exists():
            info = log.lstat()
            assert stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            with log.open('rb') as stream:
                stream.seek(max(0, info.st_size-12000))
                tail = stream.read(12000).decode('utf-8', errors='replace')
        return dict(job_id=j, code=p.returncode, status=p.stdout[:12000], queue=q.stdout[:2000], star_log_tail=tail, complete=(folder/'job-complete').is_file())
    if mode == 'fetch':
        artifact = r['artifact']
        assert artifact in FETCH
        body = bounded(run/f'extraction-{j}'/artifact)
        return dict(job_id=j, artifact=artifact, sha256=hashlib.sha256(body).hexdigest(), base64=base64.b64encode(body).decode())
    raise ValueError('Unknown operation')
