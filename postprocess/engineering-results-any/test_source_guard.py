"""Small-file source/private-copy guards; no real source or scheduler is accessed."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import source_guard as guard


class SourceGuardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.source = self.root / 'pinned-source.sim'
        self.body = b'small synthetic simulation fixture'
        self.source.write_bytes(self.body)
        self.enterContext(patch.object(guard, 'SOURCE', self.source))
        self.enterContext(patch.object(guard, 'SIZE', len(self.body)))
        self.enterContext(patch.object(guard, 'SHA', hashlib.sha256(self.body).hexdigest()))
        self.scratch = self.root / 'scratch'
        self.private = self.scratch / 'engineering-session-456'
        self.private.mkdir(parents=True)
        self.copy = self.private / 'input.sim'
        self.copy.write_bytes(self.body)
        self.enterContext(patch.dict(os.environ, dict(
            SLURM_TMPDIR=str(self.scratch), AERO_PRIVATE_SESSION=str(self.private), SLURM_JOB_ID='456')))

    def test_matching_source_and_unique_private_copy_pass(self):
        self.assertEqual(guard.identity(self.source)['source_bytes'], len(self.body))
        self.assertEqual(guard.private_copy_path(self.copy), self.copy)
        self.assertEqual(guard.identity(self.copy)['source_sha256'], guard.SHA)

    def test_unpinned_source_hash_is_computed_then_enforced_for_copy(self):
        with patch.object(guard, 'SHA', None):
            baseline = guard.identity(self.source)
        self.assertEqual(baseline['source_sha256'], hashlib.sha256(self.body).hexdigest())
        self.copy.write_bytes(b'x' * len(self.body))
        with patch.object(guard, 'SHA', baseline['source_sha256']):
            with self.assertRaisesRegex(SystemExit, 'SHA-256 mismatch'):
                guard.identity(self.copy)

    def test_insufficient_space_fails_before_copy(self):
        with patch.object(guard.shutil, 'disk_usage', return_value=Mock(free=0)):
            with self.assertRaisesRegex(SystemExit, 'Insufficient temporary space'):
                guard.space(self.scratch, self.private)

    def test_size_mismatch_fails(self):
        self.source.write_bytes(self.body + b'!')
        with self.assertRaisesRegex(SystemExit, 'size mismatch'):
            guard.identity(self.source)

    def test_same_size_hash_mismatch_fails(self):
        self.source.write_bytes(b'x' * len(self.body))
        with self.assertRaisesRegex(SystemExit, 'SHA-256 mismatch'):
            guard.identity(self.source)

    def test_file_changed_during_hash_is_rejected_before_digest_acceptance(self):
        real_sha256 = hashlib.sha256
        source = self.source
        class MutatingDigest:
            def __init__(self):
                self.digest = real_sha256()
            def update(self, block):
                self.digest.update(block)
                before = source.stat()
                os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
            def hexdigest(self):
                return self.digest.hexdigest()
        with patch.object(guard.hashlib, 'sha256', side_effect=MutatingDigest):
            with self.assertRaisesRegex(SystemExit, 'changed during hashing'):
                guard.identity(source)

    def test_private_directory_outside_slurm_temporary_is_rejected(self):
        outside = self.root / 'outside' / 'engineering-session-456'
        outside.mkdir(parents=True)
        candidate = outside / 'input.sim'
        candidate.write_bytes(self.body)
        with patch.dict(os.environ, AERO_PRIVATE_SESSION=str(outside)):
            with self.assertRaisesRegex(SystemExit, 'private Slurm'):
                guard.private_copy_path(candidate)

    def test_candidate_outside_private_directory_is_rejected(self):
        candidate = self.scratch / 'input.sim'
        candidate.write_bytes(self.body)
        with self.assertRaises(SystemExit):
            guard.private_copy_path(candidate)

    def test_wrong_job_private_directory_name_is_rejected(self):
        with patch.dict(os.environ, SLURM_JOB_ID='789'):
            with self.assertRaises(SystemExit):
                guard.private_copy_path(self.copy)

    def test_hardlinked_source_inode_is_rejected(self):
        self.copy.unlink()
        os.link(self.source, self.copy)
        self.assertTrue(self.copy.samefile(self.source))
        self.assertGreater(self.copy.stat().st_nlink, 1)
        with self.assertRaisesRegex(SystemExit, 'non-linked'):
            guard.private_copy_path(self.copy)

    def test_hardlinked_non_source_inode_is_also_rejected(self):
        alias = self.private / 'alias.sim'
        os.link(self.copy, alias)
        self.assertFalse(self.copy.samefile(self.source))
        with self.assertRaisesRegex(SystemExit, 'non-linked'):
            guard.private_copy_path(self.copy)

    def test_symbolic_link_is_rejected_portably(self):
        # Mock only the link predicate; all resolution/stat/containment uses the real small file.
        # This avoids requiring Windows symlink privilege for an offline guard test.
        candidate = Mock(wraps=self.copy)
        candidate.is_symlink.return_value = True
        with self.assertRaisesRegex(SystemExit, 'non-linked'):
            guard.private_copy_path(candidate)


if __name__ == '__main__':
    unittest.main()
