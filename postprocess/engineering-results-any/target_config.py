"""Validated target identity and per-source journals; no remote operations."""
import datetime
import hashlib
import json
from pathlib import PurePosixPath
import re

ROOT = '/scratch/cfdreader/aero'
FIR_USERS = ('cfdreader', 'cfdops')

def source_user(t):
    user = t.get('fir_user', 'cfdreader')
    if user not in FIR_USERS:
        raise ValueError('Unsupported Fir account')
    return user

def source_root(t):
    return '/scratch/' + source_user(t) + '/aero'
ROLES = {'cl', 'scene', 'region', 'ground', 'symmetry', 'front', 'rear', 'volume'}
NAMES = ('ExtractEngineeringResults.java', 'job.sh',
         'resource_usage.py', 'run_render.py', 'source_guard.py', 'target_config.py', 'target.json')


def job_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,17}', value):
        raise ValueError('job_id must be a positive decimal scheduler ID (at most 18 digits)')
    return value


def validate(t, resolved=False):
    source_user(t)
    job_id(t['job_id'])
    day = t['date']
    if not isinstance(day, str) or not re.fullmatch(r'\d{8}', day):
        raise ValueError('date must be YYYYMMDD')
    datetime.datetime.strptime(day, '%Y%m%d')
    path = t.get('result_path')
    if path is not None:
        p = PurePosixPath(path)
        if (str(p) != path or not p.is_relative_to(source_root(t)) or '..' in p.parts
                or p.parts[-3:] != ('results', t['job_id'], 'result.sim')
                or not re.fullmatch(r'/[A-Za-z0-9_./-]+', path)):
            raise ValueError('result_path must be an exact aero/.../results/<job_id>/result.sim path')
    size = t.get('expected_size')
    if size is not None and (type(size) is not int or not 0 < size <= 2**53-1):
        raise ValueError('expected_size must be a positive safe integer')
    sha = t.get('expected_sha256')
    if sha is not None and (not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)):
        raise ValueError('expected_sha256 must be a lowercase SHA-256')
    for key in ('expected_iteration', 'expected_cells'):
        value = t.get(key)
        if value is not None and (type(value) is not int or value < 1 or value > 2**53-1):
            raise ValueError(key + ' must be a positive safe integer')
    names = t.get('names', {})
    if not isinstance(names, dict) or set(names) - ROLES:
        raise ValueError('Unknown discovery role')
    for name in names.values():
        if not isinstance(name, str) or not name.strip() or len(name) > 200 or any(ord(c) < 32 for c in name):
            raise ValueError('Discovery names must be bounded nonempty strings')
    if resolved and (path is None or size is None):
        raise ValueError('Completed source path and size required')
    return t


def run_dir(t):
    validate(t)
    return f"{source_root(t)}/engineering-results-{t['job_id']}-{t['date']}"


def digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


if __name__ == '__main__':
    import shlex
    import sys
    from pathlib import Path
    t = validate(json.loads(Path(sys.argv[1]).read_text()), resolved=True)
    values = dict(AERO_SOURCE_PATH=t['result_path'], AERO_SOURCE_BYTES=str(t['expected_size']),
                  AERO_TARGET_JOB_ID=t['job_id'])
    for key in ('expected_iteration', 'expected_cells'):
        if t.get(key) is not None:
            values['AERO_' + key.upper()] = str(t[key])
    for role, name in t.get('names', {}).items():
        values['AERO_NAME_' + role.upper()] = name
    for key, value in values.items():
        print('export ' + key + '=' + shlex.quote(value))
