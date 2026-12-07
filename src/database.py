"""SDGS SQLite persistence. Standard library only; no file operations.

Use DatabaseManager(db_path) for isolated databases or import module helpers.
Every operation opens/closes its own connection, including on worker threads.
"""
import math
import os
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().with_name('sdgs_database.db')


def _path(value):
    value = os.fspath(value)
    if not value.strip():
        raise ValueError('Path cannot be empty')
    # Windows normcase makes casing and slash spelling consistent on Windows.
    # Do not resolve symlinks: the scanner owns symlink exclusion.
    return os.path.normcase(os.path.abspath(os.path.expanduser(value)))


def _integer(value, name, minimum=None):
    if isinstance(value, bool):
        raise ValueError(f'{name} must be an integer')
    try:
        number = int(value)
        if float(value) != number:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f'{name} must be an integer') from None
    if minimum is not None and number < minimum:
        raise ValueError(f'{name} must be at least {minimum}')
    return number


class DatabaseManager:
    def __init__(self, db_path=DEFAULT_DB_PATH):
        if str(db_path) == ':memory:':
            raise ValueError('Use a file database; connections are per operation')
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize_database()

    def _connect(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        # Every log row is its own transaction. With the default setting each commit waits for
        # the disk, so a scan of 30,000 files took about 10 minutes on Windows (80% of the
        # time was spent waiting there). With synchronous=OFF the data is handed to Windows
        # without waiting. A crash of this program cannot damage the database (the journal
        # file still protects each write); only a sudden power loss in the middle of a write could.
        con.execute('PRAGMA synchronous=OFF')
        return con

    def initialize_database(self):
        con = self._connect()
        try:
            # Upgrade the report's original three-table schema without deleting rows.
            with con:
                existing = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='Activity_Logs'").fetchone()
                if existing:
                    columns = {r['name'] for r in con.execute('PRAGMA table_info(Activity_Logs)')}
                    for name in ('quarantine_id', 'stored_path'):
                        if name not in columns:
                            con.execute(f'ALTER TABLE Activity_Logs ADD COLUMN {name} TEXT')
                rule_columns = {r['name'] for r in con.execute('PRAGMA table_info(Lifecycle_Rules)')}
                for column in ('name', 'folder_path'):
                    if rule_columns and column not in rule_columns:
                        con.execute(f'ALTER TABLE Lifecycle_Rules ADD COLUMN {column} TEXT')
            con.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))
        finally:
            con.close()

    def _write(self, sql, params=(), return_id=False):
        con = self._connect()
        try:
            with con:
                cursor = con.execute(sql, params)
                return cursor.lastrowid if return_id else cursor.rowcount > 0
        finally:
            con.close()

    def _read(self, sql, params=()):
        con = self._connect()
        try:
            return [dict(row) for row in con.execute(sql, params)]
        finally:
            con.close()

    @staticmethod
    def _rule(extension, min_size, max_age_days, action, priority):
        extension = str(extension).strip().lower()
        if extension in ('all', '*'):
            extension = 'ALL'
        else:
            extension = '.' + extension.lstrip('.')
            if extension == '.' or any(c in extension for c in '/\\ '):
                raise ValueError('Use an extension such as .pdf or ALL')
        size = float(min_size)
        if not math.isfinite(size) or size < 0:
            raise ValueError('min_size must be a finite nonnegative MB value')
        action = str(action).strip().lower()
        # CHANGED (Role 5): 'move' removed. The engine only implements 'delete'
        # (= soft delete into Quarantine) and 'archive'; a 'move' rule would be skipped.
        if action not in ('delete', 'archive'):
            raise ValueError('action must be delete (quarantine) or archive')
        return (extension, size, _integer(max_age_days, 'max_age_days', 0), action,
                _integer(priority, 'priority'))

    @staticmethod
    def _clean_name(name):
        return (name or '').strip() or None

    @staticmethod
    def _folder(folder_path):
        """None / empty = the rule applies to every monitored folder."""
        if folder_path is None or not str(folder_path).strip():
            return None
        return _path(folder_path)

    def _check_rule_unique(self, con, rule, name, folder, own_id=None):
        """A rule is refused when (a) every form field equals an existing rule, or
        (b) another rule already has exactly the same (non-empty) name."""
        for row in con.execute('SELECT rule_id,extension,min_size,max_age_days,action,priority,name,folder_path '
                               'FROM Lifecycle_Rules'):
            if own_id is not None and row['rule_id'] == own_id:
                continue
            if name is not None and (row['name'] or '').strip().lower() == name.lower():
                raise ValueError(f"A rule named '{name}' already exists (rule #{row['rule_id']}). Choose another name.")
            same = (row['extension'], float(row['min_size']), row['max_age_days'], row['action'],
                    row['priority']) == (rule[0], float(rule[1]), rule[2], rule[3], rule[4])
            if same and (row['name'] or None) == name and (row['folder_path'] or None) == folder:
                raise ValueError(f"This rule already exists (rule #{row['rule_id']}).")

    def insert_rule(self, extension, min_size, max_age_days, action, priority=0, name=None, folder_path=None):
        rule = self._rule(extension, min_size, max_age_days, action, priority)
        name, folder = self._clean_name(name), self._folder(folder_path)
        con = self._connect()
        try:
            with con:
                self._check_rule_unique(con, rule, name, folder)
                return con.execute(
                    'INSERT INTO Lifecycle_Rules(extension,min_size,max_age_days,action,priority,name,folder_path) '
                    'VALUES(?,?,?,?,?,?,?)', rule + (name, folder)).lastrowid
        finally:
            con.close()

    def get_all_rules(self):
        return self._read('SELECT rule_id,extension,min_size,max_age_days,action,priority,name,folder_path '
                          'FROM Lifecycle_Rules ORDER BY priority DESC,rule_id')

    def update_rule(self, rule_id, extension, min_size, max_age_days, action, priority=0, name=None, folder_path=None):
        rule = self._rule(extension, min_size, max_age_days, action, priority)
        rid = _integer(rule_id, 'rule_id', 1)
        name, folder = self._clean_name(name), self._folder(folder_path)
        con = self._connect()
        try:
            with con:
                self._check_rule_unique(con, rule, name, folder, own_id=rid)
                return con.execute(
                    'UPDATE Lifecycle_Rules SET extension=?,min_size=?,max_age_days=?,action=?,priority=?,name=?,'
                    'folder_path=? WHERE rule_id=?', rule + (name, folder, rid)).rowcount > 0
        finally:
            con.close()

    def delete_rule(self, rule_id):
        return self._write('DELETE FROM Lifecycle_Rules WHERE rule_id=?', (_integer(rule_id,'rule_id',1),))

    def add_protected_file(self, full_path):
        path = _path(full_path)
        self._write('INSERT OR IGNORE INTO Protected_Files(full_path) VALUES(?)', (path,))
        return self._read('SELECT file_id FROM Protected_Files WHERE full_path=?',(path,))[0]['file_id']

    def remove_protected_file(self, full_path):
        return self._write('DELETE FROM Protected_Files WHERE full_path=?', (_path(full_path),))

    def is_file_protected(self, full_path):
        return bool(self._read('SELECT file_id FROM Protected_Files WHERE full_path=?', (_path(full_path),)))

    def get_protected_files(self):
        return self._read('SELECT file_id,full_path,date_added FROM Protected_Files ORDER BY file_id')

    def log_action(self, action_taken, file_name, original_path, quarantine_id=None, stored_path=None):
        # Preserve event paths exactly as supplied by the engine for recovery/audit.
        return self._write('INSERT INTO Activity_Logs(action_taken,file_name,original_path,quarantine_id,stored_path) VALUES(?,?,?,?,?)',
                           (str(action_taken),str(file_name),os.fspath(original_path),quarantine_id,
                            None if stored_path is None else os.fspath(stored_path)), True)

    def get_logs(self):
        return self._read('SELECT * FROM Activity_Logs ORDER BY log_id DESC')

    def get_quarantine_logs(self):
        # Include the entire event history, including restore/reap events.
        return self._read('SELECT * FROM Activity_Logs WHERE quarantine_id IS NOT NULL ORDER BY log_id')

    def get_setting(self, key, default=None):
        rows = self._read('SELECT setting_value FROM Settings WHERE setting_key=?',(str(key),))
        return rows[0]['setting_value'] if rows else default

    def set_setting(self, key, value):
        key, value = str(key), str(value)
        if not key.strip():
            raise ValueError('Setting key cannot be empty')
        if key == 'scan_mode' and value not in ('auto', 'manual'):
            raise ValueError('scan_mode must be auto or manual')
        if key in ('scan_interval_days','quarantine_retention_days'):
            value = str(_integer(value,key,1))
        return self._write('INSERT INTO Settings(setting_key,setting_value) VALUES(?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value',(key,value))

    def add_monitored_directory(self, full_path, is_excluded=False):
        excluded = _integer(is_excluded,'is_excluded',0) if not isinstance(is_excluded,bool) else int(is_excluded)
        if excluded not in (0,1):
            raise ValueError('is_excluded must be boolean or 0/1')
        path = _path(full_path)
        self._write('INSERT INTO Monitored_Directories(full_path,is_excluded) VALUES(?,?) ON CONFLICT(full_path) DO UPDATE SET is_excluded=excluded.is_excluded',(path,excluded))
        return self._read('SELECT directory_id FROM Monitored_Directories WHERE full_path=?',(path,))[0]['directory_id']

    def remove_monitored_directory(self, full_path):
        return self._write('DELETE FROM Monitored_Directories WHERE full_path=?',(_path(full_path),))

    def get_monitored_directories(self):
        return self._read('SELECT directory_id,full_path,is_excluded FROM Monitored_Directories ORDER BY directory_id')

    # Report class diagram names, backed by the same implementation.
    retrieveRules = get_all_rules
    addProtectedFile = add_protected_file
    removeProtectedFile = remove_protected_file
    addMonitoredDirectory = add_monitored_directory
    removeMonitoredDirectory = remove_monitored_directory
    getMonitoredDirectories = get_monitored_directories
    getSetting = get_setting
    setSetting = set_setting


_default_manager = None


def initialize_database(db_path=DEFAULT_DB_PATH):
    """Configure module helpers; call at startup before starting worker threads."""
    global _default_manager
    _default_manager = DatabaseManager(db_path)
    return _default_manager


def _manager():
    global _default_manager
    if _default_manager is None:
        _default_manager = DatabaseManager()
    return _default_manager


# Explicit wrappers preserve signatures for teammates importing functions.
def insert_rule(extension,min_size,max_age_days,action,priority=0,name=None,folder_path=None):
    return _manager().insert_rule(extension,min_size,max_age_days,action,priority,name,folder_path)
def get_all_rules():
    return _manager().get_all_rules()
def update_rule(rule_id,extension,min_size,max_age_days,action,priority=0,name=None,folder_path=None):
    return _manager().update_rule(rule_id,extension,min_size,max_age_days,action,priority,name,folder_path)
def delete_rule(rule_id):
    return _manager().delete_rule(rule_id)
def add_protected_file(full_path):
    return _manager().add_protected_file(full_path)
def remove_protected_file(full_path):
    return _manager().remove_protected_file(full_path)
def is_file_protected(full_path):
    return _manager().is_file_protected(full_path)
def get_protected_files():
    return _manager().get_protected_files()
def log_action(action_taken,file_name,original_path,quarantine_id=None,stored_path=None):
    return _manager().log_action(action_taken,file_name,original_path,quarantine_id,stored_path)
def get_logs():
    return _manager().get_logs()
def get_quarantine_logs():
    return _manager().get_quarantine_logs()
def get_setting(key,default=None):
    return _manager().get_setting(key,default)
def set_setting(key,value):
    return _manager().set_setting(key,value)
def add_monitored_directory(full_path,is_excluded=False):
    return _manager().add_monitored_directory(full_path,is_excluded)
def remove_monitored_directory(full_path):
    return _manager().remove_monitored_directory(full_path)
def get_monitored_directories():
    return _manager().get_monitored_directories()