"""
Integration tests: the REAL database (Role 1) + REAL scanner (Role 2) + REAL engine (Role 3).
No mock objects. Everything happens inside a temporary folder.

Run from the project root:   python -m unittest discover -s tests -v
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import database  # noqa: E402
import scanner as sc  # noqa: E402
import governance_engine as ge  # noqa: E402


class IntegrationTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sdgs_int_", dir=os.path.expanduser("~"))
        self.watch = os.path.join(self.tmp, "watch")
        os.makedirs(self.watch)
        self.db = database.initialize_database(os.path.join(self.tmp, "db.sqlite"))
        self.engine = ge.GovernanceEngine(self.db, sc.scanner, data_root=os.path.join(self.tmp, "data"))
        self.old = (datetime.now() - timedelta(days=45)).timestamp()
        self.db.add_monitored_directory(self.watch)
        self.db.insert_rule("tmp", 0, 0, "delete", 5)        # stored as ".tmp"
        self.db.insert_rule(".pdf", 0, 30, "archive", 4)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mk(self, rel, content="x", ts=None):
        path = os.path.join(self.watch, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        if ts:
            os.utime(path, (ts, ts))
        return path

    def test_01_full_scan_with_real_modules(self):
        t1, t2 = self.mk("a/cache.tmp", "AAA"), self.mk("b/cache.tmp", "BBB")
        old_pdf = self.mk("report.pdf", ts=self.old)
        protected = self.mk("thesis.pdf", ts=self.old)
        self.db.add_protected_file(protected)
        photo = self.mk("photo.jpg")
        s = self.engine.run_scan("manual")
        self.assertEqual((s["scanned"], s["quarantined"], s["archived"], s["protected"], s["ignored"], s["errors"]),
                         (5, 2, 1, 1, 1, 0))
        self.assertFalse(os.path.exists(t1) or os.path.exists(t2) or os.path.exists(old_pdf))
        self.assertTrue(os.path.exists(protected) and os.path.exists(photo))

    def test_02_same_name_files_are_recovered_to_their_own_folders(self):
        t1, t2 = self.mk("a/cache.tmp", "AAA"), self.mk("b/cache.tmp", "BBB")
        self.engine.run_scan("manual")
        # The scanner returns normalised paths (lower-case on Windows), so compare normalised paths.
        norm = lambda p: os.path.normcase(os.path.normpath(p))
        ids = {norm(e["original_path"]): e["quarantine_id"] for e in self.engine._active_quarantine()}
        self.assertTrue(self.engine.recover_file(ids[norm(t1)]))
        self.assertTrue(self.engine.recover_file(ids[norm(t2)]))
        with open(t1) as f1, open(t2) as f2:
            self.assertEqual((f1.read(), f2.read()), ("AAA", "BBB"))

    def test_02b_rule_tied_to_a_folder_only_touches_that_folder(self):
        self.db.insert_rule("log", 0, 0, "delete", 9, folder_path=os.path.join(self.watch, "a"))
        inside, outside = self.mk("a/x.log"), self.mk("b/y.log")
        self.engine.run_scan("manual")
        self.assertFalse(os.path.exists(inside))
        self.assertTrue(os.path.exists(outside))

    def test_03_database_rejects_the_unsupported_move_action(self):
        with self.assertRaises(ValueError):
            self.db.insert_rule("log", 0, 0, "move", 1)

    def test_04_log_timestamps_are_local_time(self):
        self.mk("a/cache.tmp")
        self.engine.run_scan("manual")
        stamp = datetime.fromisoformat(self.engine._active_quarantine()[0]["timestamp"])
        self.assertLess(abs((datetime.now() - stamp).total_seconds()), 60)

    def test_05_retention_with_real_database_timestamps(self):
        self.mk("a/cache.tmp")
        self.engine.run_scan("manual")
        self.assertEqual(self.engine.clean_quarantine(now=datetime.now() + timedelta(days=14)), 0)
        self.assertEqual(self.engine.clean_quarantine(now=datetime.now() + timedelta(days=16)), 1)

    def test_06_restored_file_is_not_quarantined_again(self):
        # Decision 3: after a restore the file is protected, so the next scan leaves it alone.
        path = self.mk("a/cache.tmp")
        self.engine.run_scan("manual")
        qid = self.engine._active_quarantine()[0]["quarantine_id"]
        self.engine.recover_file(qid)
        self.engine.run_scan("manual")
        self.assertTrue(os.path.exists(path))



    def test_07_failed_move_leaves_no_copy_behind(self):
        """Windows case: the file is copied into Quarantine but the original cannot be deleted
        because another program has it open. No orphan copy may stay in Quarantine."""
        busy = self.mk("busy.tmp", "data")
        real_move = shutil.move

        def copy_then_fail(src, dst):
            shutil.copy2(src, dst)
            raise PermissionError("file is in use")

        with mock.patch.object(ge.shutil, "move", side_effect=copy_then_fail):
            s = self.engine.run_scan("manual")
        self.assertTrue(os.path.exists(busy))
        self.assertEqual(os.listdir(self.engine.quarantine_dir), [])
        self.assertEqual(s["quarantined"], 0)
        self.assertEqual(self.engine.list_restorable(), [])
        s2 = self.engine.run_scan("manual")            # next scan, file is free again
        self.assertEqual(s2["quarantined"], 1)
        self.assertFalse(os.path.exists(busy))
        self.assertEqual(len(os.listdir(self.engine.quarantine_dir)), 1)



    def test_08_file_deleted_by_hand_is_reported_and_closed(self):
        """A stored file removed from the Quarantine folder by hand: lists show it as missing,
        the first restore attempt fails cleanly and closes the entry."""
        self.mk("gone.tmp", "x")
        self.mk("kept.tmp", "y")
        self.engine.run_scan("manual")
        rows = self.engine.list_restorable(with_sizes=True)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["exists"] for r in rows))
        victim = next(r for r in rows if r["file_name"] == "gone.tmp")
        os.remove(victim["stored_path"])
        rows = self.engine.list_restorable(with_sizes=True)
        self.assertEqual(sorted(r["exists"] for r in rows), [False, True])
        res = self.engine.restore_file(victim["quarantine_id"])
        self.assertFalse(res["restored"])
        self.assertEqual(res["message"], "File is missing from storage")
        left = self.engine.list_restorable(with_sizes=True)
        self.assertEqual([r["file_name"] for r in left], ["kept.tmp"])
        self.assertEqual(self.engine.restore_file(victim["quarantine_id"])["message"], "Not found or already restored")


if __name__ == "__main__":
    unittest.main(verbosity=2)