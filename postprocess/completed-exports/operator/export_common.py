"""Shared, dependency-free export operator validation. No network or compute calls."""
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat

# Fir accounts the chain may stage under, or read a completed source from.
# Each account's work root is /scratch/<user>/aero. The staging account is
# chosen explicitly at prepare time and then recorded in the state's run_dir.
FIR_USERS = ('cfdops', 'cfdreader')
SOURCE_ROOTS = tuple('/scratch/' + user + '/aero' for user in FIR_USERS)
# Staging work roots by account (production equals SOURCE_ROOTS; tests substitute).
WORK_ROOTS = dict(zip(FIR_USERS, SOURCE_ROOTS))
CHUNK = 1024 * 1024
PACKAGE_CAP = 4 * CHUNK
META_CAP = 4 * CHUNK
IMAGE_CAP = 64 * CHUNK
VIDEO_CAP = 2 * 1024**3
FIELDS = {'pressure-x', 'pressure-y', 'pressure-z', 'vorticity-x', 'velocity-x', 'velocity-y', 'velocity-z', 'streamline-stills',
          'streamline-stills-velocity', 'bottom-stills-pressure', 'bottom-stills-wall-shear-stress',
          'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress',
          'rear-stills-rear-wing-pressure', 'rear-stills-rear-wing-wall-shear-stress', 'cp-sweep', 'radiator-stills-upstream-pressure'}
STILLS = {'streamline-stills', 'streamline-stills-velocity'}
# #216: one still from below per saved surface scalar; no streamline inventory and no encoder. The rear wing variants
# (the team, 2026-11-26/27) are the same still with only the rear wing shown, from below or from behind.
REAR_STILLS = {'rear-stills-rear-wing-pressure', 'rear-stills-rear-wing-wall-shear-stress'}
# The radiator's upstream face, square-on (the team, 2026-12-02): one image, from upstream of the face.
RADIATOR_STILLS = {'radiator-stills-upstream-pressure'}
BOTTOM_STILLS = {'bottom-stills-pressure', 'bottom-stills-wall-shear-stress',
                 'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress', *REAR_STILLS, *RADIATOR_STILLS}
BOTTOM_IMAGE = 'stills/bottom-minus-z.png'
BEHIND_IMAGE = 'stills/rear-minus-x.png'
RADIATOR_IMAGE = 'stills/radiator-upstream.png'
# The rear wing stills. A sim with no rear wing ends their job with this result and no image: a skip, not a failure.
REAR_WING_STILLS = {'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress', *REAR_STILLS}
REAR_WING_SKIP = 'no rear wing found'
# A sim with no radiator region, or no usable upstream face, ends the radiator still's job this way.
RADIATOR_SKIP = 'no radiator face found'
# The single stills that may end with no image: their skip text and the render-config.json key that holds found=false.
SINGLE_STILL_SKIPS = {**{t: (REAR_WING_SKIP, 'rear_wing') for t in REAR_WING_STILLS}, **{t: (RADIATOR_SKIP, 'radiator') for t in RADIATOR_STILLS}}


def single_still_image(target):
    """The one image a single-still target (BOTTOM_STILLS) writes: from below, from behind for REAR_STILLS, or the radiator face."""
    require(target in BOTTOM_STILLS, 'Not a single-still target')
    return RADIATOR_IMAGE if target in RADIATOR_STILLS else BEHIND_IMAGE if target in REAR_STILLS else BOTTOM_IMAGE
# Cp vs x at every y station of the saved Cp plot: a data file and STAR's reference export, no image and no encoder.
CP_SWEEP = {'cp-sweep'}
CP_STATIONS = 'cp-sweep-stations.json'
CP_REFERENCE = 'cp-sweep-reference.csv'
CP_MANIFEST = 'cp-sweep-manifest.json'
# A full-domain car at the 400-station maximum stays well inside this.
CP_DATA_CAP = 16 * CHUNK
# Every encoder-free target: a stage with an encoder is refused for these.
NO_ENCODER = STILLS | BOTTOM_STILLS | CP_SWEEP
BASE = {'job.sh', 'source_guard.py', 'run_render.py', 'resource_usage.py',
        'encode.sh', 'encode_video.py', 'manifest.json'}
# The second encode of a finished render has its own stage: its own key, claim, receipt and job name.
ENCODE_STAGES = ('encode', 'encode-retry')
METADATA = {'allocation.json', 'render-config.json', 'render-config.sha256', 'effective-fill.json', 'display-mode-after-print.json',
            'frame-budget-stop.json', 'source.before.json', 'source.after.json', 'staged-copy.json',
            'staged-copy.after.json', 'job-complete', 'preview-complete',
            'render-complete', 'frames.csv', 'frame-metadata.csv', 'package.sha256', 'executed-package.sha256',
            'artifact-validation.json', 'validation.json', 'encode-complete',
            'encode-manifest.json', 'encoding-manifest.json', 'manifest.json',
            'quantity-metadata.txt', 'saved-scene-metadata.txt', 'pressure-axis-bounds.txt',
            'streamline-inventory.json', 'stills-manifest.json', 'cp-sweep-manifest.json', 'cp-sweep-reference.csv',
            'saved-plane-metadata.json', 'gallery-view-entries.json', 'gallery-failures.json', 'private-session-policy.json',
            'resource-summary.json', 'monitoring/resource-usage.json', 'monitoring/resources.json',
            'monitoring/resource-guard.json'}


class OperatorError(ValueError):
    """Validation error whose fixed operator-authored message is safe to display."""


def require(ok, message):
    if not ok:
        raise OperatorError(message)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def job(value):
    require(isinstance(value, str) and re.fullmatch('[1-9][0-9]{0,17}', value), 'Invalid job ID')
    return value


def hash_value(value):
    require(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value), 'Invalid SHA256')
    return value


def relative(value):
    require(isinstance(value, str) and len(value) <= 240 and value, 'Invalid relative path')
    p = PurePosixPath(value)
    require(not p.is_absolute() and p.as_posix() == value and
            all(re.fullmatch('[A-Za-z0-9_.-]+', part) and part not in ('.', '..')
                for part in p.parts), 'Unsafe relative path')
    return value


def fir_user(value):
    require(isinstance(value, str) and value in FIR_USERS,
            'Fir account must be one of: ' + ', '.join(FIR_USERS))
    return value


def work_root(user):
    return WORK_ROOTS[fir_user(user)]


def run_dir_user(run_dir):
    """Staging account whose work root is exactly the parent of a run directory."""
    require(isinstance(run_dir, str) and 0 < len(run_dir) < 1000, 'Unsafe export directory')
    owners = [user for user in FIR_USERS if Path(run_dir).parent == Path(WORK_ROOTS[user])]
    require(len(owners) == 1, 'Export directory is outside every allowlisted account work root')
    return owners[0]


def source_user(value):
    """Fir account owning a source path, from its /scratch/<user>/aero/... root.

    Published media are keyed by this owner (the website's sourceOwner
    mirrors it), never by the staging account.
    """
    require(isinstance(value, str) and len(value) < 1000, 'Source must be an explicit aero scratch path')
    owners = [user for user, root in zip(FIR_USERS, SOURCE_ROOTS) if value.startswith(root + '/')]
    require(len(owners) == 1, 'Source must be an explicit aero scratch path')
    require(all(re.fullmatch('[A-Za-z0-9_.-]+', p) and p not in ('.', '..')
                for p in value.split('/')[1:]), 'Unsafe absolute path')
    return owners[0]


def absolute(value):
    source_user(value)
    return value


def validate_plan(plan):
    require(isinstance(plan, dict) and plan.get('schema') == 1, 'Invalid plan schema')
    kind, target, source = plan.get('kind'), plan.get('target'), plan.get('source')
    require((kind == 'field' and target in FIELDS) or (kind == 'mesh' and target == 'mesh-x'),
            'Unsupported kind/target')
    require(isinstance(source, dict), 'Missing explicit source provenance')
    require(set(source) == {'job_id', 'path', 'sha256', 'bytes', 'iteration', 'cells'} |
            ({'type'} if kind == 'mesh' else set()), 'Unexpected source provenance fields')
    job(source.get('job_id')); absolute(source.get('path')); hash_value(source.get('sha256'))
    for key in ('bytes', 'iteration', 'cells'):
        require(type(source.get(key)) is int and source[key] >= (0 if key == 'iteration' else 1),
                'Invalid source ' + key)
    require(source['bytes'] <= 1024**5 and source['iteration'] <= 2**31 - 1 and source['cells'] <= 10**12,
            'Source provenance exceeds bounds')
    require(kind != 'field' or source['iteration'] > 0, 'Field source requires completed solution')
    suffix = '/results/' + source['job_id'] + ('/result.sim' if kind == 'field' else '/meshed.sim')
    require(source['path'].endswith(suffix) or
            (kind == 'mesh' and source['path'].endswith('/input.sim')), 'Source kind/path mismatch')
    if kind == 'mesh':
        require(source['iteration'] == 0 and
                ((source.get('type') == 'meshed' and source['path'].endswith(suffix)) or
                 (source.get('type') == 'shared-coarse-input' and source['job_id'] == '65070578' and
                  source['path'].endswith('/input.sim'))), 'Explicit mesh source type/path mismatch')
    if kind == 'mesh' and 'gallery_view_ids' in plan:
        require(plan['gallery_view_ids'] == ['front-wing', 'rear-wing', 'undertray', 'bodywork',
                'suspension', 'chassis-tubes', 'driver', 'full-car-context'], 'Invalid new mesh gallery contract')
    if 'auto_accept' in plan:
        require(kind == 'field' and plan['auto_accept'] is True and type(plan.get('automatic_attempt', 0)) is int and 0 <= plan.get('automatic_attempt', 0) <= 9,
                'Invalid automatic media attempt')
    rows = plan.get('files')
    require(isinstance(rows, list) and 1 <= len(rows) <= 16, 'Invalid runtime closure')
    required = BASE | ({'ExportResultSweep4K.java', 'contracts/' + target + '.json'}
                       if kind == 'field' else {'ExportMeshGallerySweep.java', 'validate_output.py'})
    names = []
    for row in rows:
        require(isinstance(row, dict) and set(row) == {'name', 'bytes', 'sha256'}, 'Invalid file row')
        names.append(relative(row['name'])); hash_value(row['sha256'])
        require(type(row['bytes']) is int and 0 < row['bytes'] <= PACKAGE_CAP, 'Invalid runtime size')
    require(len(set(names)) == len(names) and set(names) == required, 'Runtime closure not allowlisted')
    require(sum(r['bytes'] for r in rows) <= PACKAGE_CAP, 'Package exceeds bound')
    return plan


def clean_path(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve(strict=True) == path, 'Symlink or redirected path')
    return path


def stat_token(s):
    # Windows Python exposes different ctime semantics for stat versus fstat.
    # Fir/POSIX retains change-time protection, including chmod/mtime-reset edits.
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns,
            s.st_ctime_ns if os.name != 'nt' else 0, s.st_nlink]


def file_identity(path, cap, include_body=False, include_token=False):
    path = clean_path(path)
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 <= before.st_size <= cap,
            'Expected bounded unique regular file')
    digest = hashlib.sha256(); blocks = []
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        require((opened.st_dev, opened.st_ino) == (before.st_dev, before.st_ino), 'File changed opening')
        size = 0
        for block in iter(lambda: stream.read(CHUNK), b''):
            size += len(block); require(size <= cap, 'File grew beyond bound'); digest.update(block)
            if include_body:
                blocks.append(block)
        after_fd = os.fstat(stream.fileno())
    after = path.lstat()
    require(stat_token(before) == stat_token(after_fd) == stat_token(after), 'File changed during read')
    result = {'bytes': size, 'sha256': digest.hexdigest()}
    if include_token:
        result['token'] = stat_token(after)
    if include_body:
        result['body'] = b''.join(blocks)
    return result


def require_skin_friction_still(contract, config, image):
    """A wall shear still under the skin friction contract (field/builder.py WALL_SHEAR_SKIN_FRICTION): stills bypass the
    encoder, so the colour the displayer actually drew (read back after the print, the stills manifest image's colour, beside
    its SHA-256) must be the contract's, and both it and the image entry must agree with render-config, whose references must
    be present and positive. Returns False for any other contract (earlier Pa wall shear packages, pressure stills)."""
    surface = contract.get('surface') if isinstance(contract, dict) else None
    if not isinstance(surface, dict) or not surface.get('skin_friction'):
        return False
    positive = lambda v: type(v) in (int, float) and math.isfinite(v) and v > 0
    refs, drawn = config.get('skin_friction'), image.get('colour')
    require(isinstance(refs, dict) and isinstance(drawn, dict), 'Skin friction still has no references or no drawn colour record')
    rho, speed, q = refs.get('reference_density_kg_m3'), refs.get('reference_velocity_m_s'), refs.get('dynamic_pressure_pa')
    require(positive(rho) and positive(speed) and positive(q) and abs(q - 0.5 * rho * speed * speed) <= 1e-9 * q,
            'Skin friction still references missing, not positive or inconsistent')
    field, expected = config.get('field'), surface.get('range')
    require(config.get('quantity') == 'skin friction coefficient' and config.get('units') == 'dimensionless' and config.get('range') == expected and
            isinstance(field, dict) and field.get('name') == 'Skin Friction Coefficient', 'render-config is not the skin friction contract')
    legend = drawn.get('legend') if isinstance(drawn.get('legend'), dict) else {}
    hashed = config.get('legend') if isinstance(config.get('legend'), dict) else {}
    require(hashed.get('labels') == surface.get('legend_labels') and hashed.get('label_format') == surface.get('legend_label_format') and
            hashed.get('title') == 'Skin Friction Coefficient', 'render-config legend is not the skin friction contract')
    require(all(legend.get(key) == hashed.get(key) for key in ('labels', 'label_format', 'title')), 'Drawn legend disagrees with render-config')
    require(drawn.get('quantity') == 'skin friction coefficient' and drawn.get('colour_mode') == 'SCALAR' and
            drawn.get('field_function') == 'SkinFrictionCoefficient' and drawn.get('field') == field and drawn.get('units') == 'dimensionless' and
            drawn.get('range') == expected and drawn.get('auto_range') == 'NONE' and drawn.get('clip') == 'NONE' and
            legend.get('labels') == surface.get('legend_labels') and legend.get('label_format') == surface.get('legend_label_format') and
            legend.get('title') == 'Skin Friction Coefficient', 'Drawn colour disagrees with the skin friction contract')
    require(drawn.get('reference_density_kg_m3') == rho and drawn.get('reference_velocity_m_s') == speed, 'Drawn references disagree with render-config')
    require(image.get('field') == field and image.get('units') == 'dimensionless' and image.get('range') == expected,
            'Stills manifest colour disagrees with render-config')
    return True


def read_json(path):
    return json.loads(file_identity(path, META_CAP, True)['body'])


WRITE_FLAGS = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)


def write_json(path, value):
    """Exclusively create ``path``, complete or not at all, as mode 0600; return its (st_dev, st_ino).

    The bytes go to a private temporary file in the same directory (written, fsynced, closed), which
    is then hard-linked to ``path``. The link fails with FileExistsError if ``path`` exists, so the
    name only ever appears complete, and a failed write, close or link never creates, opens,
    inspects or removes ``path`` (a submission claim there may be another account's). Only the
    temporary file, whose random name nothing else uses, is removed; if even that removal fails
    after the link, the complete file stands and the stray ``.tmp-<16 hex>`` (the same inode) is
    harmless and safe to delete. The temporary name is short and independent of ``path``, so any
    name the filesystem allows (up to 255 bytes) can be written. POSIX link() is supported on
    Lustre; no O_TMPFILE needed.

    The mode is passed to open itself, not left to the umask: under a directory's default ACL
    the umask is ignored and the requested mode's group bits become the file's ACL mask, so a
    0666 create would let the default group or named-user entries read it (#270 round 1).
    """
    path = Path(path)
    temporary = path.with_name('.tmp-' + os.urandom(8).hex())
    descriptor = os.open(temporary, WRITE_FLAGS, 0o600)
    failure = created = None
    try:
        view = memoryview(canonical(value) + b'\n')
        while view:
            view = view[os.write(descriptor, view):]
        os.fsync(descriptor)
        created = os.fstat(descriptor)
    except BaseException as error:
        failure = error
    try:
        os.close(descriptor)
    except BaseException as error:
        failure = failure or error
    if failure is None:
        try:
            os.link(temporary, path)
        except BaseException as error:
            failure = error
    try:
        os.unlink(temporary)
    except OSError:
        pass  # After a link the complete file stands (see above); before one nothing was created at ``path``.
    if failure is not None:
        raise failure
    return created.st_dev, created.st_ino


def verify_package(directory, plan):
    validate_plan(plan); directory = clean_path(directory)
    for row in plan['files']:
        require(file_identity(directory / row['name'], PACKAGE_CAP) ==
                {'bytes': row['bytes'], 'sha256': row['sha256']}, 'Runtime package changed')
    return sha(canonical(plan))


def stage_key(digest, target, stage, config_sha=None, *, auto=False):
    hash_value(digest)
    require(target in FIELDS | {'mesh-x'} and stage in ('preview', 'render', *ENCODE_STAGES), 'Invalid stage')
    require((stage == 'preview' and config_sha is None) or (auto and stage == 'render' and config_sha is None) or
            (stage != 'preview' and hash_value(config_sha)), 'Explicit reviewed config SHA required')
    return sha(canonical([digest, target, stage, config_sha]))


def artifact_cap(name):
    relative(name)
    if name in METADATA:
        return META_CAP
    parts = name.split('/')
    if len(parts) == 2 and parts[0] == 'stills' and re.fullmatch(r'stream-[0-9]{4}-(?:plus-x|plus-y|minus-y|plus-z|isometric)\.png', parts[1]):
        return IMAGE_CAP
    if name in (BOTTOM_IMAGE, BEHIND_IMAGE, RADIATOR_IMAGE):
        return IMAGE_CAP
    if name == CP_STATIONS:
        return CP_DATA_CAP
    # Exact frame basename and explicit directories; no logs, arbitrary JSON or SIMs.
    image = re.fullmatch(r'(?:frame[-_]?)?[0-9]{4,6}\.png', parts[-1])
    gallery = parts[-1] in {name + '.png' for name in
                           ('front-wing', 'rear-wing', 'undertray', 'bodywork', 'suspension', 'chassis-tubes', 'driver', 'full-car-context')}
    if len(parts) <= 2 and (len(parts) == 1 or parts[0] in ('frames', 'preview', 'gallery')) and (image or gallery):
        return IMAGE_CAP
    if len(parts) == 2 and parts[0] == 'viewer-images' and re.fullmatch(r'[0-9a-f]{64}\.png', parts[1]):
        return IMAGE_CAP
    if len(parts) <= 2 and (len(parts) == 1 or re.fullmatch(r'encoded-[A-Za-z0-9_-]{1,80}', parts[0])):
        if re.fullmatch(r'(?:pressure-[xyz]|velocity-[xyz]|vorticity-x|mesh-x)(?:-[A-Za-z0-9_-]{1,80})?\.mp4', parts[-1]):
            return VIDEO_CAP
        if len(parts) == 2 and parts[-1] in METADATA:
            return META_CAP
    raise OperatorError('Artifact not allowlisted')
