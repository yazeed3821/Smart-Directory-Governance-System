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

# On the Windows test machine, reading a file updated its last-access time.
# Since other programs can also update it, use modified time for rule age.
USE_MODIFIED_FOR_AGE = True

# Extension format. True -> ".pdf"   False -> "pdf"
# Must match what Role 4's rule form saves into Lifecycle_Rules.extension.
EXTENSION_WITH_DOT = True

# The app's own data folder (never scan its database or stored files)
APP_DATA_DIR = Path.home() / "SDGS_Data"
QUARANTINE_DIR = APP_DATA_DIR / "Quarantine"
ARCHIVE_DIR = APP_DATA_DIR / "Archive"

# ---------------------------------------------------------------------------
# Hardcoded safety exclusions (never touched, regardless of user settings)
# ---------------------------------------------------------------------------

def _build_system_exclusions():
    paths = [APP_DATA_DIR, QUARANTINE_DIR, ARCHIVE_DIR]

    if sys.platform.startswith("win"):
        sys_drive = os.environ.get("SystemDrive", "C:") + os.sep
        win_dir = os.environ.get("SystemRoot", os.path.join(sys_drive, "Windows"))
        paths += [
            win_dir,
            os.environ.get("ProgramFiles", os.path.join(sys_drive, "Program Files")),
            os.environ.get("ProgramFiles(x86)", os.path.join(sys_drive, "Program Files (x86)")),
            os.environ.get("ProgramData", os.path.join(sys_drive, "ProgramData")),
            os.environ.get("APPDATA", os.path.join(str(Path.home()), "AppData", "Roaming")),
            os.environ.get("LOCALAPPDATA", os.path.join(str(Path.home()), "AppData", "Local")),
            Path.home() / "AppData",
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
    """Absolute normalized path; resolve Windows aliases for safe comparisons."""
    value = os.fspath(path)
    if os.name == "nt":
        # Extended-length paths have a different textual prefix for the same path.
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
    normalized = os.path.normcase(os.path.abspath(value))
    if os.name == "nt":
        # realpath resolves existing 8.3 names and other filesystem aliases.
        normalized = os.path.normcase(os.path.realpath(normalized))
    return normalized


def _under(path, folder):
    """Fast check for paths that are already normalized (no disk access)."""
    if path == folder:
        return True
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def _is_inside(path, folder):
    """True if `path` is `folder` itself or somewhere under it."""
    return _under(_norm(path), _norm(folder))


SYSTEM_EXCLUSIONS = _build_system_exclusions()


def is_blocked_path(path):
    """Return True for drive roots, excluded system/app paths, or invalid paths."""
    try:
        if path is None:
            return True
        value = os.fspath(path)
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            return True
        raw_drive, raw_tail = os.path.splitdrive(value.strip())
        if raw_drive and raw_tail in ("", "/", "\\"):
            return True  # "C:", "C:\\", "C:/" before path resolution
        normalized = _norm(value)
        drive, tail = os.path.splitdrive(normalized)
        if drive and tail in ("", os.sep):
            return True
        return any(_is_inside(normalized, excluded) for excluded in SYSTEM_EXCLUSIONS)
    except Exception:
        return True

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
                    # `blocked` is normalized already; keep the hot loop disk-free.
                    full_key = os.path.normcase(full)
                    if any(_under(full_key, b) for b in blocked):
                        continue

                    st = entry.stat(follow_symlinks=False)

                    # Symlinks / junctions: skip entirely (prevents infinite loops)
                    if _is_link(entry, st):
                        continue

                    if entry.is_dir(follow_symlinks=False):
                        stack.append(full)
                    elif entry.is_file(follow_symlinks=False):
                        # Office creates a hidden "~$name.docx" lock file while a document is open.
                        # It is not a user file: moving it would disturb the open document.
                        if entry.name.startswith("~$"):
                            continue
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
    # Keep the self-test outside Windows' AppData\Local\Temp exclusion.
    base = tempfile.mkdtemp(dir=str(Path.home()))
    try:
        assert is_blocked_path(APP_DATA_DIR)
        assert is_blocked_path(QUARANTINE_DIR)
        assert is_blocked_path(ARCHIVE_DIR)
        assert is_blocked_path(APP_DATA_DIR / "sdgs_database.db")
        assert is_blocked_path("") and is_blocked_path("   ") and is_blocked_path(None)
        assert not is_blocked_path(Path.home())
        assert not is_blocked_path(base)
        if sys.platform.startswith("win"):
            assert is_blocked_path("C:\\")
            assert is_blocked_path("c:/windows/system32")
            assert is_blocked_path("C:/Program Files")
            assert is_blocked_path(Path.home() / "AppData")
            assert is_blocked_path(Path.home() / "AppData" / "Local")
            downloads = str(Path.home() / "Downloads").replace("\\", "/").upper()
            assert not is_blocked_path(downloads)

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
        


