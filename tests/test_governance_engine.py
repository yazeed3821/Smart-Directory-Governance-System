"""
SDGS - اختبارات المحرك الأساسي (رول 3)

مكان الملف:   tests/test_governance_engine.py
ملف المحرك:   src/governance_engine.py

التشغيل (من المجلد الرئيسي للمشروع):
    python -m unittest discover -s tests -v

النتيجة المتوقعة بالآخر:   Ran 16 tests ...  OK

ملاحظة: الاختبارات تستخدم قاعدة بيانات "وهمية" (MockDB) وسكانر وهمي،
يعني تختبر المحرك لحاله بدون كود رول 1 ورول 2. الملفات تنعمل داخل
مجلد مؤقت ويتحذف بعد كل اختبار، فما يتأثر شي من ملفاتك الحقيقية.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import governance_engine as ge  # noqa: E402


class MockDB:
    """قاعدة بيانات وهمية بالذاكرة، تنفذ نفس الدوال اللي المحرك يحتاجها من رول 1."""

    def __init__(self):
        self.rules = []
        self.protected = set()
        self.logs = []
        self.settings = {}

    def get_all_rules(self):
        return self.rules

    def is_file_protected(self, path):
        return path in self.protected

    def log_action(self, action_taken, file_name, original_path,
                   quarantine_id=None, stored_path=None):
        self.logs.append(dict(
            log_id=len(self.logs) + 1, action_taken=action_taken, file_name=file_name,
            original_path=original_path, quarantine_id=quarantine_id,
            stored_path=stored_path, timestamp=datetime.now().isoformat()))
        return len(self.logs)

    def add_protected_file(self, path):
        self.protected.add(path)
        return len(self.protected)

    def get_quarantine_logs(self):
        return [r for r in self.logs if r["quarantine_id"]]

    def get_setting(self, key):
        return self.settings.get(key)

    def set_setting(self, key, value):
        self.settings[key] = value


def rule(rule_id, ext, action, priority=1, min_size=0, max_age_days=0, folder=None):
    return {"rule_id": rule_id, "extension": ext, "action": action, "folder_path": folder,
            "priority": priority, "min_size": min_size, "max_age_days": max_age_days}


class GovernanceEngineTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sdgs_test_")
        self.watch = os.path.join(self.tmp, "watched")
        os.makedirs(self.watch)
        self.db = MockDB()
        self.engine = ge.GovernanceEngine(
            self.db, scanner=None, data_root=os.path.join(self.tmp, "data"))
        self.old = (datetime.now() - timedelta(days=40)).timestamp()   # ملف عمره 40 يوم
        self.new = datetime.now().timestamp()                          # ملف جديد

    def tearDown(self):
        self.engine.stop_scheduler()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------ أدوات مساعدة
    def make_file(self, folder, name, content="x", ts=None):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w") as f:
            f.write(content)
        if ts:
            os.utime(path, (ts, ts))
        return path

    def meta(self, path, ts=None, size_mb=0.01):
        ts = ts or self.new
        return {"path": path, "name": os.path.basename(path),
                "extension": os.path.splitext(path)[1].lstrip("."),
                "size_mb": size_mb, "created": ts, "modified": ts, "accessed": ts}

    def set_scan(self, items):
        self.engine.scanner = lambda: iter(items)

    def read(self, path):
        with open(path) as f:
            return f.read()

    # ------------------------------------------------------- 1) تقييم القواعد
    def test_01_higher_priority_rule_wins(self):
        self.db.rules = [rule(1, "pdf", "ARCHIVE", priority=1),
                         rule(2, "ALL", "DELETE", priority=9)]
        f = self.make_file(self.watch, "a.pdf")
        winner = self.engine.evaluate_file(self.meta(f, self.old))
        self.assertEqual(winner["rule_id"], 2)

    def test_02_tie_specific_extension_beats_ALL(self):
        self.db.rules = [rule(1, "ALL", "DELETE", priority=5),
                         rule(2, "pdf", "ARCHIVE", priority=5)]
        f = self.make_file(self.watch, "a.pdf")
        winner = self.engine.evaluate_file(self.meta(f, self.old))
        self.assertEqual(winner["rule_id"], 2)

    def test_03_tie_older_rule_wins(self):
        self.db.rules = [rule(7, "pdf", "DELETE", priority=5),
                         rule(3, "pdf", "ARCHIVE", priority=5)]
        f = self.make_file(self.watch, "a.pdf")
        winner = self.engine.evaluate_file(self.meta(f, self.old))
        self.assertEqual(winner["rule_id"], 3)

    def test_04_extension_age_and_size_conditions(self):
        self.db.rules = [rule(1, "pdf", "ARCHIVE", min_size=5, max_age_days=30)]
        f = self.make_file(self.watch, "a.pdf")
        ev = self.engine.evaluate_file
        self.assertIsNone(ev(self.meta(f, self.new, size_mb=10)))   # جديد
        self.assertIsNone(ev(self.meta(f, self.old, size_mb=1)))    # صغير
        g = self.make_file(self.watch, "a.txt")
        self.assertIsNone(ev(self.meta(g, self.old, size_mb=10)))   # امتداد غلط
        self.assertIsNotNone(ev(self.meta(f, self.old, size_mb=10)))  # يطابق

    def test_05_age_date_override_is_used(self):
        self.db.rules = [rule(1, "pdf", "ARCHIVE", max_age_days=30)]
        f = self.make_file(self.watch, "a.pdf")
        md = self.meta(f, self.new)       # accessed/modified جديدة
        md["age_date"] = self.old         # بس رول 2 حدد تاريخ بديل قديم
        self.assertIsNotNone(self.engine.evaluate_file(md))

    # ---------------------------------------------- 1b) قاعدة مرتبطة بمجلد
    def test_05b_rule_with_folder_only_matches_files_inside_it(self):
        inside = self.make_file(os.path.join(self.watch, "a"), "x.pdf")
        outside = self.make_file(os.path.join(self.watch, "b"), "y.pdf")
        self.db.rules = [rule(1, "pdf", "ARCHIVE", folder=os.path.join(self.watch, "a"))]
        ev = self.engine.evaluate_file
        self.assertIsNotNone(ev(self.meta(inside, self.old)))
        self.assertIsNone(ev(self.meta(outside, self.old)))

    def test_05c_folder_name_prefix_is_not_a_match(self):
        sibling = self.make_file(os.path.join(self.watch, "a_other"), "x.pdf")
        self.db.rules = [rule(1, "pdf", "ARCHIVE", folder=os.path.join(self.watch, "a"))]
        self.assertIsNone(self.engine.evaluate_file(self.meta(sibling, self.old)))

    def test_05d_tie_folder_rule_beats_global_and_deeper_beats_shallower(self):
        deep = os.path.join(self.watch, "a", "b")
        f = self.make_file(deep, "x.pdf")
        self.db.rules = [rule(1, "pdf", "DELETE", priority=5),
                         rule(2, "pdf", "ARCHIVE", priority=5, folder=os.path.join(self.watch, "a")),
                         rule(3, "pdf", "DELETE", priority=5, folder=deep)]
        self.assertEqual(self.engine.evaluate_file(self.meta(f, self.old))["rule_id"], 3)
        self.db.rules = [rule(1, "pdf", "DELETE", priority=5),
                         rule(2, "pdf", "ARCHIVE", priority=5, folder=os.path.join(self.watch, "a"))]
        self.assertEqual(self.engine.evaluate_file(self.meta(f, self.old))["rule_id"], 2)

    def test_05e_priority_still_comes_before_folder(self):
        f = self.make_file(os.path.join(self.watch, "a"), "x.pdf")
        self.db.rules = [rule(1, "pdf", "DELETE", priority=9),
                         rule(2, "pdf", "ARCHIVE", priority=5, folder=os.path.join(self.watch, "a"))]
        self.assertEqual(self.engine.evaluate_file(self.meta(f, self.old))["rule_id"], 1)

    # --------------------------------------------- 2) العمليات على الملفات
    def test_06_protected_file_is_never_touched(self):
        self.db.rules = [rule(1, "ALL", "DELETE")]
        f = self.make_file(self.watch, "important.pdf", ts=self.old)
        self.db.protected.add(f)
        self.set_scan([self.meta(f, self.old)])
        summary = self.engine.run_scan()
        self.assertTrue(os.path.exists(f))
        self.assertEqual(summary["protected"], 1)

    def test_07_delete_rule_moves_to_quarantine_not_deleted(self):
        self.db.rules = [rule(1, "tmp", "DELETE")]
        f = self.make_file(self.watch, "cache.tmp")
        self.set_scan([self.meta(f)])
        summary = self.engine.run_scan()
        self.assertEqual(summary["quarantined"], 1)
        self.assertFalse(os.path.exists(f))
        entry = self.engine._active_quarantine()[0]
        self.assertTrue(os.path.exists(entry["stored_path"]))   # لسا موجود بالحجر

    def test_08_archive_rule_moves_to_archive_folder(self):
        self.db.rules = [rule(1, "pdf", "ARCHIVE", max_age_days=30)]
        f = self.make_file(self.watch, "old.pdf", ts=self.old)
        self.set_scan([self.meta(f, self.old)])
        summary = self.engine.run_scan()
        self.assertEqual(summary["archived"], 1)
        self.assertFalse(os.path.exists(f))
        self.assertEqual(len(os.listdir(self.engine.archive_dir)), 1)

    def test_09_same_filename_in_two_folders_recovered_correctly(self):
        self.db.rules = [rule(1, "tmp", "DELETE")]
        f1 = self.make_file(os.path.join(self.watch, "a"), "cache.tmp", content="AAA")
        f2 = self.make_file(os.path.join(self.watch, "b"), "cache.tmp", content="BBB")
        self.set_scan([self.meta(f1), self.meta(f2)])
        self.engine.run_scan()
        entries = {e["original_path"]: e["quarantine_id"]
                   for e in self.engine._active_quarantine()}
        self.assertEqual(len(entries), 2)
        self.assertTrue(self.engine.recover_file(entries[f1]))
        self.assertTrue(self.engine.recover_file(entries[f2]))
        self.assertEqual(self.read(f1), "AAA")   # كل ملف رجع لمكانه ومحتواه الصح
        self.assertEqual(self.read(f2), "BBB")

    def test_10_recovery_never_overwrites_existing_file(self):
        self.db.rules = [rule(1, "tmp", "DELETE")]
        f = self.make_file(self.watch, "cache.tmp", content="OLD")
        self.set_scan([self.meta(f)])
        self.engine.run_scan()
        self.make_file(self.watch, "cache.tmp", content="NEWER")   # ملف جديد بنفس المكان
        qid = self.engine._active_quarantine()[0]["quarantine_id"]
        self.assertTrue(self.engine.recover_file(qid))
        self.assertEqual(self.read(f), "NEWER")                      # ما انمسح
        self.assertTrue(os.path.exists(os.path.join(self.watch, "cache (recovered 1).tmp")))

    # ------------------------------------------------- 3) الحذف النهائي (الحجر)
    def test_11_reaper_respects_default_15_days(self):
        self.db.rules = [rule(1, "tmp", "DELETE")]
        f = self.make_file(self.watch, "cache.tmp")
        self.set_scan([self.meta(f)])
        self.engine.run_scan()
        stored = self.engine._active_quarantine()[0]["stored_path"]
        self.assertEqual(self.engine.clean_quarantine(now=datetime.now() + timedelta(days=10)), 0)
        self.assertTrue(os.path.exists(stored))
        self.assertEqual(self.engine.clean_quarantine(now=datetime.now() + timedelta(days=20)), 1)
        self.assertFalse(os.path.exists(stored))

    def test_12_reaper_uses_user_setting(self):
        self.db.settings["quarantine_retention_days"] = "3"
        self.db.rules = [rule(1, "tmp", "DELETE")]
        f = self.make_file(self.watch, "cache.tmp")
        self.set_scan([self.meta(f)])
        self.engine.run_scan()
        self.assertEqual(self.engine.clean_quarantine(now=datetime.now() + timedelta(days=5)), 1)

    # --------------------------------------------------- 4) الأخطاء والتزامن
    def test_13_missing_file_is_skipped_without_crash(self):
        self.db.rules = [rule(1, "tmp", "DELETE")]
        ghost = os.path.join(self.watch, "ghost.tmp")      # ما انعمل أصلًا
        self.set_scan([self.meta(ghost)])
        summary = self.engine.run_scan()
        self.assertEqual(summary["status"], "done")
        self.assertEqual(summary["skipped"], 1)

    def test_14_bad_metadata_does_not_abort_the_scan(self):
        self.db.rules = [rule(1, "tmp", "DELETE")]
        good = self.make_file(self.watch, "good.tmp")
        self.set_scan([{"name": "no_path_field"}, self.meta(good)])   # الأول ناقص "path"
        summary = self.engine.run_scan()
        self.assertEqual(summary["status"], "done")
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["quarantined"], 1)       # الملف السليم انعالج
        self.assertFalse(os.path.exists(good))

    def test_15_second_scan_while_one_is_running_returns_busy(self):
        release = threading.Event()

        def slow_scanner():
            release.wait(5)
            return iter([])

        self.engine.scanner = slow_scanner
        worker = threading.Thread(target=self.engine.run_scan)
        worker.start()
        time.sleep(0.3)
        self.assertEqual(self.engine.run_scan("auto")["status"], "busy")
        release.set()
        worker.join()

    def test_16_scheduler_survives_errors_and_keeps_running(self):
        calls = []

        def broken_scanner():
            calls.append(1)
            raise RuntimeError("boom")

        self.db.settings["scan_mode"] = "auto"
        self.engine.scanner = broken_scanner
        self.engine.poll_seconds = 1
        self.engine._interval_override = 1      # للاختبار فقط: مسح كل ثانية
        self.engine.start_scheduler()
        time.sleep(5)
        self.assertTrue(self.engine._sched_thread.is_alive())   # الخيط ما مات
        self.assertGreaterEqual(len(calls), 2)                  # وكرر المحاولة


if __name__ == "__main__":
    unittest.main(verbosity=2)
