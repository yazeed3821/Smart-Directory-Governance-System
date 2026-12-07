"""
Tests of the file scanner (Role 2) on its own. Uses temporary folders only.
Run from the project root:   python -m unittest discover -s tests -v
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import scanner as sc  # noqa: E402

CONTRACT_KEYS = {"path", "name", "extension", "size_mb", "created", "modified", "accessed", "age_date"}


class ScannerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sdgs_scan_", dir=os.path.expanduser("~"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mk(self, rel, size=10):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        return path

    def scan(self, dirs):
        return sc.scan_monitored_directories(lambda: dirs)

    def names(self, result):
        return sorted(item["name"] for item in result)

    def test_01_finds_files_in_subfolders(self):
        self.mk("a.txt"); self.mk("sub/b.pdf"); self.mk("sub/deep/c.jpg")
        self.assertEqual(self.names(self.scan([self.tmp])), ["a.txt", "b.pdf", "c.jpg"])

    def test_01b_office_lock_files_are_ignored(self):
        self.mk("a.docx"); self.mk("~$a.docx"); self.mk("~$tmp.xlsx"); self.mk("keep~$.txt")
        self.assertEqual(self.names(self.scan([self.tmp])), ["a.docx", "keep~$.txt"])

    def test_02_every_record_has_the_contract_keys(self):
        self.mk("a.txt")
        record = self.scan([self.tmp])[0]
        self.assertTrue(CONTRACT_KEYS.issubset(record.keys()))
        self.assertEqual(record["extension"], ".txt")

    def test_03_size_is_in_megabytes_1024_based(self):
        self.mk("big.bin", size=1024 * 1024)
        self.assertAlmostEqual(self.scan([self.tmp])[0]["size_mb"], 1.0, places=3)

    def test_04_excluded_folder_is_skipped(self):
        self.mk("keep.txt"); self.mk("private/secret.txt")
        result = self.scan([{"full_path": self.tmp, "is_excluded": 0},
                            {"full_path": os.path.join(self.tmp, "private"), "is_excluded": 1}])
        self.assertEqual(self.names(result), ["keep.txt"])

    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "needs POSIX symlinks")
    def test_05_symlink_loop_does_not_hang_or_duplicate(self):
        self.mk("a.txt")
        os.symlink(self.tmp, os.path.join(self.tmp, "loop"))
        self.assertEqual(self.names(self.scan([self.tmp])), ["a.txt"])

    def test_06_missing_folder_is_ignored_without_crash(self):
        self.mk("a.txt")
        result = self.scan([os.path.join(self.tmp, "does_not_exist"), self.tmp])
        self.assertEqual(self.names(result), ["a.txt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
