"""
scanner.py  --  Role 2: File Scanner (Metadata & OS Interface)
Smart Directory Governance System

What this module does (Algorithm 2 in the report):
  * Loads the monitored folders itself from Role 1's get_monitored_directories()
  * Walks them recursively (iterative, so very deep trees can't hit Python's
    recursion limit)
  * Returns a list of metadata dicts, one per file, each with a "path" key

Keys in every dict (matches the Interface Requirements in the task document):
    path, name, extension, size_mb, created, modified, accessed, age_date

Role 3's engine calls it with no arguments:
    files = scanner()
"""

import logging
import os
import sys
from datetime import datetime
from pathlib import Path

log = logging.getLogger("sdgs.scanner")

# ---------------------------------------------------------------------------
# Settings you can tweak
# ---------------------------------------------------------------------------

# Windows has had last-access-time updates switched OFF by default since Vista,
# so "accessed" is often stale. When True, "age_date" = last-modified date and
# Role 3's rule engine uses it first. Run check_atime_reliability() on your dev
# machine to confirm, then leave this True (safe default) or set False.
USE_MODIFIED_FOR_AGE = True

# Extension format. True -> ".pdf"   False -> "pdf"
# Must match what Role 4's rule form saves into Lifecycle_Rules.extension.
EXTENSION_WITH_DOT = True

# The app's own folders (never scan these, or quarantined files get re-processed)
APP_DATA_DIR = Path.home() / "SDGS_Data"
QUARANTINE_DIR = APP_DATA_DIR / "Quarantine"
ARCHIVE_DIR = APP_DATA_DIR / "Archive"

# ---------------------------------------------------------------------------
# Hardcoded safety exclusions (never touched, regardless of user settings)
# ---------------------------------------------------------------------------

def _build_system_exclusions():
    paths = [QUARANTINE_DIR, ARCHIVE_DIR]

    if sys.platform.startswith("win"):
        sys_drive = os.environ.get("SystemDrive", "C:") + os.sep
        win_dir = os.environ.get("SystemRoot", os.path.join(sys_drive, "Windows"))
        paths += [
            win_dir,
            os.environ.get("ProgramFiles", os.path.join(sys_drive, "Program Files")),
            os.environ.get("ProgramFiles(x86)", os.path.join(sys_drive, "Program Files (x86)")),
            os.environ.get("ProgramData", os.path.join(sys_drive, "ProgramData")),
            os.path.join(sys_drive, "$Recycle.Bin"),
            os.path.join(sys_drive, "System Volume Information"),
            os.path.join(sys_drive, "Recovery"),
        ]
    else:
        # Mostly for dev/testing on Linux or macOS
        paths += ["/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc",
                  "/sbin", "/sys", "/usr", "/var", "/System", "/Library"]

    return [_norm(p) for p in paths]


def _norm(path):
    """Absolute, normalized, case-folded on Windows (so comparisons are safe)."""
    return os.path.normcase(os.path.abspath(str(path)))


def _is_inside(path, folder):
    """True if `path` is `folder` itself or somewhere under it."""
    path, folder = _norm(path), _norm(folder)
    if path == folder:
        return True
    return path.startswith(folder.rstrip(os.sep) + os.sep)


SYSTEM_EXCLUSIONS = _build_system_exclusions()

# ---------------------------------------------------------------------------
# Windows file-attribute flags (used to detect symlinks/junctions/cloud files)
# ---------------------------------------------------------------------------
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_UNPINNED = 0x100000          # OneDrive "online-only"
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000  # Cloud placeholder

_CLOUD_FLAGS = (
    FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_UNPINNED
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)


def _is_link(entry, st=None):
    """True for symlinks AND Windows junctions/reparse points."""
    try:
        if entry.is_symlink():
            return True
        if st is None:
            st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True  # can't tell -> treat as unsafe, skip it


def _is_cloud_placeholder(st):
    """True for OneDrive / Google Drive 'online-only' files.

    We only look at attributes from stat(); we never open the file, so this
    can't trigger a download.
    """
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _CLOUD_FLAGS)


# ---------------------------------------------------------------------------
# Reading the monitored-folder list from Role 1's database.py
# ---------------------------------------------------------------------------

def _parse_dir_entry(item):
    """Turn whatever get_monitored_directories() returns into (path, is_excluded).

    Handles: "C:/folder", ("C:/folder",), (id, "C:/folder", 1), or a dict with
    keys like path / directory / dir_path and is_excluded / excluded / exclude.
    """
    if isinstance(item, str):
        return item, False

    if isinstance(item, dict):
        path = None
        for key in ("path", "directory", "dir_path", "folder", "full_path"):
            if item.get(key):
                path = item[key]
                break
        excluded = False
        for key in ("is_excluded", "excluded", "exclude", "is_exclusion"):
            if key in item:
                excluded = bool(item[key])
                break
        return path, excluded

    if isinstance(item, (tuple, list)):
        strs = [x for x in item if isinstance(x, str)]
        path = strs[0] if strs else None
        ints = [x for x in item if isinstance(x, (int, bool)) and not isinstance(x, str)]
        excluded = bool(ints[-1]) if len(ints) > 1 else False
        return path, excluded

    return None, False


def _load_monitored(get_dirs=None):
    """Return (roots, user_excluded) as lists of normalized paths."""
    if get_dirs is None:
        import database  # Role 1's module, lives next to this file in src/
        get_dirs = database.get_monitored_directories

    roots, excluded = [], []
    for item in get_dirs() or []:
        path, is_excluded = _parse_dir_entry(item)
        if not path:
            continue
        (excluded if is_excluded else roots).append(_norm(path))
    return roots, excluded


# ---------------------------------------------------------------------------
# Metadata extraction
# ---------------------------------------------------------------------------

def _ts(value):
    return datetime.fromtimestamp(value)


def extract_metadata(path, st):
    """Build the metadata dict for one file from its stat result."""
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    if not EXTENSION_WITH_DOT:
        ext = ext.lstrip(".")

    modified = _ts(st.st_mtime)
    accessed = _ts(st.st_atime)
    # On Windows st_ctime is the creation time; on Linux it's metadata-change
    # time, which is fine as a stand-in for testing.
    created = _ts(st.st_ctime)

    return {
        "path": path,
        "name": name,
        "extension": ext,
        "size_mb": round(st.st_size / (1024 * 1024), 4),
        "created": created,
        "modified": modified,
        "accessed": accessed,
        # Role 3's rule engine checks this key first. See USE_MODIFIED_FOR_AGE.
        "age_date": modified if USE_MODIFIED_FOR_AGE else accessed,
    }


# ---------------------------------------------------------------------------
# The scanner itself
# ---------------------------------------------------------------------------

def scan_monitored_directories(get_dirs=None):
    """Scan every monitored folder and return a list of file-metadata dicts.

    Called by the engine with no arguments:  scanner()
    `get_dirs` is only for testing (lets you pass a fake folder list).
    """
    roots, user_excluded = _load_monitored(get_dirs)
    blocked = SYSTEM_EXCLUSIONS + user_excluded

    results = []
    seen_dirs = set()  # real paths already visited -> loop protection

    for root in roots:
        if not os.path.isdir(root):
            log.warning("Monitored folder not found, skipping: %s", root)
            continue
        if any(_is_inside(root, b) for b in blocked):
            log.warning("Monitored folder is inside a protected/excluded area, skipping: %s", root)
            continue

        stack = [root]
        while stack:
            current = stack.pop()

            real = os.path.normcase(os.path.realpath(current))
            if real in seen_dirs:
                continue
            seen_dirs.add(real)

            try:
                entries = list(os.scandir(current))
            except (PermissionError, FileNotFoundError, OSError) as exc:
                log.warning("Cannot read folder %s: %s", current, exc)
                continue

            for entry in entries:
                try:
                    full = os.path.normpath(entry.path)

                    # Never touch system / app / user-excluded locations
                    if any(_is_inside(full, b) for b in blocked):
                        continue

                    st = entry.stat(follow_symlinks=False)

                    # Symlinks / junctions: skip entirely (prevents infinite loops)
                    if _is_link(entry, st):
                        continue

                    if entry.is_dir(follow_symlinks=False):
                        stack.append(full)
                    elif entry.is_file(follow_symlinks=False):
                        # Online-only cloud files: skip, never read them
                        if _is_cloud_placeholder(st):
                            log.info("Skipping cloud placeholder: %s", full)
                            continue
                        results.append(extract_metadata(full, st))

                except (PermissionError, FileNotFoundError, OSError) as exc:
                    # One bad file must never abort the whole scan
                    log.warning("Skipping %s: %s", entry.path, exc)
                    continue

    return results


# The engine does GovernanceEngine(db, scanner) and calls scanner() -> this.
scanner = scan_monitored_directories


# ---------------------------------------------------------------------------
# Dev-machine helper for the [New] last-accessed-time task
# ---------------------------------------------------------------------------

def check_atime_reliability():
    """Run this once on your Windows dev machine and note the result in the report.

    It creates a temp file, waits, reads it, and sees if last-access-time moved.
    If it did NOT move, Windows last-access updates are disabled and
    USE_MODIFIED_FOR_AGE = True is the right choice.
    """
    import tempfile
    import time

    with tempfile.NamedTemporaryFile(delete=False, suffix=".txt") as f:
        f.write(b"atime test")
        tmp = f.name
    try:
        before = os.stat(tmp).st_atime
        time.sleep(2)
        with open(tmp, "rb") as f:
            f.read()
        after = os.stat(tmp).st_atime
        reliable = after > before
        print("Last-access time updated after reading the file:", reliable)
        print("=> Keep USE_MODIFIED_FOR_AGE = True" if not reliable
              else "=> accessed is usable, but modified is still the safer choice")
        return reliable
    finally:
        os.remove(tmp)


# ---------------------------------------------------------------------------
# Quick self-test:  python scanner.py
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import shutil
    import tempfile

    logging.basicConfig(level=logging.INFO)
    base = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(base, "docs", "sub"))
        os.makedirs(os.path.join(base, "skipme"))
        for rel in ("a.PDF", "docs/b.txt", "docs/sub/c.jpg", "skipme/d.txt"):
            with open(os.path.join(base, rel), "wb") as f:
                f.write(b"x" * 2048)
        try:
            os.symlink(base, os.path.join(base, "docs", "loop"))  # loop trap
        except (OSError, NotImplementedError):
            pass

        fake_dirs = lambda: [
            {"path": base, "is_excluded": 0},
            {"path": os.path.join(base, "skipme"), "is_excluded": 1},
        ]
        found = scan_monitored_directories(fake_dirs)
        for meta in found:
            print(meta["name"], meta["extension"], meta["size_mb"])

        names = sorted(m["name"] for m in found)
        assert names == ["a.PDF", "b.txt", "c.jpg"], names
        assert all("path" in m for m in found)
        print("Self-test passed: %d files, symlink loop and excluded folder handled." % len(found))
    finally:
        shutil.rmtree(base, ignore_errors=True)
        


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

    def get_quarantine_logs(self):
        return [r for r in self.logs if r["quarantine_id"]]

    def get_setting(self, key):
        return self.settings.get(key)

    def set_setting(self, key, value):
        self.settings[key] = value


def rule(rule_id, ext, action, priority=1, min_size=0, max_age_days=0):
    return {"rule_id": rule_id, "extension": ext, "action": action,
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
