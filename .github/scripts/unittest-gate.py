"""Run one unittest discovery and fail on any skip that is not explicitly allowed.

    python3 .github/scripts/unittest-gate.py START_DIR PATTERN [ALLOWED_SKIP_ID ...]

Discovers like `python -m unittest discover -v -s START_DIR -p PATTERN`, then reads the
result object rather than the printed log, which tests and child processes can write into.
It exits 1 when a test fails or errors, when nothing is discovered, or when any skip
(test, class or module level) has an id that is not one of ALLOWED_SKIP_ID.
Tests: bash .github/scripts/unittest-gate.test.sh
"""
import sys
import unittest


def main(argv):
    if len(argv) < 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    start, pattern, allowed = argv[1], argv[2], set(argv[3:])
    suite = unittest.defaultTestLoader.discover(start, pattern=pattern)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    skipped = sorted(test.id() for test, _ in result.skipped)
    unexpected = [name for name in skipped if name not in allowed]
    print(f'unittest-gate: {start} ran={result.testsRun} skipped={len(skipped)} '
          f'unexpected_skips={len(unexpected)} ok={result.wasSuccessful()}', file=sys.stderr)
    for name in skipped:
        print(f'unittest-gate: skipped {name}' + ('' if name in allowed else '  <- not allowed'), file=sys.stderr)
    if result.testsRun == 0:
        print(f'unittest-gate: no tests discovered in {start}', file=sys.stderr)
        return 1
    if not result.wasSuccessful() or unexpected:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
