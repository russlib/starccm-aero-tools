#!/usr/bin/env python3
"""Point a copy of this repository at your cluster and accounts.

  python tools/adapt_site.py --config my-site.json            show what would change
  python tools/adapt_site.py --config my-site.json --apply    edit the files

Copy tools/site.example.json to my-site.json and fill in every value. Run it once, on
your own copy, then review `git diff`. It only swaps names; docs/ADAPTING.md lists what
still needs a person (licence file, car part names, a cluster that is not Slurm).
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = ('tools/',)
# No hyphens: the names also appear inside code identifiers.
USER = r'[a-z][a-z0-9_]{1,31}'
ACCOUNT = r'[a-z][a-z0-9_-]{1,63}'
MODULE = r'[A-Za-z0-9._+-]+(/[A-Za-z0-9._+-]+)*'
HOST = r'[a-z0-9-]+(\.[a-z0-9-]+)+'
# key: (this repository's value, what a new value must look like). Order matters: longer
# names come before the shorter names inside them.
VALUES = {
    'cluster_host': ('login.cluster.example', HOST),
    'slurm_account': ('def-yourpi_cpu', ACCOUNT),
    'slurm_gpu_account': ('def-yourpi_gpu', ACCOUNT),
    'unix_group': ('def-yourpi', ACCOUNT),
    'star_module': ('starccm/20.04.007-R8', MODULE),
    'base_modules': ('StdEnv/2023', MODULE),
    'reader_user': ('cfdreader', USER),
    'operator_user': ('cfdops', USER),
}


def load(path):
    config = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if set(config) != set(VALUES):
        raise SystemExit(f'Config keys must be exactly: {", ".join(VALUES)}')
    for key, (_, pattern) in VALUES.items():
        if not isinstance(config[key], str) or not re.fullmatch(pattern, config[key]):
            raise SystemExit(f'Invalid value for {key}: {config[key]!r}')
    if config['reader_user'] == config['operator_user']:
        raise SystemExit('reader_user and operator_user must differ: the code tells their jobs apart by name.')
    return config


def adapt(text, config):
    """Replace every value in one pass, so a new value is never replaced again."""
    new = {old: config[key] for key, (old, _) in VALUES.items()}
    pattern = '|'.join(re.escape(old) for old, _ in VALUES.values())
    return re.subn(pattern, lambda match: new[match.group()], text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    config = load(args.config)
    git = ['git', '-C', str(ROOT)]
    if not (ROOT / '.git').exists():
        raise SystemExit('This needs a Git copy. In this folder run: git init, git add -A, git commit -m "Original". Then try again.')
    if args.apply and subprocess.check_output([*git, 'status', '--porcelain', '--untracked-files=no']):
        raise SystemExit('Commit or stash your changes first, so this edit is easy to review and undo.')
    files = total = 0
    for name in subprocess.check_output([*git, 'ls-files', '-z']).decode().split('\0'):
        if not name or name.startswith(SKIP):
            continue
        path = ROOT / name
        data = path.read_bytes()
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            if b'\0' not in data:
                print(f'SKIPPED, not UTF-8 text: {name}')
            continue
        if '\0' in text:
            continue
        text, count = adapt(text, config)
        if count:
            files, total = files + 1, total + count
            print(f'{count:5} {name}')
            if args.apply:
                path.write_bytes(text.encode('utf-8'))
    print(f'{"Changed" if args.apply else "Would change"} {total} values in {files} files.')


if __name__ == '__main__':
    sys.exit(main())
