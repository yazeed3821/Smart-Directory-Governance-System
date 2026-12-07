"""
SDGS - Role 3: Core Governance Engine
=====================================
Rule evaluation, conflict resolution, file operations (quarantine / archive /
recover / reaper) and the dual-mode (auto / manual) scan scheduler.

INTERFACE CONTRACT (agree these with Roles 1 and 2)
---------------------------------------------------
Role 1 `db` object/module must provide:
    get_all_rules()            -> list[dict] keys: rule_id, extension, min_size (MB),
                                  max_age_days, action, priority
                                  (optional key "is_active"; missing = active)
    is_file_protected(path)    -> bool
    log_action(action_taken, file_name, original_path,
               quarantine_id=None, stored_path=None) -> log_id
    add_protected_file(path)   -> id (returns the existing id if already protected)
    get_quarantine_logs()      -> list[dict] of ALL log rows that carry a
                                  quarantine_id. keys: log_id, quarantine_id,
                                  action_taken, original_path, stored_path, timestamp
    get_setting(key)           -> str | None
    set_setting(key, value)
  => Activity_Logs therefore needs two extra columns: quarantine_id TEXT, stored_path TEXT.
  => Settings keys used: scan_mode, scan_interval_days, quarantine_retention_days,
     last_scan_time (extra key, written by the scheduler).

Role 2 `scanner` is a callable returning an iterable of metadata dicts:
    path, name, extension, size_mb, created, modified, accessed
    (datetimes or epoch floats). Role 2 may add "age_date" to override which
    timestamp the rule engine uses (the last-access fallback described in the task doc).

UNIQUE-ID SCHEME
----------------
Every file moved into Quarantine/Archive gets a uuid4 hex `quarantine_id`.
Stored filename = "<quarantine_id>__<original_name>". Recovery/cleanup look
files up by quarantine_id, never by raw filename.
"""
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta
from functools import lru_cache

DEFAULT_SCAN_INTERVAL_DAYS = 15
DEFAULT_RETENTION_DAYS = 15
# "Recovery Failed - File Missing" closes the entry too: the stored file is gone (for example
# deleted by hand), so it can never be restored and must not stay in the lists forever.
TERMINAL_ACTIONS = {"File Recovered", "Permanent_Deletion", "Recovery Failed - File Missing"}
RESTORABLE_ACTIONS = ("Moved to Quarantine", "Archived")
# Expired quarantine files are cleaned when the scheduler starts and then this often.
# Kept as a named constant so it can be shortened while checking.
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60


# ----------------------------------------------------------------- helpers
def _to_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value)
    return datetime.fromisoformat(str(value))


def _norm_ext(ext):
    return (ext or "").lower().lstrip(".")


def _is_wildcard(ext):
    return _norm_ext(ext) in ("all", "*", "")


@lru_cache(maxsize=4096)
def _norm_path(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _in_folder(path, folder):
    """True when `path` is the folder itself or anywhere below it."""
    path, folder = _norm_path(path), _norm_path(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _unique_path(path):
    """Return path, or 'name (recovered N).ext' if something already exists there."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(f"{base} (recovered {n}){ext}"):
        n += 1
    return f"{base} (recovered {n}){ext}"


# ------------------------------------------------------------------ engine

def _drop_partial_copy(source, target):
    """Windows can copy a file that is open in another program but then fail to delete the
    original. shutil.move leaves the copy behind. If the original is still in place, the
    move did not happen, so the leftover copy is removed (best effort, never raises)."""
    try:
        if os.path.exists(source) and os.path.exists(target):
            os.remove(target)
    except OSError:
        pass

class GovernanceEngine:
    def __init__(self, db, scanner, data_root=None, log_ignored=False, poll_seconds=5):
        self.db = db
        self.scanner = scanner
        self.data_root = data_root or os.path.join(os.path.expanduser("~"), "SDGS_Data")
        # Kept OUTSIDE monitored folders so the scanner never re-scans our own output.
        # Role 2: add these two paths to the scanner's safety exclusion list.
        self.quarantine_dir = os.path.join(self.data_root, "Quarantine")
        self.archive_dir = os.path.join(self.data_root, "Archive")
        self.log_ignored = log_ignored  # logging every untouched file floods the log
        self.poll_seconds = poll_seconds

        self._scan_lock = threading.Lock()          # "scan in progress" flag
        self._stop = threading.Event()
        self._sched_thread = None
        self._interval_override = None              # seconds; for testing only

    # ---------------------------------------------------------- settings
    def _setting(self, key, default):
        try:
            v = self.db.get_setting(key)
        except Exception:
            v = None
        return default if v in (None, "") else v

    def _int_setting(self, key, default):
        try:
            return max(1, int(self._setting(key, default)))
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------- rule evaluation
    def _sorted_rules(self):
        rules = [r for r in self.db.get_all_rules() if r.get("is_active", True)]
        # priority DESC; tie-break 1: a rule tied to a folder beats a global one, and a deeper
        # folder beats a shallower one; tie-break 2: specific extension beats ALL;
        # tie-break 3: lower rule_id (older rule) wins -> fully deterministic.
        return sorted(
            rules,
            key=lambda r: (-(r.get("priority") or 0),
                           -len(_norm_path(r["folder_path"])) if r.get("folder_path") else 0,
                           1 if _is_wildcard(r.get("extension")) else 0,
                           r.get("rule_id") or 0),
        )

    def evaluate_file(self, md, rules=None, now=None):
        """Algorithm 3: return the winning rule for this file, or None."""
        now = now or datetime.now()
        rules = rules if rules is not None else self._sorted_rules()
        ref = _to_dt(md.get("age_date")) or _to_dt(md.get("accessed")) or _to_dt(md.get("modified"))
        age_days = (now - ref).days if ref else 0
        ext = _norm_ext(md.get("extension"))
        size = md.get("size_mb") or 0
        for rule in rules:
            if not (_is_wildcard(rule.get("extension")) or _norm_ext(rule.get("extension")) == ext):
                continue
            if size < (rule.get("min_size") or 0):
                continue
            if age_days < (rule.get("max_age_days") or 0):
                continue
            folder = rule.get("folder_path")
            if folder and not _in_folder(md.get("path") or "", folder):
                continue
            return rule
        return None

    # -------------------------------------------------- file operations
    def _relocate(self, path, dest_root, action_label):
        """Shared by quarantine + archive. Returns quarantine_id or None on failure."""
        name = os.path.basename(path)
        if self.db.is_file_protected(path):  # defence in depth: re-check right before moving
            return None
        qid = uuid.uuid4().hex
        dest = os.path.join(dest_root, f"{qid}__{name}")
        try:
            os.makedirs(dest_root, exist_ok=True)
            shutil.move(path, dest)
        except (PermissionError, OSError) as exc:
            _drop_partial_copy(path, dest)
            self.db.log_action(f"Skipped - {type(exc).__name__}", name, path)
            return None
        self.db.log_action(action_label, name, path, quarantine_id=qid, stored_path=dest)
        return qid

    def move_to_quarantine(self, path):
        return self._relocate(path, self.quarantine_dir, "Moved to Quarantine")

    def archive_file(self, path):
        return self._relocate(path, self.archive_dir, "Archived")

    def _active_quarantine(self):
        """Quarantine entries only. Used ONLY by the permanent-deletion step, so the
        cleanup can never delete an archived file."""
        rows = self.db.get_quarantine_logs()
        closed = {r["quarantine_id"] for r in rows if r["action_taken"] in TERMINAL_ACTIONS}
        return [r for r in rows
                if r["action_taken"] == "Moved to Quarantine" and r["quarantine_id"] not in closed]

    def _active_restorable(self):
        """Quarantine AND archive entries that were not recovered or deleted later.
        Used by restore_file and list_restorable. Reads only the log, never the disk."""
        rows = self.db.get_quarantine_logs()
        closed = {r["quarantine_id"] for r in rows if r["action_taken"] in TERMINAL_ACTIONS}
        return [r for r in rows
                if r["action_taken"] in RESTORABLE_ACTIONS and r["quarantine_id"] not in closed]

    def restore_file(self, quarantine_id):
        """Restore ONE quarantined or archived file, identified by its unique id.

        Returns {'restored': bool, 'protected': bool, 'path': str, 'message': str}.
        The file goes back to its original path (never overwriting: '(recovered N)'),
        'File Recovered' is logged, then the final path is added to the protected list
        and 'Protected After Recovery' is logged."""
        result = {"restored": False, "protected": False, "path": "", "message": ""}
        entry = next((r for r in self._active_restorable()
                      if r["quarantine_id"] == quarantine_id), None)
        if entry is None:
            result["message"] = "Not found or already restored"
            return result
        src, dest = entry["stored_path"], entry["original_path"]
        name = os.path.basename(dest)
        if not src or not os.path.exists(src):
            self.db.log_action("Recovery Failed - File Missing", name, dest,
                               quarantine_id=quarantine_id)
            result["message"] = "File is missing from storage"
            return result
        final = dest
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            final = _unique_path(dest)  # never overwrite something that now lives there
            shutil.move(src, final)
        except (PermissionError, OSError) as exc:
            _drop_partial_copy(src, final)
            self.db.log_action(f"Recovery Failed - {type(exc).__name__}", name, dest,
                               quarantine_id=quarantine_id)
            result["message"] = "Could not move the file"
            return result
        self.db.log_action("File Recovered", name, final, quarantine_id=quarantine_id)
        result.update(restored=True, path=final, message="Restored")
        # Protect the final path so the next scan does not move the file again.
        # (add_protected_file returns the existing id when already protected = success.)
        try:
            self.db.add_protected_file(final)
            self.db.log_action("Protected After Recovery", os.path.basename(final), final,
                               quarantine_id=quarantine_id)
            result["protected"] = True
        except Exception as exc:  # the restore stays valid; report and log the failure
            try:
                self.db.log_action(f"Protection Failed - {type(exc).__name__}",
                                   os.path.basename(final), final,
                                   quarantine_id=quarantine_id)
            except Exception:
                pass
        return result

    def recover_file(self, quarantine_id):
        """Restore ONE file. True/False wrapper around restore_file()."""
        return bool(self.restore_file(quarantine_id)["restored"])

    def list_restorable(self, with_sizes=False, now=None):
        """Entries that can still be restored (quarantine and archive), newest first.

        days_left: retention days minus whole days since quarantined (min 0);
        None for archive entries. size_mb: None unless with_sizes=True, then the
        stored file's size in MB (0.0 if missing) and exists says whether the file is on disk. With with_sizes=False the disk is
        never touched."""
        now = now or datetime.now()
        retention = self._int_setting("quarantine_retention_days", DEFAULT_RETENTION_DAYS)
        out = []
        for r in sorted(self._active_restorable(), key=lambda r: r.get("log_id") or 0,
                        reverse=True):
            days_left = None
            if r["action_taken"] == "Moved to Quarantine":
                try:
                    age = (now - _to_dt(r["timestamp"])).days
                except (ValueError, TypeError, OverflowError):
                    age = 0
                days_left = max(0, retention - age)
            size_mb = exists = None
            if with_sizes:
                try:
                    size_mb = os.path.getsize(r["stored_path"]) / (1024 * 1024)
                    exists = True
                except (OSError, TypeError, ValueError):
                    size_mb, exists = 0.0, False
            out.append({
                "log_id": r.get("log_id"),
                "quarantine_id": r["quarantine_id"],
                "file_name": r.get("file_name") or os.path.basename(r["original_path"] or ""),
                "original_path": r["original_path"],
                "stored_path": r["stored_path"],
                "action_taken": r["action_taken"],
                "timestamp": r["timestamp"],
                "days_left": days_left,
                "size_mb": size_mb,
                "exists": exists,
            })
        return out

    def _clean_quarantine_unlocked(self, now=None):
        """The reaper, WITHOUT taking the scan lock (run_scan already holds it and the
        lock is not re-entrant). Permanently deletes QUARANTINE files older than the
        retention setting; archived files are never touched."""
        now = now or datetime.now()
        retention = self._int_setting("quarantine_retention_days", DEFAULT_RETENTION_DAYS)
        deleted = 0
        for r in self._active_quarantine():
            try:
                if now - _to_dt(r["timestamp"]) < timedelta(days=retention):
                    continue
            except (ValueError, TypeError):
                continue  # unreadable timestamp: leave the file alone
            name = os.path.basename(r["original_path"])
            try:
                if os.path.exists(r["stored_path"]):
                    os.remove(r["stored_path"])
                # if already gone we still log deletion, so the entry closes and isn't retried
            except (PermissionError, OSError) as exc:
                self.db.log_action(f"Deletion Skipped - {type(exc).__name__}", name,
                                   r["original_path"], quarantine_id=r["quarantine_id"])
                continue
            self.db.log_action("Permanent_Deletion", name, r["original_path"],
                               quarantine_id=r["quarantine_id"])
            deleted += 1
        return deleted

    def clean_quarantine(self, now=None):
        """Public cleanup. Takes the scan lock without waiting so it never overlaps a
        scan. Returns the number of deleted files, or None when a scan is running."""
        if not self._scan_lock.acquire(blocking=False):
            return None
        try:
            return self._clean_quarantine_unlocked(now)
        finally:
            self._scan_lock.release()

    # -------------------------------------------------------- scanning
    def is_scanning(self):
        return self._scan_lock.locked()

    def run_scan(self, trigger="manual", progress_cb=None):
        """Blocking scan. Returns a summary dict, or {'status': 'busy'} if one is running.
        Always returns a summary (status 'done' or 'error') - never raises."""
        if not self._scan_lock.acquire(blocking=False):
            return {"status": "busy", "trigger": trigger}
        summary = {"status": "done", "trigger": trigger, "scanned": 0, "quarantined": 0,
                   "archived": 0, "protected": 0, "ignored": 0, "skipped": 0, "reaped": 0,
                   "errors": 0}
        try:
            try:
                rules = self._sorted_rules()  # load once per scan, not once per file
                for md in self.scanner():
                    summary["scanned"] += 1
                    # Per-file try/except - one bad metadata dict must not abort the scan
                    try:
                        self._process_file(md, rules, summary)
                    except Exception as exc:
                        summary["errors"] += 1
                        name = (md.get("name") if isinstance(md, dict) else None) or "?"
                        path = (md.get("path") if isinstance(md, dict) else None) or ""
                        try:
                            self.db.log_action(
                                f"Scan Error - {type(exc).__name__}", name, path
                            )
                        except Exception:
                            pass  # never let logging itself kill the scan
                    # Progress is reported for EVERY file (protected/ignored included)
                    if progress_cb and summary["scanned"] % 100 == 0:
                        try:
                            progress_cb(summary)
                        except Exception:
                            pass  # a broken UI callback must not count as a scan error
            except Exception as exc:
                # The scanner itself (or rule loading) failed: stop this scan cleanly
                # but still hand the caller a summary so the UI is never left waiting.
                summary["status"] = "error"
                summary["error"] = type(exc).__name__
                summary["errors"] += 1
                try:
                    self.db.log_action(f"Scan Error - {type(exc).__name__}", "", "")
                except Exception:
                    pass
            if summary["status"] == "done":
                try:
                    summary["reaped"] = self._clean_quarantine_unlocked()
                    self.db.set_setting("last_scan_time", datetime.now().isoformat())
                except Exception as exc:
                    summary["errors"] += 1
                    try:
                        self.db.log_action(f"Scan Error - {type(exc).__name__}", "", "")
                    except Exception:
                        pass
            return summary
        finally:
            self._scan_lock.release()

    def _process_file(self, md, rules, summary):
        """Evaluate one file's metadata and apply the winning rule (may raise)."""
        path = md.get("path")
        if not path:
            raise KeyError("path")
        name = md.get("name") or os.path.basename(path)
        if self.db.is_file_protected(path):
            summary["protected"] += 1
            return
        rule = self.evaluate_file(md, rules)
        if rule is None:
            summary["ignored"] += 1
            if self.log_ignored:
                self.db.log_action("Ignored - No Rules Matched", name, path)
            return
        action = str(rule.get("action", "")).upper()
        if action in ("DELETE", "QUARANTINE"):
            ok = self.move_to_quarantine(path)
            summary["quarantined" if ok else "skipped"] += 1
        elif action == "ARCHIVE":
            ok = self.archive_file(path)
            summary["archived" if ok else "skipped"] += 1
        else:
            summary["skipped"] += 1

    def run_scan_async(self, trigger="manual", on_done=None, progress_cb=None):
        """For the UI: run in a worker thread so Tkinter never freezes.
        Returns False immediately if a scan is already running."""
        if self.is_scanning():
            return False

        def work():
            try:
                result = self.run_scan(trigger, progress_cb)
            except Exception as exc:  # run_scan shouldn't raise, but never leave the UI waiting
                result = {"status": "error", "trigger": trigger, "error": type(exc).__name__}
            if on_done:
                on_done(result)  # NOTE: Tkinter callers should hop back with root.after()

        threading.Thread(target=work, daemon=True, name=f"sdgs-scan-{trigger}").start()
        return True

    # ------------------------------------------------------- scheduler
    def _interval_seconds(self):
        if self._interval_override is not None:
            return self._interval_override
        return self._int_setting("scan_interval_days", DEFAULT_SCAN_INTERVAL_DAYS) * 86400

    def start_scheduler(self):
        """Start the background timer thread (call once at app startup)."""
        if self._sched_thread and self._sched_thread.is_alive():
            return
        self._stop.clear()
        self._sched_thread = threading.Thread(target=self._sched_loop, daemon=True,
                                              name="sdgs-scheduler")
        self._sched_thread.start()

    def stop_scheduler(self):
        self._stop.set()
        if self._sched_thread:
            self._sched_thread.join(timeout=self.poll_seconds + 2)

    def _sched_loop(self):
        next_run, last_interval = None, None
        next_cleanup = 0  # 0 = clean once as soon as the scheduler starts
        while not self._stop.is_set():
            # Cleanup of expired quarantine files: at start-up, then every
            # CLEANUP_INTERVAL_SECONDS, in manual AND auto mode. Guarded on its own so a
            # cleanup error can neither stop the thread nor block the auto-scan below.
            if time.time() >= next_cleanup:
                try:
                    if self.clean_quarantine() is not None:
                        next_cleanup = time.time() + CLEANUP_INTERVAL_SECONDS
                    # None = a scan holds the lock: keep next_cleanup, retry next tick
                except Exception as exc:
                    try:
                        self.db.log_action(f"Cleanup Error - {type(exc).__name__}", "", "")
                    except Exception:
                        pass
                    next_cleanup = time.time() + CLEANUP_INTERVAL_SECONDS  # no tight error loop
            # The WHOLE tick is guarded: no error (bad setting, bad timestamp, scan failure)
            # may kill the scheduler thread.
            try:
                # Re-read settings each tick so UI changes take effect without a restart.
                if str(self._setting("scan_mode", "manual")).strip().lower() != "auto":
                    next_run = None  # switching to manual/off cancels the pending timer
                else:
                    interval = self._interval_seconds()
                    if next_run is None or interval != last_interval:
                        base = time.time()
                        last = self._setting("last_scan_time", None)
                        if last and next_run is None and self._interval_override is None:
                            try:
                                base = _to_dt(last).timestamp()
                            except (ValueError, TypeError, OSError):
                                base = time.time()  # malformed last_scan_time: start fresh
                        next_run, last_interval = base + interval, interval
                    if time.time() >= next_run:
                        self.run_scan("auto")
                        next_run = time.time() + self._interval_seconds()
            except Exception as exc:
                try:
                    self.db.log_action(f"Auto-Scan Error - {type(exc).__name__}", "", "")
                except Exception:
                    pass
                next_run = time.time() + self._interval_seconds()  # avoid a tight error loop
            self._stop.wait(self.poll_seconds)