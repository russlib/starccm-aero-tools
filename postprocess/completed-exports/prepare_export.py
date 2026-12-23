"""Build a source-bound export package offline; never connects or submits jobs."""
import argparse
import importlib.util
import json
from pathlib import Path


def prepare(kind, source, target, destination):
    if kind not in ('field', 'mesh'):
        raise ValueError('kind must be field or mesh')
    path = Path(__file__).resolve().parent / kind / 'builder.py'
    spec = importlib.util.spec_from_file_location('completed_' + kind + '_builder', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.prepare(source, target, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('field', 'mesh'))
    parser.add_argument('source', type=Path, help='Explicit source metadata JSON')
    parser.add_argument('target', choices=('pressure-x', 'pressure-y', 'pressure-z', 'vorticity-x', 'velocity-x', 'velocity-y', 'velocity-z', 'streamline-stills', 'streamline-stills-velocity', 'bottom-stills-pressure', 'bottom-stills-wall-shear-stress', 'bottom-stills-rear-wing-pressure', 'bottom-stills-rear-wing-wall-shear-stress', 'rear-stills-rear-wing-pressure', 'rear-stills-rear-wing-wall-shear-stress', 'cp-sweep', 'radiator-stills-upstream-pressure', 'mesh-x'))
    parser.add_argument('destination', type=Path, help='New package directory outside the checkout')
    args = parser.parse_args()
    plan = prepare(args.kind, json.loads(args.source.read_text(encoding='utf-8')), args.target, args.destination)
    print(json.dumps(plan, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
