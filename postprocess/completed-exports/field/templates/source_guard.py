"""Pinned input identity and storage guards; no source mutations."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import stat

SOURCE = Path('@@SOURCE_PATH@@')
SIZE = @@SOURCE_BYTES@@
SHA = '@@SOURCE_SHA256@@'


def private_copy_path(path):
    temporary = Path(os.environ['SLURM_TMPDIR']).resolve(strict=True)
    private = Path(os.environ['AERO_PRIVATE_SESSION']).resolve(strict=True)
    candidate = path.resolve(strict=True)
    if (path.is_symlink() or not private.is_relative_to(temporary) or private == temporary
            or private.name != 'result-sweep-session-' + os.environ['SLURM_JOB_ID']
            or candidate.parent != private or candidate.name != 'input.sim'
            or candidate.stat().st_nlink != 1 or candidate == SOURCE
            or (SOURCE.exists() and candidate.samefile(SOURCE))):
        raise SystemExit('Input is not a unique non-linked private Slurm temporary copy')
    return candidate


def output_path(path):
    submit = Path(os.environ['SLURM_SUBMIT_DIR']).resolve(strict=True)
    mode = os.environ['AERO_EXPORT_MODE']
    expected = submit / (mode + '-' + os.environ['SLURM_JOB_ID'])
    if (mode not in ('preview', 'render') or path.is_symlink() or
            path.resolve(strict=True) != expected or not path.is_dir()):
        raise SystemExit('Output must be the new job results directory')
    return expected


def identity(path):
    before = path.stat()
    if path.is_symlink() or not stat.S_ISREG(before.st_mode):
        raise SystemExit("Source/copy must be a regular non-symlink file")
    if before.st_size != SIZE:
        raise SystemExit('Source/copy size mismatch')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(16 * 1024 * 1024), b''):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise SystemExit('Source/copy changed during hashing')
    if digest.hexdigest() != SHA:
        raise SystemExit('Pinned SHA-256 mismatch')
    return dict(source_sha256=SHA, source_bytes=SIZE, source_path=SOURCE.as_posix(),
                source_job="@@SOURCE_JOB@@", iteration=@@SOURCE_ITERATION@@, cells=@@SOURCE_CELLS@@,
                mtime_ns=after.st_mtime_ns)


if __name__ == '__main__':
    mode = sys.argv[1]
    if mode == 'source':
        if SOURCE.resolve() != SOURCE:
            raise SystemExit('Pinned source resolves elsewhere')
        print(json.dumps(identity(SOURCE), sort_keys=True))
    elif mode == 'copy':
        candidate = private_copy_path(Path(sys.argv[2]))
        print(json.dumps(identity(candidate), sort_keys=True))
    elif mode == 'output':
        output_path(Path(sys.argv[2]))
    elif mode == 'space':
        temporary, output = map(Path, sys.argv[2:4])
        # Worst-case RGB PNG sequence is about 10.4 GiB; reserve 32 GiB for frames,
        # runtime scratch and output. Reserve another SIM-sized copy defensively
        # even though batch/checkpoint/periodic autosave is disabled by the macro.
        same = temporary.stat().st_dev == output.stat().st_dev
        if shutil.disk_usage(temporary).free < 2 * SIZE + 32 * 1024**3:
            raise SystemExit('Insufficient temporary space for SIM copy plus reserve')
        if shutil.disk_usage(output).free < (2 * SIZE if same else 0) + 32 * 1024**3:
            raise SystemExit('Insufficient output space')
    else:
        raise SystemExit('Unknown guard mode')
