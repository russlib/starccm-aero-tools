"""Immutable package/input checks. Prepared jobs only; no remote commands."""
import hashlib
from datetime import datetime, timezone
import json
import math
import os
import re
import stat
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parent


def same_json(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def output_lineage(path):
    """Best-effort final-save hash, independent of numerical completion guards."""
    result = dict(output_name=path.name, output_sha256=None)
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            result['output_sha256_reason'] = 'not-regular-file'
            return result
        started = time.monotonic()
        sha = digest(path)
        result.update(output_sha256_seconds=time.monotonic() - started, output_sha256_bytes=before.st_size)
        after = path.lstat()
        identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if identity(before) != identity(after):
            result['output_sha256_reason'] = 'file-changed'
        else:
            result['output_sha256'] = sha
    except FileNotFoundError:
        result['output_sha256_reason'] = 'file-missing'
    except (OSError, ValueError):
        result['output_sha256_reason'] = 'hash-unavailable'
    return result


def atomic_json(path, payload):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(payload, sort_keys=True, allow_nan=False)+'\n', encoding='utf-8')
    os.replace(temporary, path)


def identity(path, plan, timing_path=None):
    if path.is_symlink() or not path.is_file():
        raise SystemExit('Input must be a regular non-symlink file')
    before = path.stat()
    if before.st_size != plan['source']['size_bytes']:
        raise SystemExit('Input identity mismatch')
    started = time.monotonic()
    sha = digest(path)
    seconds = time.monotonic() - started
    if sha != plan['source']['sha256']:
        raise SystemExit('Input identity mismatch')
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise SystemExit('Input changed during verification')
    if timing_path is not None:
        try:
            timing_stream = timing_path.open('x', encoding='utf-8')
        except FileExistsError:
            timing_stream = timing_path.with_name(timing_path.stem+'.after.json').open('x', encoding='utf-8')
        with timing_stream:
            timing_stream.write(json.dumps(dict(sha256_seconds=seconds, sha256_bytes=before.st_size),
                                           sort_keys=True, allow_nan=False)+'\n')
    return dict(sha256=sha, size_bytes=before.st_size, mtime_ns=before.st_mtime_ns)


def inspected_run_contract(plan):
    state = plan.get('saved_state', {})
    integer = lambda value: type(value) is int and value >= 0
    sha = lambda value: isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value)
    if (state.get('schema') != 1 or state.get('star_build') != '20.04.007-R8'
            or state.get('source_sha256') != plan['source']['sha256']
            or not integer(state.get('saved_iteration')) or not integer(state.get('cells'))
            or type(state.get('initialized')) is not bool or not sha(state.get('compatibility_sha256'))
            or type(state.get('physics_ready')) is not bool
            or state.get('helper_sha256') != digest(ROOT/'SavedStateContract.java')):
        raise SystemExit('Saved-state contract/build/source/helper mismatch')
    if state['cells'] > 0 and (state.get('representation_name') != 'Volume Mesh'
            or not re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_.$]*', state.get('representation_class', ''))):
        raise SystemExit('Saved volume representation mismatch')
    mode, policy = plan['mode'], plan.get('solution_policy')
    start, target, additional = plan.get('start_iteration'), plan.get('target_iterations'), plan.get('additional_iterations')
    if not all(integer(value) for value in (start, target, additional)):
        raise SystemExit('Invalid iteration contract')
    if mode == 'mesh-only':
        if policy != 'none' or (start, target, additional) != (0, 0, 0) or plan.get('iteration_request') is not None:
            raise SystemExit('Invalid mesh-only policy')
    else:
        request = plan.get('iteration_request') or {}
        if (mode not in ('solve', 'mesh-solve') or policy not in ('fresh', 'resume') or not state['physics_ready']
                or mode == 'mesh-solve' and policy != 'fresh'
                or mode == 'solve' and state['cells'] <= 0
                or policy == 'resume' and state['saved_iteration'] == 0 and not state['initialized']
                or start != (state['saved_iteration'] if policy == 'resume' else 0)
                or not 1 <= target <= 10000000 or additional < 1 or start + additional != target
                or request.get('kind') not in ('absolute', 'additional')
                or request.get('value') != (target if request.get('kind') == 'absolute' else additional)):
            raise SystemExit('Run policy or iteration arithmetic mismatch')


def fir_request_contract(plan):
    if (plan.get('preflight_location') != 'fir'
            or any(plan.get(key, 'missing') is not None for key in
                   ('saved_state', 'start_iteration', 'target_iterations', 'additional_iterations'))
            or plan.get('mesh_operations') != []):
        raise SystemExit('Fir plan must contain unresolved native state and operations')
    mode, policy, request = plan.get('mode'), plan.get('solution_policy'), plan.get('iteration_request')
    if mode == 'mesh-only':
        if policy != 'none' or request is not None:
            raise SystemExit('Invalid mesh-only Fir request')
    elif (mode not in ('solve', 'mesh-solve') or policy not in ('fresh', 'resume')
          or mode == 'mesh-solve' and policy != 'fresh'
          or not isinstance(request, dict) or set(request) != {'kind', 'value'}
          or request['kind'] not in ('absolute', 'additional')
          or type(request['value']) is not int or not 1 <= request['value'] <= 10000000):
        raise SystemExit('Invalid Fir policy or iteration request')


def cutoff_requested(plan):
    # Opt-in, single-run switch: absent means off; present only as true on mesh-solve.
    if 'remove_cutoff_cells' not in plan:
        return False
    if plan['remove_cutoff_cells'] is not True or plan.get('mode') != 'mesh-solve':
        raise SystemExit('Cut-off cell removal applies only to mesh-solve plans')
    return True


def cutoff_evidence(out, generated_cells, final_cells):
    path = out/'cutoff-cells.json'
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise SystemExit('Cut-off cell removal evidence is missing or invalid')
    try:
        evidence = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise SystemExit('Cut-off cell removal evidence is unreadable') from None
    if not isinstance(evidence, dict):
        raise SystemExit('Cut-off cell removal evidence mismatch')
    removed = evidence.get('removed')
    if (evidence.get('schema') != 1 or evidence.get('state') != 'removed' or not isinstance(removed, list)
            or type(evidence.get('pieces')) is not int or evidence['pieces'] != len(removed) or evidence['pieces'] > 20
            or type(evidence.get('cells')) is not int or not 0 <= evidence['cells'] <= 5000
            or not all(cutoff_piece(row) for row in removed)
            or sum(row['cells'] for row in removed) != evidence['cells']):
        raise SystemExit('Cut-off cell removal evidence mismatch')
    # The mesh as generated, less the removed cells, must be the mesh that was solved.
    if (type(generated_cells) is int and type(final_cells) is int
            and generated_cells - evidence['cells'] != final_cells):
        raise SystemExit('Cut-off cell removal does not account for the cell count change')


def cutoff_piece(row):
    # A removed piece is under 1000 cells and every boundary face it had is on a wall.
    if not isinstance(row, dict) or type(row.get('cells')) is not int or not 0 < row['cells'] < 1000:
        return False
    boundaries = row.get('boundaries')
    if not isinstance(boundaries, list) or not boundaries:
        return False
    for boundary in boundaries:
        if (not isinstance(boundary, dict) or not isinstance(boundary.get('name'), str)
                or not isinstance(boundary.get('type'), str)
                or type(boundary.get('faces')) is not int or boundary['faces'] < 0):
            return False
        if boundary['faces'] > 0 and boundary['type'] != 'WallBoundary':
            return False
    return sum(boundary['faces'] for boundary in boundaries) > 0


def run_contract(plan):
    if plan.get('preflight_location') not in (None, 'fir'):
        raise SystemExit('Unknown preflight location')
    cutoff_requested(plan)
    if plan.get('preflight_location') == 'fir':
        fir_request_contract(plan)
    else:
        inspected_run_contract(plan)


def native_preflight_contract(plan, out):
    fir_request_contract(plan)
    path = out/'preflight.json'
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise SystemExit('Native preflight evidence is missing or invalid')
    try:
        evidence = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise SystemExit('Native preflight evidence is unreadable') from None
    helper_sha = digest(ROOT/'SavedStateContract.java')
    if (type(evidence.get('schema')) is not int or evidence['schema'] != 1 or evidence.get('state') != 'passed'
            or evidence.get('plan_id') != plan['id'] or evidence.get('input_sha256') != plan['source']['sha256']
            or evidence.get('star_build') != '20.04.007-R8' or evidence.get('helper_sha256') != helper_sha
            or evidence.get('mode') != plan['mode'] or evidence.get('solution_policy') != plan['solution_policy']
            or not same_json(evidence.get('iteration_request'), plan['iteration_request'])):
        raise SystemExit('Native preflight plan/source/build/helper/request mismatch')
    operations = evidence.get('mesh_operations')
    if (not isinstance(operations, list) or len(operations) > 20
            or any(not isinstance(name, str) or not 1 <= len(name) <= 128 or name != name.strip()
                   or any(ord(char) < 32 or ord(char) == 127 for char in name) for name in operations)
            or len(set(operations)) != len(operations)
            or (plan['mode'] == 'solve' and operations != [])
            or (plan['mode'] != 'solve' and not operations)):
        raise SystemExit('Native mesh-operation evidence mismatch')
    resolved = {**plan, **{key: evidence.get(key) for key in
                ('saved_state', 'start_iteration', 'target_iterations', 'additional_iterations', 'mesh_operations')}}
    state = resolved['saved_state']
    if (not isinstance(state, dict) or type(state.get('compatibility_entries')) is not int
            or not 3 <= state['compatibility_entries'] <= 2000
            or type(state.get('schema')) is not int or state['schema'] != 1
            or type(state.get('saved_iteration')) is not int or not 0 <= state['saved_iteration'] <= 2147483647
            or type(state.get('cells')) is not int or not 0 <= state['cells'] <= 9007199254740991
            or not isinstance(state.get('representation_name'), str)
            or not isinstance(state.get('representation_class'), str)
            or (state['representation_name'] != '' or state['representation_class'] != '')
            and (state['representation_name'] != 'Volume Mesh'
                 or not re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_.$]*', state['representation_class']))):
        raise SystemExit('Native saved-state evidence mismatch')
    # The same inspected-state arithmetic rules now operate on getter-only native evidence.
    inspected_run_contract(resolved)
    request = plan['iteration_request']
    if request is not None and type(request['value']) is not int:
        raise SystemExit('Native iteration request is invalid')
    return resolved


def parameter_properties(plan, actual):
    # Hash the exact canonical UTF-8 bytes prepared by Node, then compare their
    # decoded content with the reviewed plan. Never interpolate names into code.
    import base64
    overrides = plan.get('overrides', [])
    encoded = actual.get('parameters.canonical.base64')
    if encoded is None and 'overrides' not in plan:
        return {}  # legacy package with no parameter preparation
    try:
        raw = base64.b64decode(encoded, validate=True)
        decoded = json.loads(raw)
    except (ValueError, TypeError):
        raise SystemExit('Invalid canonical parameter payload') from None
    sha = hashlib.sha256(raw).hexdigest()
    study = plan.get('study_id')
    correction = plan.get('correct_coefficient_reference_velocity', False)
    if (not isinstance(overrides, list) or len(overrides) > 32 or not same_json(decoded, overrides)
            or plan.get('parameters_sha256') != sha
            or study is not None and not re.fullmatch(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}', study)
            or overrides and study is None or type(correction) is not bool):
        raise SystemExit('Parameter plan/hash/study mismatch')
    expected = {'study_id': study or '', 'parameters_sha256': sha,
                'parameters.canonical.base64': encoded,
                'coefficient.reference.velocity.correct': 'true' if correction else 'false',
                'parameter.count': str(len(overrides))}
    names = set()
    for index, row in enumerate(overrides):
        if (not isinstance(row, dict) or set(row) != {'name', 'kind', 'value', 'units'}
                or not isinstance(row['name'], str) or not 1 <= len(row['name']) <= 160
                or row['name'] in names or row['kind'] not in ('scalar', 'vector')
                or not isinstance(row['units'], str) or len(row['units']) > 40
                or any(ord(c) < 32 or ord(c) == 127 for c in row['name']+row['units'])):
            raise SystemExit('Invalid parameter override')
        names.add(row['name'])
        values = [row['value']] if row['kind'] == 'scalar' else row['value']
        if (not isinstance(values, list) or len(values) != (1 if row['kind'] == 'scalar' else 3)
                or any(type(v) not in (float, int) or not math.isfinite(v) for v in values)):
            raise SystemExit('Invalid parameter override value')
        prefix = 'parameter.'+str(index)+'.'
        expected[prefix+'name.base64'] = base64.b64encode(row['name'].encode()).decode()
        expected[prefix+'kind'] = row['kind']
        expected[prefix+'units.base64'] = base64.b64encode(row['units'].encode()).decode()
        # JSON number spellings differ across languages; compare values and retain
        # the exact prepared spelling for the full properties inventory check.
        value = actual.get(prefix+'value')
        try:
            if not same_json(json.loads(value), row['value']):
                raise ValueError()
        except (ValueError, TypeError):
            raise SystemExit('Parameter properties value mismatch') from None
        expected[prefix+'value'] = value
    return expected


def wall_seconds(hours):
    # Match run-policy.mjs wallMinutes(hours) * 60: round up to whole minutes (6dp absorbs binary rounding like 4.4*60).
    return math.ceil(round(hours * 60, 6)) * 60


def properties_contract(plan):
    # Java executes this properties file; verify its exact prepared fields agree
    # with the reviewed JSON before launching STAR, not only after completion.
    actual = {}
    for line in (ROOT/'run.properties').read_text(encoding='utf-8').splitlines():
        if not line:
            continue
        key, separator, value = line.partition('=')
        if not separator or key in actual:
            raise SystemExit('Ambiguous run properties')
        actual[key] = value
    parameter_fields = parameter_properties(plan, actual)
    if cutoff_requested(plan):
        parameter_fields['mesh.remove.cutoff.cells'] = 'true'
    request = plan['iteration_request'] or {'kind': 'none', 'value': 0}
    if plan.get('preflight_location') == 'fir':
        expected = {
            'id': plan['id'], 'mode': plan['mode'], 'source.sha256': plan['source']['sha256'],
            'source.bytes': str(plan['source']['size_bytes']), 'checkpoint.every': '100',
            'wall.seconds': str(wall_seconds(plan['resources']['hours'])),
            'solution.policy': plan['solution_policy'], 'iteration.kind': request['kind'],
            'iteration.value': str(request['value']), 'star.build': '20.04.007-R8',
            'state.helper.sha256': digest(ROOT/'SavedStateContract.java'), 'preflight.location': 'fir',
        }
        expected.update(parameter_fields)
        if actual != expected:
            raise SystemExit('Run properties differ from the unresolved Fir plan')
        return
    state = plan['saved_state']
    expected = {
        'id': plan['id'], 'mode': plan['mode'], 'source.sha256': plan['source']['sha256'],
        'source.bytes': str(plan['source']['size_bytes']), 'target.iterations': str(plan['target_iterations']),
        'checkpoint.every': '100', 'wall.seconds': str(wall_seconds(plan['resources']['hours'])),
        'solution.policy': plan['solution_policy'], 'start.iteration': str(plan['start_iteration']),
        'additional.iterations': str(plan['additional_iterations']),
        'iteration.kind': request['kind'], 'iteration.value': str(request['value']),
        'star.build': state['star_build'], 'state.schema': '1', 'state.iteration': str(state['saved_iteration']),
        'state.cells': str(state['cells']), 'state.initialized': 'true' if state['initialized'] else 'false',
        'state.physics.ready': 'true' if state['physics_ready'] else 'false',
        'state.representation.class': state['representation_class'], 'state.representation.name': state['representation_name'],
        'state.compatibility.sha256': state['compatibility_sha256'], 'state.helper.sha256': state['helper_sha256'],
    }
    expected.update(parameter_fields)
    if actual != expected:
        raise SystemExit('Run properties differ from the reviewed plan')


def main():
    mode = sys.argv[1]
    if mode == 'status':
        out = Path(os.environ['FIR_RESULTS'])
        status_file = out/'monitoring/status.json'
        status_file.parent.mkdir(exist_ok=True)
        try:
            data = json.loads(status_file.read_text())
        except (OSError, ValueError):
            data = {'schema_version': 1, 'errors': []}
        success = sys.argv[2] == '0' and (out/'job-complete').is_file()
        data.update(state='finished' if success else 'failed', updated_at=datetime.now(timezone.utc).isoformat())
        if not success:
            data.setdefault('errors', []).append('Job or preserved-input/package/completion validation failed.')
        pending = status_file.with_suffix('.json.tmp')
        pending.write_text(json.dumps(data, allow_nan=False)+'\n')
        os.replace(pending, status_file)
        return
    plan = json.loads((ROOT/'plan.json').read_text(encoding='utf-8'))
    if mode == 'package':
        run_contract(plan)
        properties_contract(plan)
        manifest = json.loads((ROOT/'package-manifest.json').read_text(encoding='utf-8'))
        if manifest['plan_id'] != plan['id']:
            raise SystemExit('Plan identity mismatch')
        for name, sha in manifest['files'].items():
            path = ROOT/name
            if path.parent != ROOT or path.is_symlink() or digest(path) != sha:
                raise SystemExit('Package integrity check failed')
    elif mode == 'input':
        timing = Path(os.environ['FIR_RESULTS'])/'input-hash-timing.json' if os.environ.get('FIR_RESULTS') else None
        print(json.dumps(identity(ROOT/'input.sim', plan, timing), sort_keys=True))
    elif mode == 'copy':
        path = Path(os.environ['FIR_STAGED_INPUT'])
        actual = path.resolve(strict=True)
        temporary = Path(os.environ['SLURM_TMPDIR']).resolve(strict=True)
        if (not actual.is_relative_to(temporary) or actual.parent == temporary or actual.name != 'input.sim'
                or actual.samefile(ROOT/'input.sim') or actual.stat().st_nlink != 1):
            raise SystemExit('Input must be a distinct private node-local copy')
        timing = Path(os.environ['FIR_RESULTS'])/'staged-input-hash-timing.json' if os.environ.get('FIR_RESULTS') else None
        print(json.dumps(identity(path, plan, timing), sort_keys=True))
    elif mode == 'snapshots':
        manifest = json.loads((ROOT/'package-manifest.json').read_text(encoding='utf-8'))
        private = Path(os.environ['FIR_STAGED_INPUT']).resolve().parent
        for name in ('FirRun.java', 'run.properties', 'mesh-operations.txt'):
            if (private/name).is_symlink() or digest(private/name) != manifest['files'][name]:
                raise SystemExit('Private package snapshot mismatch')
    elif mode == 'space':
        # Allow private input, meshed checkpoint, rolling two checkpoints, result,
        # temporary atomic-save replacement, plus cache/output headroom. Quota is separate.
        required = max((plan['resources']['ram_gib'] + 32) * 1024**3, plan['source']['size_bytes'] * 7)
        for folder in sys.argv[2:]:
            if shutil.disk_usage(folder).free < required:
                raise SystemExit('Insufficient free space for input and rolling result checkpoints')
    elif mode == 'complete':
        run_contract(plan)
        properties_contract(plan)
        out = Path(os.environ['FIR_RESULTS'])
        if plan.get('preflight_location') == 'fir':
            plan = native_preflight_contract(plan, out)
        before = json.loads((out/'input.before.json').read_text())
        after = json.loads((out/'input.after.json').read_text())
        if before != after or before.get('sha256') != plan['source']['sha256'] or before.get('size_bytes') != plan['source']['size_bytes']:
            raise SystemExit('Preserved input pre/post evidence mismatch')
        evidence = json.loads((out/'complete.json').read_text())
        if plan.get('preflight_location') == 'fir' and any(not same_json(evidence.get(key), plan[key]) for key in
                ('target_iterations', 'additional_iterations', 'iteration_request', 'mesh_operations')):
            raise SystemExit('Completion differs from native preflight resolution')
        if plan.get('preflight_location') == 'fir' and any(type(evidence.get(key)) is not int for key in
                ('iteration', 'start_iteration', 'saved_iteration')):
            raise SystemExit('Native completion iteration types mismatch')
        expected_file = 'meshed.sim' if plan['mode'] == 'mesh-only' else 'result.sim'
        expected_iteration = 0 if plan['mode'] == 'mesh-only' else plan['target_iterations']
        if (evidence.get('state') != 'completed' or evidence.get('plan_id') != plan['id']
                or evidence.get('input_sha256') != plan['source']['sha256']
                or evidence.get('iteration') != expected_iteration or evidence.get('mode') != plan['mode']
                or evidence.get('solution_policy') != plan['solution_policy']
                or evidence.get('start_iteration') != plan['start_iteration']
                or evidence.get('saved_iteration') != plan['saved_state']['saved_iteration']
                or evidence.get('compatibility_sha256') != plan['saved_state']['compatibility_sha256']
                or evidence.get('star_build') != plan['saved_state']['star_build']
                or type(evidence.get('cells')) is not int or evidence['cells'] <= 0
                or evidence.get('file') != expected_file or evidence.get('quality_accepted') is not False):
            raise SystemExit('Runtime completion evidence mismatch')
        if plan['mode'] == 'solve' and evidence['cells'] != plan['saved_state']['cells']:
            raise SystemExit('Saved-mesh solve changed the reviewed cell count')
        if plan['mode'] != 'solve':
            mesh = json.loads((out/'mesh-summary.json').read_text())
            if (mesh.get('operations') != plan['mesh_operations'] or mesh.get('quality_accepted') is not False
                    or mesh.get('input_sha256') != plan['source']['sha256'] or mesh.get('iteration') != 0):
                raise SystemExit('Mesh checkpoint evidence mismatch')
        if cutoff_requested(plan):
            cutoff_evidence(out, mesh.get('cells'), evidence['cells'])
        result = out/expected_file
        if result.is_symlink() or not result.is_file() or result.stat().st_size < 1:
            raise SystemExit('Completed result file is missing')
        recorded = dict(evidence)
        evidence.update(result_bytes=result.stat().st_size, source_guard_passed=True)
        # The staged input was checksum-verified before STAR opened it; the
        # completion input_sha256 must match that source above. Hash only the
        # final result, never alternating checkpoints or an intermediate mesh.
        # A ~28 GiB save can take a minute or two to hash on Fir scratch.
        evidence.pop('output_sha256_reason', None)
        lineage = output_lineage(result)
        evidence.update(lineage)
        # job-complete is the authority and is written first, exactly as before
        # plus lineage. Mirroring lineage into the runtime records is optional:
        # a failure there can never suppress job-complete or fail the job.
        atomic_json(out/'job-complete', evidence)
        mirrors = [(out/'complete.json', recorded)]
        if plan['mode'] == 'mesh-only':
            mirrors.append((out/'mesh-summary.json', mesh))
        for path, payload in mirrors:
            try:
                payload.pop('output_sha256_reason', None)
                payload.update(lineage)
                atomic_json(path, payload)
            except (OSError, ValueError):
                continue
    else:
        raise SystemExit('Unknown guard mode')


if __name__ == '__main__':
    main()
