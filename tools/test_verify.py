"""Regression checks for the destination of a historical export."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from verify import checkouts, recovery_directory


class RecoveryDirectoryTest(unittest.TestCase):
    def test_new_canonical_directory_outside_both_checkouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp).resolve()
            archive, source = parent / "archive", parent / "source"
            archive.mkdir()
            source.mkdir()
            link = parent / "symlink"
            link.symlink_to(archive, target_is_directory=True)
            for invalid in (parent, archive / "copy", source / "copy", link / "copy",
                            source / ".." / "archive" / "copy"):
                with self.subTest(invalid=invalid):
                    with self.assertRaises(SystemExit):
                        recovery_directory(invalid, source, archive)
            destination = parent / "new"
            self.assertEqual(recovery_directory(destination, source, archive), destination)
            self.assertFalse(destination.exists())
            self.assertEqual(list(archive.iterdir()), [])
            self.assertEqual(list(source.iterdir()), [])

    def test_registered_checkout_from_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
            nested = repo / "some directory"
            nested.mkdir()
            self.assertEqual(list(checkouts(nested)), [repo])
            with self.assertRaises(SystemExit):
                recovery_directory(nested / "restore", *checkouts(nested))


if __name__ == "__main__":
    unittest.main()
