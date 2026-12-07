"""Tests of main.py: the single-instance lock (one program per data folder)."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import main  # noqa: E402


class InstanceLockTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sdgs_lock_", dir=os.path.expanduser("~"))
        self.path = os.path.join(self.tmp, "data", "sdgs.lock")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_second_instance_is_refused_until_the_first_one_releases(self):
        first, second = main.InstanceLock(self.path), main.InstanceLock(self.path)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_different_data_folders_do_not_block_each_other(self):
        a = main.InstanceLock(self.path)
        b = main.InstanceLock(os.path.join(self.tmp, "other", "sdgs.lock"))
        self.assertTrue(a.acquire())
        self.assertTrue(b.acquire())
        a.release(); b.release()

    def test_scan_mode_refuses_when_another_instance_holds_the_lock(self):
        data = os.path.join(self.tmp, "data")
        holder = main.InstanceLock(os.path.join(data, "sdgs.lock"))
        self.assertTrue(holder.acquire())
        try:
            messages = []
            original = main._tell_user
            main._tell_user = messages.append
            try:
                self.assertEqual(main.main(["--scan", "--data-root", data]), 1)
            finally:
                main._tell_user = original
            self.assertEqual(messages, [main.ALREADY_RUNNING])
        finally:
            holder.release()


if __name__ == "__main__":
    unittest.main(verbosity=2)
