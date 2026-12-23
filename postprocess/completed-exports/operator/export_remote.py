"""Fir-side fixed helper; all scheduler calls use argv and suppress raw stderr."""
import base64
import datetime
import math
from itertools import islice
import os
from pathlib import Path
import re
import subprocess
from export_common import *

BILLING_UNITS_PER_CORE = 1000  # Fir AllocTRES billing units per core-equivalent.
TERMINAL_STATES = ('COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL',
                   'PREEMPTED', 'BOOT_FAIL', 'DEADLINE', 'REVOKED')


def command(argv, cwd=None, env=None):
    try:
        p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, timeout=120, text=True)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError('Scheduler operation unresolved; retain intent and recover') from None
    require(len(p.stdout) <= META_CAP, 'Scheduler response exceeds bound')
    require(p.returncode == 0, 'Scheduler operation failed; stderr intentionally suppressed')
    return p.stdout


def scheduler_record(job_id):
    value = command(['sacct', '-j', job(job_id), '-X', '-n', '--parsable2',
                     '-o', 'JobIDRaw,State,WorkDir%1000'])
    rows = [line.split('|') for line in value.splitlines() if line.split('|')[0] == job_id]
    require(len(rows) == 1 and len(rows[0]) >= 3, 'Exact scheduler record unavailable')
    return rows[0]


def billed_core_hours(receipt, run):
    """Exact allocation row only; absent/lagging accounting stays unknown."""
    job_id = receipt['job_id']
    value = command(['sacct', '-j', job(job_id), '-X', '-n', '--parsable2', '--noconvert',
                     '-o', 'JobIDRaw,State,WorkDir%1000,ElapsedRaw,AllocCPUS,AllocTRES%2000'])
    rows = [line.split('|') for line in value.splitlines() if line.split('|')[0] == job_id]
    if len(rows) != 1 or len(rows[0]) < 6:
        return None
    row = rows[0]
    if (not row[1].split() or row[1].split()[0].rstrip('+') not in TERMINAL_STATES
            or row[2].rstrip('/') != run.as_posix()
            or not re.fullmatch(r'[0-9]+', row[3]) or not re.fullmatch(r'[1-9][0-9]*', row[4])):
        return None
    seconds, cpus = int(row[3]), int(row[4])
    if seconds > 366 * 86400 or cpus > 10**6:
        return None
    tres = {}
    for token in row[5].split(','):
        if '=' not in token:
            return None
        key, count = token.split('=', 1)
        if key in tres:
            return None
        tres[key] = count
    # Slurm's allocated memory TRES is total MiB when no suffix is present.
    memory = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)([KMGTP]?)', tres.get('mem', ''))
    if not memory:
        return None
    memory_gib = float(memory[1]) * {'': 1/1024, 'K': 1/1024**2, 'M': 1/1024,
                                  'G': 1, 'T': 1024, 'P': 1024**2}[memory[2]]
    if not math.isfinite(memory_gib) or not 0 < memory_gib <= 1024**3:
        return None
    units = max(cpus, memory_gib / 3.9)
    # Preserve a higher scheduler billing TRES, if present, as well as the
    # existing CPU/memory-equivalent calculation. Never use TotalCPU CPU time.
    if 'billing' in tres:
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', tres['billing']):
            return None
        billing = float(tres['billing'])
        if not math.isfinite(billing) or not 0 < billing <= 10**9:
            return None
        # Fir bills in thousandths of a core: TRESBillingWeights=CPU=1000.0,
        # Mem=250G with PriorityFlags=MAX_TRES, so AllocTRES reads e.g.
        # billing=128000,cpu=128. Convert to core-equivalents first.
        billing /= BILLING_UNITS_PER_CORE
        # MAX_TRES makes the billing at least AllocCPUS, and memory/4 never
        # exceeds memory/3.9. A value far outside that range means the unit
        # assumption is wrong (e.g. an unscaled or 1000x value): stay unknown
        # so the requested charge is kept, never a silently wrong actual.
        if not cpus / 2 <= billing <= 2 * units:
            return None
        units = max(units, billing)
    return units * seconds / 3600


def completed_source(plan):
    validate_plan(plan); s = plan['source']; row = scheduler_record(s['job_id'])
    require(row[1] == 'COMPLETED', 'Source job must be exactly COMPLETED')
    work = absolute(row[2].rstrip('/'))
    if plan['kind'] == 'field':
        expected = work + '/results/' + s['job_id'] + '/result.sim'
    elif s['path'].endswith('/input.sim'):
        require(s.get('type') == 'shared-coarse-input' and s['job_id'] == '65070578',
                'Only explicitly identified completed shared coarse input is supported')
        expected = work + '/input.sim'
    else:
        require(s.get('type') == 'meshed', 'Mesh source requires explicit meshed type')
        expected = work + '/results/' + s['job_id'] + '/meshed.sim'
    require(s['path'] == expected, 'Source path differs from exact scheduler WorkDir')
    require(file_identity(Path(expected), s['bytes']) == {'bytes': s['bytes'], 'sha256': s['sha256']},
            'Completed source identity differs from plan')
    return {'job_id': row[0], 'state': row[1], 'work_dir': work, 'source': s}


def current_user():
    """Login name of the account this helper runs as; unknown fails closed."""
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        raise OperatorError('Fir account identity unavailable') from None


def location(r):
    plan = validate_plan(r['plan']); digest = sha(canonical(plan))
    require(r['digest'] == digest, 'Plan digest mismatch')
    # The staging account is the one whose work root holds run_dir. It must be
    # the account this route logged in as; another account's tree is never staged.
    user = run_dir_user(r['run_dir']); root = Path(work_root(user))
    require(current_user() == user, 'SSH route account differs from the staging account in run_dir')
    name = Path(r['run_dir']).name
    require(re.fullmatch('export-' + plan['source']['job_id'] + '-' + plan['target'] + '-[0-9a-f]{24}', name),
            'Unsafe export directory')
    run = root / name
    require(r['run_dir'] == run.as_posix(), 'Export directory is not canonical')
    clean_path(run.parent)
    return plan, digest, run


def inspect(run, plan, digest):
    clean_path(run)
    manifest = read_json(run / 'operator-package.json')
    require(manifest['digest'] == digest and manifest['plan'] == plan, 'Remote package plan mismatch')
    require(verify_package(run, plan) == digest, 'Remote package identity mismatch')
    return manifest


def job_comment(plan, stage_name):
    return '--comment=' + json.dumps(dict(aero=1,
        kind='encode' if stage_name in ENCODE_STAGES else 'render',
        source_job=plan['source']['job_id'], run_name=plan['target'][:40]), separators=(',', ':'))


def stage(r, plan, digest, run):
    rows = r['files']; require(len(rows) == len(plan['files']), 'Runtime closure mismatch')
    bodies = []
    for row, expected in zip(rows, plan['files']):
        require({k: row[k] for k in ('name', 'bytes', 'sha256')} == expected, 'Runtime row mismatch')
        require(len(row['base64']) <= 4 * PACKAGE_CAP // 3 + 4, 'Runtime transport exceeds bound')
        body = base64.b64decode(row['base64'], validate=True)
        require(len(body) == expected['bytes'] and sha(body) == expected['sha256'] and b'\0' not in body,
                'Runtime bytes mismatch')
        body.decode('utf-8'); bodies.append(body)
    evidence = completed_source(plan)
    run.mkdir(mode=0o700)  # Exclusive even after interrupted staging.
    for row, body in zip(plan['files'], bodies):
        path = run / row['name']; path.parent.mkdir(mode=0o700, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(body)
        path.chmod(0o400)
    manifest = {'digest': digest, 'plan': plan, 'source_evidence': evidence}
    write_json(run / 'operator-package.json', manifest)
    inspect(run, plan, digest)
    # Validation does not allocate or submit. A failed test leaves the exclusive directory intact.
    command(['sbatch', '--test-only', job_comment(plan, 'preview'), '--export=AERO_SWEEP_ID=' + plan['target'] +
             ',AERO_EXPORT_MODE=preview', 'job.sh'], cwd=run)
    write_json(run / 'stage-complete.json', {'digest': digest, 'test_only': True})
    return {'digest': digest, 'run_dir': run.as_posix(), 'test_only': True}


JOURNAL_MODE = 0o750


def journal_path(key, run):
    """This account's claim file for ``key``; creates the journal directory if missing.

    The other allowlisted account must be able to look up entries here (claimed_elsewhere).
    It gets that through a named ACL entry (README setup), which only works while the ACL
    mask allows r-x. mkdir's mode is cut by the umask (execute sets 077) and, under a default
    ACL, becomes the mask, so a 0700 journal has mask --- and locks that account out. A new
    journal is therefore set to 0750 explicitly: the group bits are the ACL mask when an ACL
    exists, and otherwise the owner's own personal group (member scratch is user:user). An
    existing journal is never changed.
    """
    journal = run.parent / 'completed-export-intents'
    try:
        journal.mkdir(mode=0o700)
    except FileExistsError:
        clean_path(journal)
    else:
        clean_path(journal); journal.chmod(JOURNAL_MODE)
    return journal / (hash_value(key) + '.json')


def claimed_elsewhere(key, run):
    """Account holding a claim on this key in another account's journal, else None.

    A submission key is global. Any entry in another account's journal is a live
    claim (submitted, or unresolved and recoverable only there). A missing journal
    directory or file (ENOENT) is no claim. Any other error, such as EACCES, cannot
    prove the absence of a claim and fails closed.
    """
    hash_value(key)
    for user in FIR_USERS:
        other = Path(WORK_ROOTS[user])
        if other == run.parent:
            continue
        path = other / 'completed-export-intents' / (key + '.json')
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError:
            raise OperatorError('Cannot read Fir account ' + user + "'s submission journal at " + path.parent.as_posix() +
                                '; refusing to submit. Grant this account an ACL on it (README)') from None
        return user
    return None


# Kept short: the transport refuses a remote message of 300 characters or more, and this is appended to another.
CLAIM_KEPT = '; own claim NOT released ({}): see README stuck claim'
CLAIM_KEPT_REASON_CAP = 30


def release_claim(path, identity):
    """Unlink ``path`` only while it is still the file this call created (same st_dev, st_ino)."""
    current = os.lstat(path)
    require((current.st_dev, current.st_ino) == identity, 'path now names another file')
    path.unlink()


def back_off(path, identity, original, released=''):
    """Release this call's claim, then raise ``original``. Never replaces it.

    If the release fails, ``original`` is still what is raised: the failure is chained as
    its __context__, and an OperatorError's message says the claim was kept. On success,
    ``released`` is appended to an OperatorError's message.
    """
    try:
        release_claim(path, identity)
    except BaseException as failure:
        if isinstance(original, OperatorError):
            why = str(failure) if isinstance(failure, OperatorError) else type(failure).__name__
            original.args = (str(original) + CLAIM_KEPT.format(why[:CLAIM_KEPT_REASON_CAP]),)
        # Raised inside this handler, so Python chains ``failure`` as __context__;
        # also show it in tracebacks where the original suppressed its own context.
        if original.__cause__ is None:
            original.__suppress_context__ = False
        raise original
    if released and isinstance(original, OperatorError):
        original.args = (str(original) + released,)
    raise original


def claim(key, run, intent):
    """Claim-then-check across accounts.

    Exclusively create the claim in this account's journal FIRST, then look for the
    same key in every other account's journal. Two accounts racing on one key can
    then at worst both back off; they can never both reach sbatch. Backing off
    removes the claim only while its path still names the file this call created
    (checked by device and inode just before the unlink); if anything else is there
    now, it is left alone and the back-off says the claim was not released. A path
    swapped between that check and the unlink is not detected, and no supported
    operation renames or replaces journal entries. Once released, a later
    submission (from a fresh state) succeeds when no other account holds a claim.
    """
    path = journal_path(key, run)
    # FileExistsError: this account already claimed the key. A failed create leaves no claim and never touches the name.
    identity = write_json(path, intent)
    try:
        other = claimed_elsewhere(key, run)
    except BaseException as error:
        back_off(path, identity, error)
    if other is not None:
        back_off(path, identity, OperatorError(
            'Submission key claimed by Fir account ' + other + '; nothing was submitted. If ' + other +
            ' submitted it, recover there, never resubmit'), '; this claim was released, so retry later from a fresh state')
    return path


def receipt_path(run, key):
    return run / ('receipt-' + key + '.json')


def bind_receipt(run, key, digest, stage_name, config):
    value = read_json(receipt_path(run, key))
    require(value['key'] == key and value['digest'] == digest and value['stage'] == stage_name
            and value['config_sha256'] == config and value['run_dir'] == run.as_posix(), 'Receipt binding mismatch')
    job(value['job_id'])
    return value


def complete_output(run, plan, digest, stage_name, job_id, config=None):
    key = stage_key(digest, plan['target'], stage_name, config, auto=plan.get('auto_accept') is True)
    receipt = bind_receipt(run, key, digest, stage_name, config)
    require(receipt['job_id'] == job_id, 'Requested predecessor differs from receipt')
    row = scheduler_record(job_id)
    require(row[1] == 'COMPLETED' and row[2].rstrip('/') == run.as_posix(), 'Predecessor is not exact completed job')
    output = clean_path(run / (stage_name + '-' + job_id))
    value = read_json(output / 'job-complete'); s = plan['source']
    for name, expected in [('source_job', s['job_id']), ('source_path', s['path']),
                           ('source_sha256', s['sha256']), ('source_bytes', s['bytes']),
                           ('iteration', s['iteration']), ('cells', s['cells']),
                           ('mode', stage_name), ('sweep_id', plan['target'])]:
        require(value.get(name) == expected, 'Guarded predecessor provenance mismatch: ' + name)
    macro = 'ExportResultSweep4K.java' if plan['kind'] == 'field' else 'ExportMeshGallerySweep.java'
    macro_sha = next(row['sha256'] for row in plan['files'] if row['name'] == macro)
    require(value.get('executed_macro_sha256') == macro_sha, 'Predecessor macro differs from staged package')
    require(read_json(output / 'source.before.json') == read_json(output / 'source.after.json'),
            'Predecessor original source changed')
    require(read_json(output / 'staged-copy.json') == read_json(output / 'staged-copy.after.json'),
            'Predecessor private copy changed')
    config_identity = file_identity(output / 'render-config.json', META_CAP)
    require(value.get('render_config_sha256') == config_identity['sha256'], 'Predecessor config mismatch')
    if config is not None:
        require(config_identity['sha256'] == config, 'Reviewed config became stale')
    file_identity(output / (stage_name + '-complete'), META_CAP)
    return output, config_identity['sha256']


def intent_jobs(intent, run):
    """IDs of the scheduler jobs with exactly this intent's name and directory."""
    start = intent['started_at']
    require(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d', start), 'Unsafe recovery start time')
    # Only the staging account's own submissions; run_dir already bound it.
    value = command(['sacct', '-u', run_dir_user(run.as_posix()), '-X', '--name=' + intent['job_name'], '-S', start,
                     '--format=JobIDRaw,JobName%80,WorkDir%1000', '--parsable2', '--noheader'],
                    env=dict(os.environ, TZ='UTC'))
    matches = set()
    for line in value.splitlines():
        row = line.split('|')
        if len(row) >= 3 and re.fullmatch('[1-9][0-9]{0,17}', row[0]) and row[1:3] == [intent['job_name'], run.as_posix()]:
            matches.add(row[0])
    return matches


def require_final_failure(job_id, run):
    row = scheduler_record(job_id)
    state = row[1].split()[0].rstrip('+') if row[1].split() else ''
    require(row[2].rstrip('/') == run.as_posix() and state in TERMINAL_STATES and state != 'COMPLETED',
            'Encode retry refused: the first encode has not finally failed')


def first_encode_inputs(r):
    return {'render_job': r.get('render_job'), 'render_dir': r.get('render_dir')}


def require_failed_first_encode(r, run, plan, digest):
    """One more encode of a finished render, only once the first is final and not COMPLETED."""
    if r.get('first_encode_released') is True:
        return  # retire_first_encode decides, after the read-only validation.
    config = r.get('config_sha256')
    key = stage_key(digest, plan['target'], 'encode', config, auto=plan.get('auto_accept') is True)
    receipt = bind_receipt(run, key, digest, 'encode', config)
    require(receipt['inputs'] == first_encode_inputs(r), 'Encode retry refused: it names a different render')
    require_final_failure(receipt['job_id'], run)


def retire_first_encode(r, run, plan, digest):
    """Take the first encode's key for good before an encode retry the operator released.

    The operator's confirmation doesn't settle it, and neither does looking for a claim: a
    first encode helper stalled on its way to the claim would find the key free afterwards.
    So the marker goes in the claim's own place, with the same exclusive create. If it lands,
    that first encode can never claim or submit. If a real claim is already there, sbatch may
    still be coming, so as in recovery, only one exact scheduler job counts as an answer, and
    that job has to be finally failed. Zero matches is not proof here either.
    """
    config = r.get('config_sha256')
    key = stage_key(digest, plan['target'], 'encode', config, auto=plan.get('auto_accept') is True)
    inputs = first_encode_inputs(r)
    other = claimed_elsewhere(key, run)
    if other is not None:
        raise OperatorError('Encode retry refused: Fir account ' + other + ' claimed the first encode')
    try:
        claim(key, run, {'key': key, 'digest': digest, 'run_dir': run.as_posix(), 'stage': 'encode', 'config_sha256': config,
                         'inputs': inputs, 'released': True,
                         'released_at': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')})
        return
    except FileExistsError:
        pass
    existing = read_json(journal_path(key, run))
    require(existing['key'] == key and existing['run_dir'] == run.as_posix(), 'Encode retry refused: first encode intent mismatch')
    require(existing['inputs'] == inputs, 'Encode retry refused: the first encode names a different render')
    if existing.get('released') is True:
        return  # An earlier attempt retired it. This retry's own claim still allows only one job.
    if receipt_path(run, key).exists():
        first_job = bind_receipt(run, key, digest, 'encode', config)['job_id']
    else:
        matches = intent_jobs(existing, run)
        require(len(matches) == 1, 'Encode retry refused: the first encode is claimed without exactly one scheduler job')
        first_job = matches.pop()
    require_final_failure(first_job, run)


def stage_environment(r, run, plan, digest):
    stage_name = r['stage']; config = r.get('config_sha256')
    key = stage_key(digest, plan['target'], stage_name, config, auto=plan.get('auto_accept') is True)
    env = {'AERO_SWEEP_ID': plan['target']}
    if stage_name == 'preview':
        env['AERO_EXPORT_MODE'] = 'preview'
    elif stage_name == 'render' and plan.get('auto_accept') is True:
        require(config is None and plan['kind'] == 'field', 'Auto render must discover its own config')
        env.update(AERO_EXPORT_MODE='render', AERO_AUTO_ACCEPT='1')
    elif stage_name == 'render':
        hash_value(config)
        preview = job(r['preview_job'])
        folder, actual = complete_output(run, plan, digest, 'preview', preview)
        require(actual == config, 'Reviewed preview config hash mismatch')
        approved = (folder / 'render-config.json').as_posix()
        require(r.get('approved_config') == approved, 'Approval path is not exact completed preview config')
        env.update(AERO_EXPORT_MODE='render', AERO_APPROVED_CONFIG=approved,
                   AERO_APPROVED_CONFIG_SHA256=config)
    else:
        require(plan['target'] not in NO_ENCODER, 'Stills and the Cp sweep have no video encoder')
        if stage_name == 'encode-retry':
            require_failed_first_encode(r, run, plan, digest)
        folder, actual = complete_output(run, plan, digest, 'render', job(r['render_job']), None if plan.get('auto_accept') else config)
        require(actual == config, 'Encoder config differs from completed render')
        require(r.get('render_dir') == folder.as_posix(), 'Encode render path mismatch')
        env.update(AERO_ENCODE_RENDER_DIR=folder.as_posix())
    return key, env


def preview_dependency(r, run):
    predecessor = r.get('after_preview_job')
    if predecessor is None:
        return []
    require(r['stage'] == 'preview', 'Preview dependency is allowed only for preview submissions')
    predecessor = job(predecessor); row = scheduler_record(predecessor)
    prior_run = Path(row[2].rstrip('/'))
    require(prior_run.parent == run.parent, "Dependency WorkDir is outside this account's export scratch root")
    manifest = read_json(clean_path(prior_run) / 'operator-package.json')
    plan = validate_plan(manifest['plan']); digest = sha(canonical(plan))
    # Same strict canonical export path and source-bound runtime closure as a current request.
    location({'plan': plan, 'digest': digest, 'run_dir': prior_run.as_posix()})
    inspect(prior_run, plan, digest)
    key = stage_key(digest, plan['target'], 'preview')
    receipt = bind_receipt(prior_run, key, digest, 'preview', None)
    require(receipt['job_id'] == predecessor, 'Dependency is not the exact receipted preview job')
    intent = read_json(journal_path(key, prior_run))
    require(intent == {k: v for k, v in receipt.items() if k not in ('job_id', 'recovered')},
            'Dependency receipt differs from immutable preview intent')
    # A completed receipted predecessor needs no scheduler-memory dependency.
    # Retain its requested ID in intent inputs even if Slurm has forgotten it.
    if row[1] == 'COMPLETED':
        return []
    return ['--dependency=afterany:' + predecessor]


def submit(r, run, plan, digest):
    require(read_json(run / 'stage-complete.json') == {'digest': digest, 'test_only': True},
            'Successful source staging/test-only required')
    completed_source(plan)
    if plan.get('auto_accept'):
        require(requested_hours(run / ('encode.sh' if r['stage'] in ENCODE_STAGES else 'job.sh')) <= 96, 'Automatic media job cap exceeded')
    key, env = stage_environment(r, run, plan, digest)
    dependencies = preview_dependency(r, run)
    intent = {'key': key, 'digest': digest, 'run_dir': run.as_posix(), 'stage': r['stage'],
              'config_sha256': r.get('config_sha256'),
              'inputs': {k: r[k] for k in ('preview_job', 'approved_config', 'render_job', 'render_dir', 'after_preview_job') if k in r},
              'started_at': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),
              'job_name': 'export-' + key[:32]}
    exported = '--export=' + ','.join(k + '=' + v for k, v in sorted(env.items()))
    args = ['--job-name=' + intent['job_name'], job_comment(plan, r['stage']), exported] + dependencies + [
            'encode.sh' if r['stage'] in ENCODE_STAGES else 'job.sh']
    command(['sbatch', '--test-only'] + args, cwd=run)
    # Read-only validation rejection must not consume the shared submission key.
    # Exclusively claim it after test-only, before the actual scheduler mutation,
    # then check every other account's journal (claim-then-check).
    if r['stage'] == 'encode-retry' and r.get('first_encode_released') is True:
        retire_first_encode(r, run, plan, digest)
    claim(key, run, intent)
    write_json(run / ('intent-' + key + '.json'), intent)
    output = command(['sbatch', '--parsable'] + args, cwd=run)
    require(re.fullmatch(r'[1-9][0-9]{0,17}(?:;[A-Za-z0-9_.-]+)?\n?', output),
            'Submission acknowledgement unresolved; recover, never resubmit')
    receipt = dict(intent, job_id=output.strip().split(';')[0], recovered=False)
    write_json(receipt_path(run, key), receipt)
    return {'receipt': receipt}


def recover(r, run, plan, digest):
    key = stage_key(digest, plan['target'], r['stage'], r.get('config_sha256'), auto=plan.get('auto_accept') is True)
    intent = read_json(journal_path(key, run))
    require(intent.get('released') is not True, 'First encode was released on operator confirmation; it has no job to recover')
    require(intent == read_json(run / ('intent-' + key + '.json')) and
            intent['digest'] == digest and intent['run_dir'] == run.as_posix() and intent['key'] == key and
            intent['stage'] == r['stage'] and intent['config_sha256'] == r.get('config_sha256'),
            'Recovery intent mismatch')
    require(intent['inputs'].get('after_preview_job') == r.get('after_preview_job'), 'Recovery preview dependency differs')
    path = receipt_path(run, key)
    if not path.exists():
        matches = intent_jobs(intent, run)
        require(len(matches) == 1, 'Recovery unresolved: zero or multiple exact matches; never resubmit')
        write_json(path, dict(intent, job_id=matches.pop(), recovered=True))
    return {'receipt': bind_receipt(run, key, digest, r['stage'], r.get('config_sha256'))}


def check_unsubmitted(r, run, plan, digest):
    """Prove no remote claim, intent, receipt or scheduler job exists for this stage key (#305)."""
    stage_name = r['stage']
    config = r.get('config_sha256')
    key = stage_key(digest, plan['target'], stage_name, config, auto=plan.get('auto_accept') is True)
    job_name = 'export-' + key[:32]
    own_journal = journal_path(key, run)
    try:
        os.lstat(own_journal)
    except FileNotFoundError:
        pass
    else:
        raise OperatorError('Remote submission claim exists without local intent; operator recovery required')
    other = claimed_elsewhere(key, run)
    if other is not None:
        raise OperatorError('Submission key claimed in Fir account ' + other + '; operator recovery required')
    for marker in (run / ('intent-' + key + '.json'), receipt_path(run, key)):
        try:
            os.lstat(marker)
        except FileNotFoundError:
            pass
        else:
            raise OperatorError('Remote submission record exists without local intent; operator recovery required')
    user = run_dir_user(run.as_posix())
    active = command(['squeue', '-u', user, '--name=' + job_name, '--format=%A|%j|%Z', '--noheader'])
    for line in active.splitlines():
        cols = line.split('|')
        if len(cols) >= 3 and re.fullmatch('[1-9][0-9]{0,17}', cols[0]) and cols[1] == job_name and cols[2].rstrip('/') == run.as_posix():
            raise OperatorError('Active scheduler job exists without local intent; operator recovery required')
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)).strftime('%Y-%m-%dT%H:%M:%S')
    history = command(['sacct', '-u', user, '-X', '--name=' + job_name, '-S', since,
                       '--format=JobIDRaw,JobName%80,WorkDir%1000', '--parsable2', '--noheader'],
                      env=dict(os.environ, TZ='UTC'))
    for line in history.splitlines():
        cols = line.split('|')
        if len(cols) >= 3 and re.fullmatch('[1-9][0-9]{0,17}', cols[0]) and cols[1] == job_name and cols[2].rstrip('/') == run.as_posix():
            raise OperatorError('Scheduler job exists without local intent; operator recovery required')
    return {'unsubmitted': True, 'key': key}


def fetch(r, run, plan, digest):
    stage_name = r['stage']; require(stage_name in ('preview', 'render'), 'Fetch from preview/render only')
    key = stage_key(digest, plan['target'], stage_name, r.get('config_sha256'), auto=plan.get('auto_accept') is True)
    receipt = bind_receipt(run, key, digest, stage_name, r.get('config_sha256'))
    require(r['job_id'] == receipt['job_id'], 'Fetch job differs from receipt')
    name = r['artifact']; cap = artifact_cap(name)
    output = clean_path(run / (stage_name + '-' + job(receipt['job_id'])))
    path = output / name
    if r['operation'] == 'fetch-info':
        identity = file_identity(path, cap, include_token=True)
        return dict(identity, artifact=name, job_id=receipt['job_id'])
    identity = r.get('identity')
    require(isinstance(identity, dict) and set(identity) == {'bytes', 'sha256', 'token'}, 'Invalid transfer identity')
    hash_value(identity['sha256'])
    require(type(identity['bytes']) is int and 0 <= identity['bytes'] <= cap, 'Invalid artifact size')
    stamp = stat_token
    path = clean_path(path)
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and stamp(before) == identity['token']
            and before.st_size == identity['bytes'], 'Artifact changed between chunks')
    offset, count = r.get('offset'), r.get('count')
    require(type(offset) is int and type(count) is int and 0 <= offset <= identity['bytes'] and
            0 < count <= CHUNK and offset + count <= identity['bytes'], 'Invalid chunk bounds')
    with path.open('rb') as stream:
        require(stamp(os.fstat(stream.fileno())) == identity['token'], 'Artifact changed opening chunk')
        stream.seek(offset); body = stream.read(count)
        require(stamp(os.fstat(stream.fileno())) == identity['token'], 'Artifact changed reading chunk')
    require(len(body) == count and stamp(path.lstat()) == identity['token'], 'Artifact changed while chunking')
    return dict(identity, offset=offset, count=count, chunk_sha256=sha(body),
                base64=base64.b64encode(body).decode())


def encoded_binding(directory, output, run, plan, digest, config, render_job):
    """Claim completion only after exact encode receipt, scheduler and file identities."""
    # A retry after a released first submission has no first encode receipt.
    keys = [(stage_key(digest, plan['target'], name, config), name) for name in ENCODE_STAGES]
    receipts = [bind_receipt(run, key, digest, name, config) for key, name in keys if receipt_path(run, key).exists()]
    require(receipts, 'No receipted encode')
    manifest_id = file_identity(directory / 'manifest.json', META_CAP, True)
    marker = file_identity(directory / 'encode-complete', META_CAP, True)['body'].decode('ascii').strip()
    require(marker == manifest_id['sha256'], 'Encoder completion hash mismatch')
    manifest = json.loads(manifest_id['body']); s = plan['source']; source = manifest.get('source', {})
    # A directory belongs to the job that wrote it, whichever encode later completed. A first encode that finished
    # its output before Slurm timed it out stays unverified, and the retry's own directory is the one that binds.
    # An encoder frozen before this names no job, so its output binds to the latest receipted encode.
    if 'encode_job' in manifest:
        require(type(manifest['encode_job']) is str, 'Encoded directory names an invalid job')
        matching = [row for row in receipts if row['job_id'] == job(manifest['encode_job'])]
        require(len(matching) == 1, 'Encoded directory was not written by a receipted encode')
        receipt = matching[0]
    else:
        receipt = receipts[-1]
    require(receipt['inputs'] == {'render_job': render_job, 'render_dir': output.as_posix()},
            'Encoder receipt refers to a different render')
    row = scheduler_record(receipt['job_id'])
    require(row[1] == 'COMPLETED' and row[2].rstrip('/') == run.as_posix(), 'Encoder scheduler job not completed')
    require(not (directory / 'encode-failed.json').exists(), 'Encoder failure marker present')
    require(manifest.get('status') == 'validated' and manifest.get('render_config_sha256') == config,
            'Encoder manifest config/status mismatch')
    for name, expected in [('job', s['job_id']), ('path', s['path']), ('sha256', s['sha256']),
                           ('bytes', s['bytes']), ('iteration', s['iteration']), ('cells', s['cells'])]:
        require(source.get(name) == expected, 'Encoder source provenance mismatch')
    variants = manifest.get('variants'); require(isinstance(variants, list) and len(variants) == 2,
                                                'Encoder variant closure mismatch')
    expected = {plan['target'] + '-4k.mp4', plan['target'] + '-1080p.mp4'}
    require({v.get('filename') for v in variants} == expected, 'Encoder variant names mismatch')
    for v in variants:
        require(file_identity(directory / v['filename'], VIDEO_CAP) ==
                {'bytes': v['size_bytes'], 'sha256': v['sha256']}, 'Encoded video identity mismatch')
    known = {row['name']: row['sha256'] for row in plan['files']}
    encoder = manifest.get('encoder_package_sha256', {})
    require(isinstance(encoder, dict) and {'encode.sh', 'encode_video.py', 'manifest.json'} <= set(encoder)
            and all(name in known and known[name] == value for name, value in encoder.items()),
            'Encoder runtime package mismatch')
    return {'state': 'verified-complete', 'encode_job': receipt['job_id'], 'manifest_sha256': marker}


def inventory(r, run, plan, digest):
    stage_name = r['stage']; require(stage_name in ('preview', 'render'), 'Inventory requires preview/render stage')
    key = stage_key(digest, plan['target'], stage_name, r.get('config_sha256'), auto=plan.get('auto_accept') is True)
    receipt = bind_receipt(run, key, digest, stage_name, r.get('config_sha256'))
    require(r['job_id'] == receipt['job_id'], 'Inventory job differs from receipt')
    output = clean_path(run / (stage_name + '-' + receipt['job_id']))
    entries, encoded = [], []
    count = 0
    def add(path, name):
        nonlocal count
        count += 1; require(count <= 1024, 'Output inventory exceeds entry bound')
        try: cap = artifact_cap(name)
        except OperatorError: return
        path = clean_path(path); info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= cap,
                'Inventory artifact is not a bounded unique regular file')
        entries.append({'artifact': name, 'bytes': info.st_size})
    # Gallery names (including optional full-car-context) use shared artifact_cap
    # for inventory and fetch; legacy seven-view outputs remain retrievable.
    # Only one explicit output directory and one allowlisted level; no broad remote traversal.
    children = list(islice(output.iterdir(), 1025)); require(len(children) <= 1024, 'Output inventory exceeds entry bound')
    for path in sorted(children):
        name = path.name
        if name in ('frames', 'gallery', 'stills', 'viewer-images', 'monitoring') or re.fullmatch(r'encoded-[A-Za-z0-9_-]{1,80}', name):
            clean_path(path); require(path.is_dir(), 'Inventory child must be a directory')
            files = list(islice(path.iterdir(), 1025 - count)); require(len(files) <= 1024 - count, 'Output inventory exceeds entry bound')
            for child in sorted(files): add(child, name + '/' + child.name)
            if name.startswith('encoded-'):
                state = {'directory': name, 'state': 'incomplete-or-unverified'}
                if stage_name == 'render':
                    try:
                        state.update(encoded_binding(path, output, run, plan, digest,
                                                     file_identity(output / 'render-config.json', META_CAP)['sha256'] if plan.get('auto_accept') else r.get('config_sha256'), receipt['job_id']))
                    except (OperatorError, FileNotFoundError, KeyError, UnicodeError, json.JSONDecodeError):
                        pass  # Explicitly diagnostic until every independent binding is established.
                encoded.append(state)
        else:
            add(path, name)
    return {'job_id': receipt['job_id'], 'artifacts': entries, 'encoded': encoded,
            'artifact_identities': 'sizes only; each fetch independently verifies full SHA256 and stable identity'}


def requested_hours(script):
    text = file_identity(script, PACKAGE_CAP, True)['body'].decode('utf8')
    def one(pattern):
        matches = re.findall(pattern, text, re.M)
        require(len(matches) == 1, 'Explicit bounded scheduler resources required')
        return matches[0]
    cpus = int(one(r'^#SBATCH --cpus-per-task=(\d+)$'))
    memory = int(one(r'^#SBATCH --mem=(\d+)G$'))
    hours, minutes, seconds = map(int, one(r'^#SBATCH --time=(\d+:\d+:\d+)$').split(':'))
    require(cpus > 0 and memory > 0 and 0 <= minutes < 60 and 0 <= seconds < 60, 'Invalid resource request')
    return max(cpus, memory / 3.9) * (hours + minutes / 60 + seconds / 3600)


def accept(r, run, plan, digest):
    require(plan.get('auto_accept') is True, 'Automatic package required')
    output, config = complete_output(run, plan, digest, 'render', job(r['job_id']))
    require(file_identity(output / 'machine-accepted', 128, True)['body'].decode('ascii').strip() == config, 'Machine acceptance missing or stale')
    if plan['target'] in STILLS:
        manifest = read_json(output / 'stills-manifest.json')
        inventory = read_json(output / 'streamline-inventory.json')
        require(manifest['config_sha256'] == config and manifest['mode'] == 'render' and
                1 <= inventory['count'] <= 100 and len(manifest['images']) == inventory['count'] * 4,
                'Stills count/config mismatch')
        for image in manifest['images']:
            artifact_cap(image['name'])
            require(file_identity(output / image['name'], IMAGE_CAP) ==
                    {'sha256': image['sha256'], 'bytes': image['bytes']}, 'Stills identity mismatch')
    elif plan['target'] in BOTTOM_STILLS and read_json(output / 'stills-manifest.json').get('images') == []:
        # A rear wing still whose sim has no rear wing, or a radiator still whose sim has no radiator face: no image, a result
        # bound to this plan's source and target.
        manifest, result = read_json(output / 'stills-manifest.json'), read_json(output / 'render-config.json')
        s = plan['source']
        skip, key = SINGLE_STILL_SKIPS.get(plan['target'], (None, None))
        require(skip is not None and manifest == {'schema': 1, 'config_sha256': config, 'mode': 'render', 'images': [], 'skip': skip},
                'Only a rear wing or radiator still may end without an image')
        detail = result.get(key)
        require(result.get('result') == skip and isinstance(detail, dict) and detail.get('found') is False and result.get('sweep_id') == plan['target']
                and [result.get(k) for k in ('source_sha256', 'source_job', 'iteration', 'cells')] == [s['sha256'], s['job_id'], s['iteration'], s['cells']],
                'Skip is not bound to this source')
        reply = {'config_sha256': config, 'run_dir': run.as_posix(), 'render_dir': output.as_posix(), 'skip': skip, 'skip_source_sha256': s['sha256']}
        if plan['target'] in RADIATOR_STILLS:
            reason = detail.get('reason')
            require(isinstance(reason, str) and 0 < len(reason) <= 2000, 'Radiator skip must give its reason')
            reply['reason'] = reason[:500]
        return reply
    elif plan['target'] in BOTTOM_STILLS:
        manifest = read_json(output / 'stills-manifest.json')
        require(manifest['config_sha256'] == config and manifest['mode'] == 'render' and
                [image['name'] for image in manifest['images']] == [single_still_image(plan['target'])], 'Bottom still count/config mismatch')
        image = manifest['images'][0]
        require(file_identity(output / single_still_image(plan['target']), IMAGE_CAP) == {'sha256': image['sha256'], 'bytes': image['bytes']},
                'Stills identity mismatch')
        # Skin friction contract: the colour drawn must be what render-config and the contract say (stills bypass the encoder).
        contract = read_json(run / ('contracts/' + plan['target'] + '.json'))
        if isinstance(contract.get('surface'), dict) and contract['surface'].get('skin_friction'):
            require(require_skin_friction_still(contract, read_json(output / 'render-config.json'), image), 'Skin friction still not checked')
    elif plan['target'] in CP_SWEEP:
        # A sim without the saved Cp plot completes as skipped with its reason: no files, nothing to publish or retry.
        manifest = read_json(output / CP_MANIFEST)
        require(manifest['config_sha256'] == config and manifest['mode'] == 'render' and manifest['status'] in ('available', 'skipped'),
                'Cp sweep manifest/config mismatch')
        names = [row['name'] for row in manifest['files']]
        if manifest['status'] == 'skipped':
            reason = manifest.get('reason')
            require(names == [] and isinstance(reason, str) and 0 < len(reason) <= 500, 'Skipped Cp sweep must give a reason and no files')
            # Bound to the source it was decided for (complete_output checked it against the plan): the collector keeps it final
            # for that source only.
            return {'config_sha256': config, 'run_dir': run.as_posix(), 'render_dir': output.as_posix(), 'cp_sweep': 'skipped', 'reason': reason,
                    'skip_source_sha256': plan['source']['sha256']}
        require(names == [CP_STATIONS, CP_REFERENCE], 'Cp sweep files mismatch')
        for row in manifest['files']:
            require(file_identity(output / row['name'], artifact_cap(row['name'])) == {'sha256': row['sha256'], 'bytes': row['bytes']},
                    'Cp sweep identity mismatch')
        return {'config_sha256': config, 'run_dir': run.as_posix(), 'render_dir': output.as_posix(), 'cp_sweep': 'available'}
    else:
        contract = read_json(run / ('contracts/' + plan['target'] + '.json'))
        expected = {'frame-%04d.png' % i for i in range(contract['frames'])}
        require({p.name for p in (output / 'frames').iterdir()} == expected, 'Rendered frame count mismatch')
        for name in expected:
            require((output / 'frames' / name).stat().st_size > 57, 'Rendered frame missing')
    return {'config_sha256': config, 'run_dir': run.as_posix(), 'render_dir': output.as_posix()}


def missing_is_final(message, operation, *args):
    """Run ``operation``; a missing file becomes a final OperatorError with ``message``.

    Only for operations whose missing files can't appear later: stage reads a completed
    source (and runs once; later attempts only inspect), and accept reads the output of a
    COMPLETED render. Anywhere else (inspect, recover, status, fetch) a missing file may
    still appear, so it stays an unresolved outcome that the caller repeats.
    """
    try:
        return operation(*args)
    except FileNotFoundError:
        raise OperatorError(message) from None


def execute(r):
    os.umask(0o077)
    plan, digest, run = location(r)
    op = r['operation']
    if op == 'stage':
        return missing_is_final('A completed source or package file is missing on Fir; nothing was submitted',
                                stage, r, plan, digest, run)
    inspect(run, plan, digest)
    if op == 'inspect':
        require(read_json(run / 'stage-complete.json') == {'digest': digest, 'test_only': True},
                'Staging unresolved')
        return {'digest': digest, 'run_dir': run.as_posix(), 'test_only': True}
    if op == 'accept':
        return missing_is_final('Completed render output is missing on Fir (receipt, output, acceptance marker or frames)',
                                accept, r, run, plan, digest)
    if op == 'submit':
        return submit(r, run, plan, digest)
    if op == 'recover':
        return recover(r, run, plan, digest)
    if op == 'check-unsubmitted':
        return check_unsubmitted(r, run, plan, digest)
    if op == 'billing':
        key = stage_key(digest, plan['target'], r['stage'], r.get('config_sha256'), auto=plan.get('auto_accept') is True)
        receipt = bind_receipt(run, key, digest, r['stage'], r.get('config_sha256'))
        return {'job_id': receipt['job_id'], 'billed_core_hours': billed_core_hours(receipt, run)}
    if op == 'status':
        key = stage_key(digest, plan['target'], r['stage'], r.get('config_sha256'), auto=plan.get('auto_accept') is True)
        receipt = bind_receipt(run, key, digest, r['stage'], r.get('config_sha256'))
        row = scheduler_record(receipt['job_id'])
        require(row[2].rstrip('/') == run.as_posix(), 'Scheduler work directory changed')
        return {'job_id': row[0], 'state': row[1], 'run_dir': run.as_posix()}
    if op in ('fetch-info', 'fetch-chunk'):
        return fetch(r, run, plan, digest)
    if op == 'inventory':
        return inventory(r, run, plan, digest)
    raise ValueError('Unsupported operation')
