"""Hash the completed source at runtime; guard every subsequent read against it."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
from target_config import validate

SOURCE = None
SIZE = None
SHA = None


def private_copy_path(path):
    temporary = Path(os.environ['SLURM_TMPDIR']).resolve(strict=True)
    private = Path(os.environ['AERO_PRIVATE_SESSION']).resolve(strict=True)
    candidate = path.resolve(strict=True)
    if (path.is_symlink() or not private.is_relative_to(temporary) or private == temporary
            or private.name != 'engineering-session-' + os.environ['SLURM_JOB_ID']
            or candidate.parent != private or candidate.name != 'input.sim'
            or candidate.stat().st_nlink != 1 or candidate == SOURCE
            or (SOURCE.exists() and candidate.samefile(SOURCE))):
        raise SystemExit('Input is not a unique non-linked private Slurm temporary copy')
    return candidate


def identity(path):
    if path.is_symlink() or path.resolve(strict=True) != path or not stat.S_ISREG(path.stat().st_mode):
        raise SystemExit('Source/copy must be an exact non-symlink regular file')
    before = path.stat()
    if before.st_size != SIZE:
        raise SystemExit('Source/copy size mismatch')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(16 * 1024 * 1024), b''):
            digest.update(block)
    after = path.stat()
    if (before.st_dev, before.st_size, before.st_mtime_ns, before.st_ino, before.st_ctime_ns) != (
            after.st_dev, after.st_size, after.st_mtime_ns, after.st_ino, after.st_ctime_ns):
        raise SystemExit('Source/copy changed during hashing')
    actual = digest.hexdigest()
    if SHA is not None and actual != SHA:
        raise SystemExit('Pinned SHA-256 mismatch')
    return dict(source_sha256=actual, source_bytes=SIZE, mtime_ns=after.st_mtime_ns,
                ctime_ns=after.st_ctime_ns, device=after.st_dev, inode=after.st_ino)


def space(temporary, output):
    same = temporary.stat().st_dev == output.stat().st_dev
    if shutil.disk_usage(temporary).free < 2 * SIZE + 32 * 1024**3:
        raise SystemExit('Insufficient temporary space for SIM copy plus reserve')
    if shutil.disk_usage(output).free < (2 * SIZE if same else 0) + 32 * 1024**3:
        raise SystemExit('Insufficient output space')


def main():
    global SOURCE, SIZE, SHA
    target = validate(json.loads(Path(os.environ['AERO_TARGET_JSON']).read_text()), resolved=True)
    SOURCE, SIZE = Path(target['result_path']), target['expected_size']
    pin = target.get('expected_sha256')
    SHA = os.environ.get('AERO_SOURCE_SHA256') or pin
    if pin is not None and SHA != pin:
        raise SystemExit('Runtime identity differs from operator SHA-256 pin')
    mode = sys.argv[1]
    if mode == 'source':
        print(json.dumps(identity(SOURCE), sort_keys=True))
    elif mode == 'copy':
        if SHA is None:
            raise SystemExit('Source baseline hash required before private copy verification')
        print(json.dumps(identity(private_copy_path(Path(sys.argv[2]))), sort_keys=True))
    elif mode == 'space':
        space(*map(Path, sys.argv[2:4]))
    else:
        raise SystemExit('Unknown guard mode')


if __name__ == '__main__':
    main()
