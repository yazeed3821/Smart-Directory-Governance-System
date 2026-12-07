import argparse
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

DEFAULT_DATA_ROOT = os.path.join(os.path.expanduser("~"), "SDGS_Data")
ALREADY_RUNNING = "SDGS is already running with this data folder. Close the other window first."


class InstanceLock:
    """Allows ONE running program per data folder.

    It keeps an exclusive lock on <data folder>/sdgs.lock. The operating system releases the
    lock when the program ends, even after a crash, so it can never stay locked by mistake."""

    def __init__(self, path):
        self.path = path
        self._file = None

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        handle = open(self.path, "a+")
        try:
            if os.path.getsize(self.path) == 0:
                handle.write("sdgs")
                handle.flush()
            handle.seek(0)
            if sys.platform.startswith("win"):
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._file = handle
        return True

    def release(self):
        if self._file:
            self._file.close()
            self._file = None


def build_app(data_root=DEFAULT_DATA_ROOT):
    import database
    import scanner as sc
    from governance_engine import GovernanceEngine

    os.makedirs(data_root, exist_ok=True)
    db = database.initialize_database(os.path.join(data_root, "sdgs_database.db"))
    engine = GovernanceEngine(db, sc.scanner, data_root=data_root)
    for folder in (data_root, engine.quarantine_dir, engine.archive_dir):
        norm = sc._norm(folder)
        if norm not in sc.SYSTEM_EXCLUSIONS:
            sc.SYSTEM_EXCLUSIONS.append(norm)
    return db, engine


def _tell_user(message):
    print(message)
    try:                                   # the packaged .exe has no console, so also show a window
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showwarning("SDGS", message)
        root.destroy()
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Smart Directory Governance System")
    parser.add_argument("--scan", action="store_true", help="run one scan and exit")
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT,
                        help="folder for the database, Quarantine and Archive")
    args = parser.parse_args(argv)

    lock = InstanceLock(os.path.join(args.data_root, "sdgs.lock"))
    if not lock.acquire():
        _tell_user(ALREADY_RUNNING)
        return 1
    try:
        db, engine = build_app(args.data_root)

        if args.scan:
            summary = engine.run_scan("manual")
            for key, value in summary.items():
                print(f"{key:12s}: {value}")
            return 0

        try:
            import ui
        except ImportError:
            print("The UI package (src/ui) is not available yet. Use:  python main.py --scan")
            return 1
        engine.start_scheduler()
        try:
            ui.run(db, engine)
        finally:
            engine.stop_scheduler()
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
