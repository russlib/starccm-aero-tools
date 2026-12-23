"""Validate render evidence; losslessly recompress gallery PNGs for the 4 MiB viewer.

No quantization, resizing, cropping or source modification. Original renders remain.
Only metadata/image entries are produced; existing mesh-quality evidence is not rewritten.
"""
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import struct
import sys
import zlib
from source_guard import SHA, SIZE, JOB, CELLS, ITERATION, SOURCE

IDS = ('front-wing', 'rear-wing', 'undertray', 'bodywork', 'suspension', 'chassis-tubes', 'driver')
LEGACY_IDS = IDS
IDS = LEGACY_IDS + ('full-car-context',)
# Car parts; mirrors CAR, CAR_ALIASES and CORE in ExportMeshGallerySweep.java (and the field macro). CAR_ALIASES maps a later
# STAR name to the classic slot it fills (Wing Mounting replaced Rear Wing Mounting, covering front and rear mountings);
# views name the actual STAR boundary and record renamed_car_boundaries. CORE parts each have a component view and are
# required; any other canonical part may be missing. Other car-region walls are extra car surfaces.
CAR = {'Bodywork', 'Chassis', 'Flow Conditioning', 'Front Tires', 'Front Wing', 'Nose Cone', 'Percy', 'Rear Tires', 'Rear Wing', 'Rear Wing Mounting', 'Undertray', 'UC22 Powertrain', 'UC26 Suspention'}
CAR_ALIASES = {'Wing Mounting': 'Rear Wing Mounting'}
CORE = {'Bodywork', 'Chassis', 'Front Wing', 'Percy', 'Rear Wing', 'Undertray', 'UC26 Suspention'}
GROUND_SYMMETRY = {'Ground', 'Sym Plane'}
CONTEXT = CAR | GROUND_SYMMETRY
EXCLUDED = {'Inlet', 'Outlet', 'Far Wall', 'Sky', 'Ceiling', 'Tunnel', 'Former Sym Plane'}
CAR_PART_KEYS = ('extra_car_boundary_names', 'renamed_car_boundaries', 'missing_car_boundary_names', 'unclassified_boundary_names')


def _names(values):
    return (isinstance(values, list) and len(values) >= 1 and all(isinstance(n, str) and n for n in values)
            and len(set(values)) == len(values))


def context_car_parts(view):
    """Optional car-part records of a ready full-car-context view; each key is present only when non-empty.

    Returns (extras, missing, unclassified, renamed, drawn): renamed is {classic name: STAR name} and drawn the resolved
    names the view draws (classic parts present, a renamed slot under its STAR name, ground, symmetry, extra car walls).
    Raises on anything malformed. The exporter resolves every non-interface classic name, so a classic name is never an
    extra or unclassified; it may be an interface only when it is not drawn (missing, or replaced by a later name).
    """
    lists = {key: view.get(key, []) for key in CAR_PART_KEYS if key != 'renamed_car_boundaries'}
    aliases = view.get('renamed_car_boundaries', {})
    if (any(key in view and not _names(view[key]) for key in lists)
            or not isinstance(aliases, dict) or ('renamed_car_boundaries' in view and not aliases)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in aliases.items())):
        raise ValueError('full-car-context validation: invalid car part records')
    extras, missing, unclassified = (set(lists[key]) for key in ('extra_car_boundary_names', 'missing_car_boundary_names', 'unclassified_boundary_names'))
    if (not missing <= CAR - CORE
            or any(CAR_ALIASES.get(actual) != classic or classic in missing for classic, actual in aliases.items())):
        raise ValueError('full-car-context validation: invalid car part records')
    drawn = (CONTEXT - missing - set(aliases)) | set(aliases.values()) | extras
    # A used rename is drawn as the part, so it is never also an extra or unclassified; an unused one (classic name
    # present) may be an extra wall or an unclassified boundary.
    if (extras & (CONTEXT | EXCLUDED | set(aliases.values()))
            or unclassified & (drawn | CONTEXT | EXCLUDED)):
        raise ValueError('full-car-context validation: invalid car part records')
    return extras, missing, unclassified, aliases, drawn


HALF_DOMAIN = 'actual simulated half-domain'
FULL_DOMAIN = 'actual simulated full domain'
# Mirrors DOMAIN_Y0_TOLERANCE_M, DOMAIN_FULL_CAR_SIDE_M, the 0.15 m sweep crop padding in y, SWEEP_MARGIN and the reserved boxes
# (SWEEP_TRIAD_BOX, MESH_CAPTION_BOX, SWEEP_WATERMARK_BOX) in ExportMeshGallerySweep.java; tests pin them, and the domain
# rule and the triad and watermark boxes to the field pipeline's.
DOMAIN_TOLERANCE_M = 0.005
DOMAIN_CAR_SIDE_M = 0.1
CROP_PAD_Y_M = 0.15
FULL_LAYOUT = {'frame_margin': 0.02,
               'reserved_x0_x1_y0_y1': {'axis_triad': [0, 0.13, 0, 0.24], 'caption': [0, 0.53, 0, 0.08], 'watermark': [0, 0.245, 0.93, 1]}}
ASPECT = 3840 / 2160


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _pair(value):
    return isinstance(value, list) and len(value) == 2 and all(_finite(v) for v in value) and value[0] <= value[1]


def _overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]


def sweep_domain(sweep, gallery):
    """The sweep's simulated-domain wording. A half car is the historical record exactly; a full domain must carry evidence
    that satisfies the shared rule, a centred section clear of the reserved areas that the recorded crop and camera reproduce,
    and an undrawn full-car context view. Raises on anything else, including a mix of the two."""
    # The macro has always written data_domain; validation receipts never required it, so its absence reads as a half car.
    domain = sweep.get('data_domain', HALF_DOMAIN)
    if domain == HALF_DOMAIN:
        if 'simulated_domain' in sweep or 'full_domain_layout' in sweep:
            raise ValueError('Half-domain mesh sweep carries full-domain records')
        return domain
    if domain != FULL_DOMAIN:
        raise ValueError('Unknown mesh sweep data domain')
    evidence, layout = sweep.get('simulated_domain'), sweep.get('full_domain_layout')
    if not isinstance(evidence, dict) or not isinstance(layout, dict):
        raise ValueError('Full-domain mesh sweep lacks its domain evidence or layout')
    car, fluid, symmetries = evidence.get('car_y_m'), evidence.get('fluid_y_m'), evidence.get('symmetry_boundaries')
    tol, side = DOMAIN_TOLERANCE_M, DOMAIN_CAR_SIDE_M
    if (evidence.get('kind') != 'full' or evidence.get('y0_symmetry_boundaries') != 0 or evidence.get('unknown_symmetry_boundaries') != 0
            or evidence.get('tolerance_m') != tol or evidence.get('car_side_m') != side or not _pair(car) or not _pair(fluid)
            or not (car[0] <= -side and car[1] >= side and fluid[0] < car[0] - tol and fluid[1] > car[1] + tol)
            or not isinstance(symmetries, list)
            or not all(isinstance(b, dict) and _pair(b.get('y_m')) and b.get('on_y0') is False
                       and not (abs(b['y_m'][0]) <= tol and abs(b['y_m'][1]) <= tol) for b in symmetries)):
        raise ValueError('Full-domain mesh evidence differs from the detection rule')
    crop, focal, scale = sweep.get('crop_yz_m'), sweep.get('camera_focal_m'), sweep.get('parallel_scale_m')
    if (not isinstance(crop, list) or len(crop) != 4 or not all(_finite(v) for v in crop)
            or not isinstance(focal, list) or len(focal) != 3 or not all(_finite(v) for v in focal) or not _finite(scale) or scale <= 0
            or not camera_close(crop[0], car[0] - CROP_PAD_Y_M) or not camera_close(crop[1], car[1] + CROP_PAD_Y_M)):
        raise ValueError('Full-domain mesh car bounds differ from the recorded crop')
    width, height = 2 * scale * ASPECT, 2 * scale
    frame = [.5 + (crop[0] - focal[1]) / width, .5 + (crop[1] - focal[1]) / width, .5 + (crop[2] - focal[2]) / height, .5 + (crop[3] - focal[2]) / height]
    recorded, margin = layout.get('section_x0_x1_y0_y1'), FULL_LAYOUT['frame_margin']
    reserved = list(FULL_LAYOUT['reserved_x0_x1_y0_y1'].values())
    if (layout.get('frame_margin') != margin or layout.get('reserved_x0_x1_y0_y1') != FULL_LAYOUT['reserved_x0_x1_y0_y1']
            or not isinstance(recorded, list) or len(recorded) != 4 or not all(_finite(v) for v in recorded)
            or any(abs(a - b) > 1e-6 for a, b in zip(recorded, frame))):
        raise ValueError('Full-domain mesh section differs from the recorded crop and camera')
    if (frame[0] < margin - 1e-9 or frame[1] > 1 - margin + 1e-9 or frame[2] < margin - 1e-9 or frame[3] > 1 - margin + 1e-9
            or any(_overlaps(frame, box) for box in reserved) or abs((frame[0] + frame[1]) / 2 - .5) > 1e-6):
        raise ValueError('Full-domain mesh section leaves the margin, covers the caption, triad or watermark, or is off centre')
    if not gallery or gallery[-1].get('id') != 'full-car-context' or gallery[-1].get('status') != 'failed':
        raise ValueError('Full-domain mesh export must record its full-car context view as not drawn')
    return domain


def camera_close(actual, expected):
    # Shared predicate with ExportMeshGallerySweep.cameraClose; additive tolerances.
    return (type(actual) in (int, float) and math.isfinite(actual)
            and abs(actual - expected) <= 1e-8 + 1e-6 * abs(expected))


def validate_gallery(gallery, contract=1):
    if type(contract) is not int or contract not in (1, 2):
        raise ValueError("Unknown gallery contract")
    ids = [v.get('id') for v in gallery]
    if ids not in (list(LEGACY_IDS), list(IDS)):
        raise ValueError('Expected seven legacy or eight context gallery views')
    if contract == 2 and ids != list(IDS):
        raise ValueError('New exports require eight gallery views')
    if contract == 1 and ids != list(LEGACY_IDS):
        raise ValueError('Legacy exports require seven gallery views')
    if ids == list(IDS):
        view = gallery[-1]
        if view.get('status') == 'failed':
            if not isinstance(view.get('validation_error'), str) or view.get('selected_boundary_names') != []:
                raise ValueError('full-car-context validation: failed view requires a string validation_error and empty selection')
            return list(LEGACY_IDS)
        selected, excluded = view.get('selected_boundary_names'), view.get('excluded_boundary_names')
        symmetry_y = view.get('symmetry_y_bounds_m')
        extras, missing, unclassified, renamed, drawn = context_car_parts(view)
        if (not isinstance(selected, list) or not all(isinstance(n, str) for n in selected)
                or len(selected) != len(drawn) or set(selected) != drawn
                or not isinstance(excluded, list) or not all(isinstance(n, str) for n in excluded)
                or len(excluded) != len(set(excluded)) or not set(excluded) <= EXCLUDED
                or view.get('data_domain') != 'actual simulated half-domain'
                or view.get('mesh_edges') is not True or view.get('symmetry_surface') is not False):
            raise ValueError('full-car-context validation: invalid boundary selection or half-domain metadata')
        # Multi-region sims: the car region's interfaces to other regions are recorded, never drawn.
        interfaces = view.get('interface_boundary_names', [])
        if (not isinstance(interfaces, list) or not all(isinstance(n, str) and n for n in interfaces)
                or len(interfaces) != len(set(interfaces)) or set(interfaces) & (drawn | EXCLUDED | unclassified)):
            raise ValueError('full-car-context validation: invalid region interface boundary names')
        if (not isinstance(symmetry_y, list) or len(symmetry_y) != 2
                or not all(type(y) in (int, float) and math.isfinite(y) and abs(y) <= 1e-5 for y in symmetry_y)
                or symmetry_y[0] > symmetry_y[1]):
            raise ValueError('full-car-context validation: Sym Plane bounds must lie at y=0 (tolerance 1e-5 m)')
    return ids


PREVIEW = (0, 112, 225, 337, 449)
MAX_VIEWER = 4 * 1024**2
MAX_PNG = 64 * 1024**2
SIGNATURE = b'\x89PNG\r\n\x1a\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def png_chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def parse_png(data, dimensions):
    if len(data) > MAX_PNG or data[:8] != SIGNATURE:
        raise ValueError('Invalid PNG signature/size')
    at, chunks, idat, ended, idat_closed = 8, [], [], False, False
    while at + 12 <= len(data):
        length = struct.unpack_from('>I', data, at)[0]
        end = at + 12 + length
        if end > len(data):
            raise ValueError('Truncated PNG chunk')
        kind, payload = data[at+4:at+8], data[at+8:end-4]
        if len(kind) != 4 or not all(65 <= c <= 90 or 97 <= c <= 122 for c in kind):
            raise ValueError('Invalid PNG chunk type')
        if zlib.crc32(kind + payload) != struct.unpack_from('>I', data, end-4)[0]:
            raise ValueError('PNG CRC mismatch')
        if not chunks:
            if kind != b'IHDR' or length != 13:
                raise ValueError('Missing PNG header')
            width, height, depth, colour, compression, filtering, interlace = struct.unpack('>IIBBBBB', payload)
            if (width, height) != dimensions or depth != 8 or colour not in (2, 6) or (compression, filtering, interlace) != (0, 0, 0):
                raise ValueError('Expected exact dimensions and noninterlaced 8-bit RGB/RGBA PNG')
        elif kind == b'IHDR':
            raise ValueError('Duplicate PNG header')
        if kind == b'IDAT':
            if idat_closed:
                raise ValueError('Noncontiguous PNG image data')
            idat.append(payload)
        elif idat:
            idat_closed = True
        # Reject unknown critical chunks, which could change interpretation.
        if kind[0] < 97 and kind not in (b'IHDR', b'PLTE', b'IDAT', b'IEND'):
            raise ValueError('Unknown critical PNG chunk')
        chunks.append((kind, payload))
        at = end
        if kind == b'IEND':
            if length or at != len(data):
                raise ValueError('Invalid PNG end/trailing bytes')
            ended = True
            break
    if not ended or not idat or not any(idat):
        raise ValueError('Incomplete PNG')
    row_size = width * (3 if colour == 2 else 4) + 1
    expected = row_size * height
    stream = zlib.decompressobj()
    decoded = stream.decompress(b''.join(idat), expected + 1)
    if len(decoded) != expected or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError('Invalid/beyond-budget PNG pixel stream')
    if any(decoded[row * row_size] > 4 for row in range(height)):
        raise ValueError('Invalid PNG row filter')
    return chunks, decoded


def viewer_png(data):
    chunks, pixels = parse_png(data, (1920, 1080))
    # Preserve every non-IDAT chunk and the exact filtered pixel bytes.
    result, inserted = bytearray(SIGNATURE), False
    for kind, payload in chunks:
        if kind == b'IDAT':
            if not inserted:
                result += png_chunk(kind, zlib.compress(pixels, 9))
                inserted = True
        else:
            result += png_chunk(kind, payload)
    result = bytes(result)
    if len(result) > MAX_VIEWER:
        raise ValueError('Lossless gallery PNG exceeds 4 MiB; retain raw output for review')
    if parse_png(result, (1920, 1080))[1] != pixels:
        raise ValueError('Recompression changed PNG pixels')
    return result


def bounded_bytes(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError('Missing, linked or oversized output: ' + path.name)
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Output grew beyond budget')
    return data


def output_gallery(output, config):
    gallery = config.get('gallery', [])
    contract = config.get('gallery_contract', 1)
    ids = validate_gallery(gallery, contract)
    failure_path = output/'gallery-failures.json'
    if failure_path.exists() or failure_path.is_symlink():
        failures = json.loads(bounded_bytes(failure_path, 128 * 1024))
        if (contract != 2 or ids != list(IDS) or not isinstance(failures, list) or len(failures) != 1
                or not isinstance(failures[0], dict) or failures[0].get('id') != 'full-car-context'
                or failures[0].get('status') != 'failed'):
            raise ValueError('Invalid runtime gallery failure')
        gallery = gallery[:-1] + failures
        validate_gallery(gallery, contract)
    return gallery


def saved_representation_verified(record):
    raw = record.get('representation', {})
    proof = record.get('representation_resolution', {})
    resolved = proof.get('resolved')
    chain = proof.get('chain', [])
    volume = {'name': 'Volume Mesh', 'class': 'star.common.FvRepresentation'}
    latest = {'name': 'Latest Surface/Volume', 'class': 'star.meshing.LatestMeshProxyRepresentation'}
    return (raw in (volume, latest) and proof.get('status') == 'resolved'
            and proof.get('resolved_to_volume_mesh') is True and resolved == volume
            and isinstance(chain, list) and 1 <= len(chain) <= 8
            and chain[0] == raw and chain[-1] == resolved)


def _region_names(values):
    return (isinstance(values, list) and len(values) >= 1 and all(isinstance(n, str) and n for n in values)
            and len(set(values)) == len(values))


def saved_plane_regions_verified(plane):
    # Region volumes only, one or more distinct regions: a multi-region sim (porous radiator/fan
    # regions) may cut every region. No region name is assumed.
    inputs = plane.get('input_parts')
    if not isinstance(inputs, list) or not all(isinstance(i, dict) for i in inputs):
        return False
    if plane.get('region_volume_input_verified') is True:
        return all(i.get('class') == 'star.common.Region' for i in inputs) and _region_names([i.get('name') for i in inputs])
    # Receipts written before multi-region support carry the exact single Region 1 contract.
    return (plane.get('region1_volume_input_verified') is True and len(inputs) == 1
            and inputs[0].get('name') == 'Region 1' and inputs[0].get('class') == 'star.common.Region')


def validate(output, mode):
    if mode not in ('preview', 'render'):
        raise ValueError('Explicit mode required')
    config_bytes = bounded_bytes(output/'render-config.json', 128 * 1024)
    config = json.loads(config_bytes)
    fingerprint = digest(config_bytes)
    if bounded_bytes(output/'render-config.sha256', 100).decode().strip() != fingerprint:
        raise ValueError('Render configuration fingerprint mismatch')
    if (config.get('source_job'), config.get('source_sha256'), config.get('source_bytes'), config.get('cells'), config.get('iteration'), config.get('initialized')) != (JOB, SHA, SIZE, CELLS, ITERATION, False):
        raise ValueError('Render source identity mismatch')
    if config.get('source_path') != str(SOURCE) or config.get('sweep_id') != '@@TARGET@@':
        raise ValueError('Source path or target mismatch')
    if os.environ.get('AERO_MACRO_SHA256') != config.get('macro_sha256'):
        raise ValueError('Executed macro fingerprint mismatch')
    if os.environ.get('AERO_RUNTIME_PACKAGE_SHA256') != config.get('runtime_package_sha256'):
        raise ValueError('Frozen runtime package fingerprint mismatch')
    if digest(bounded_bytes(output/'executed-package.sha256', 128 * 1024)) != config.get('runtime_package_sha256'):
        raise ValueError('Executed package receipt fingerprint mismatch')
    saved = bounded_bytes(output/'saved-plane-metadata.json', 128 * 1024)
    if digest(saved) != config.get('saved_plane_metadata_sha256') or json.loads(saved).get('source_sha256') != SHA:
        raise ValueError('Saved plane metadata mismatch')
    saved_record = json.loads(saved)
    if not saved_representation_verified(saved_record):
        raise ValueError('Saved representation does not resolve to actual Volume Mesh')
    if not saved_plane_regions_verified(saved_record.get('plane', {})):
        raise ValueError('Saved plane is not verified region volume input')
    gallery = output_gallery(output, config)
    ids = validate_gallery(gallery, config.get('gallery_contract', 1))
    sweep = config['sweep']
    domain = sweep_domain(sweep, config.get('gallery', []))
    if 'plane_regions' in sweep and not _region_names(sweep['plane_regions']):
        raise ValueError('Invalid sweep plane regions')
    if (sweep.get('frames'), sweep.get('width'), sweep.get('height'), sweep.get('preview_indices'), sweep.get('screen_right'), sweep.get('screen_up'), sweep.get('projection'), sweep.get('mirrored'), sweep.get('body_visible'), sweep.get('idealizations'), sweep.get('direction')) != (450, 3840, 2160, list(PREVIEW), '+Y', '+Z', 'parallel', False, False, False, 'upper-X to lower-X'):
        raise ValueError('Unexpected sweep convention')
    start, end = sweep['x_start_m'], sweep['x_end_m']
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (start, end)) or not 1 < start-end < 16:
        raise ValueError('Invalid sweep extent')
    indices = PREVIEW if mode == 'preview' else tuple(range(450))
    expected_names = {f'frame-{i:04d}.png' for i in indices}
    if {p.name for p in (output/'frames').iterdir()} != expected_names or {p.name for p in (output/'gallery').iterdir()} != {f'{i}.png' for i in ids}:
        raise ValueError('Unexpected/missing gallery or frame files')
    rows = list(csv.DictReader(io.StringIO(bounded_bytes(output/'frame-metadata.csv', 128*1024).decode())))
    if len(rows) != len(indices):
        raise ValueError('Frame metadata count mismatch')
    for row, index in zip(rows, indices):
        if (int(row['frame']), row['job'], row['iteration'], row['initialized'], row['representation'], row['domain']) != (index, JOB, str(ITERATION), 'false', 'Volume Mesh', domain) or abs(float(row['x_m']) - (start + (end-start)*index/449)) > 1e-8:
            raise ValueError('Frame position/provenance mismatch')
    if fingerprint not in bounded_bytes(output/f'{mode}-complete', 1024).decode():
        raise ValueError('Macro completion fingerprint mismatch')
    frames = []
    for index in indices:
        data = bounded_bytes(output/'frames'/f'frame-{index:04d}.png', MAX_PNG)
        parse_png(data, (3840, 2160))
        frames.append(dict(frame=index, sha256=digest(data), size_bytes=len(data)))
    prepared = []
    for view in gallery:
        if view['id'] not in ids:
            continue
        up = view.get('camera', {}).get('view_up')
        valid_up = (isinstance(up, list) and len(up) == 3
                    and all(camera_close(a, b) for a, b in zip(up, (0, 0, 1))))
        # The car region's own name must be one of the recorded plane regions; legacy receipts without
        # plane_regions were single-region and only ever valid for "Region 1".
        region = view.get('region')
        valid_region = isinstance(region, str) and bool(region) and region in sweep.get('plane_regions', ['Region 1'])
        if (view.get('width'), view.get('height'), view.get('representation'), view.get('mirrored'), view.get('idealizations'), view.get('camera', {}).get('projection')) != (1920, 1080, 'Volume Mesh', False, False, 'parallel') or not valid_up or not valid_region:
            raise ValueError('Invalid gallery convention')
        original = bounded_bytes(output/'gallery'/f"{view['id']}.png", MAX_PNG)
        image = viewer_png(original)
        prepared.append((view, original, image))
    # All images have passed before materializing any viewer image or success receipt.
    viewer = output/'viewer-images'
    viewer.mkdir()
    views = []
    originals = []
    for view, original, image in prepared:
        sha = digest(image)
        path = viewer/f'{sha}.png'
        if not path.exists():
            with path.open('xb') as stream:
                stream.write(image)
        caption = ('Full car with ground and symmetry; Volume Mesh, iteration 0, uninitialized; actual simulated half-domain; review required.'
                   if view['id'] == 'full-car-context' else f"{view['boundary']} — isolated Volume Mesh, iteration 0, uninitialized; {domain}; review required.")
        views.append(dict(id=view['id'], status='ready', caption=caption, image=dict(sha256=sha, size_bytes=len(image), width=1920, height=1080, pathname=f'mesh-reviews/cfdreader/{JOB}/{sha}.png')))
        originals.append(dict(id=view['id'], raw_sha256=digest(original), raw_size_bytes=len(original), viewer_sha256=sha, operation='lossless IDAT recompression only', **({key: view[key] for key in ('selected_boundary_names', 'excluded_boundary_names', 'interface_boundary_names', *CAR_PART_KEYS, 'symmetry_y_bounds_m', 'data_domain') if key in view} if view['id'] == 'full-car-context' else {})))
    failures = [view for view in gallery if view['id'] not in ids]
    report = dict(schema_version=1, mode=mode, source_sha256=SHA, render_config_sha256=fingerprint, gallery_originals=originals, gallery_failures=failures, frames=frames, quality_status='review-required', visual_review_performed=False)
    for name, data in (('gallery-view-entries.json', views), ('artifact-validation.json', report)):
        with (output/name).open('x', encoding='utf-8') as stream:
            json.dump(data, stream, sort_keys=True)
            stream.write('\n')
    return report


if __name__ == '__main__':
    validate(Path(sys.argv[1]), os.environ['AERO_EXPORT_MODE'])
