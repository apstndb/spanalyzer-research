"""Regression checks for research navigation and historical exports."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from verify import check_question_statuses, checkouts, recovery_directory


class QuestionStatusTest(unittest.TestCase):
    page = """# Open questions

## Current status

| Status | Links |
| --- | --- |
| Open | [Q8 versions](#q8), [Q11](#q11) |

Start with [Q8](#q8).

## Plans

### Q11

### Q8
"""

    def test_independent_of_order_and_prose(self):
        check_question_statuses(self.page)

    def test_bad_assignments(self):
        for change, message in (
            (self.page.replace("[Q8 versions](#q8), ", ""), "Missing question status"),
            (self.page.replace("## Plans", "| Other | [Q11](#q11) |\n\n## Plans"), "Duplicate status"),
            (self.page.replace("| Open |", "|  |"), "Missing question status"),
            (self.page.replace("#q11", "#q8"), "Unexpected status link"),
            (self.page + "### Q11\n", "unique question headings"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(SystemExit, message):
                    check_question_statuses(change)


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
