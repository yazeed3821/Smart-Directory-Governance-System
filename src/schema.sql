-- CHANGED (Role 5): timestamps use 'localtime' (SQLite 'now' is UTC; the engine compares with local time).
-- Rule sizes use MB, matching the scanner's size_mb field.
CREATE TABLE IF NOT EXISTS Lifecycle_Rules (
 rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
 extension TEXT NOT NULL,
 min_size REAL NOT NULL DEFAULT 0 CHECK(min_size >= 0),
 max_age_days INTEGER NOT NULL DEFAULT 0 CHECK(max_age_days >= 0),
 action TEXT NOT NULL,
 priority INTEGER NOT NULL DEFAULT 0,
 name TEXT,
 folder_path TEXT
);
CREATE TABLE IF NOT EXISTS Protected_Files (
 file_id INTEGER PRIMARY KEY AUTOINCREMENT,
 full_path TEXT NOT NULL UNIQUE,
 date_added TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now','localtime'))
);
CREATE TABLE IF NOT EXISTS Activity_Logs (
 log_id INTEGER PRIMARY KEY AUTOINCREMENT,
 file_name TEXT NOT NULL,
 original_path TEXT NOT NULL,
 action_taken TEXT NOT NULL,
 timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now','localtime')),
 quarantine_id TEXT,
 stored_path TEXT
);
CREATE TABLE IF NOT EXISTS Settings (
 setting_key TEXT PRIMARY KEY,
 setting_value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS Monitored_Directories (
 directory_id INTEGER PRIMARY KEY AUTOINCREMENT,
 full_path TEXT NOT NULL UNIQUE,
 is_excluded INTEGER NOT NULL DEFAULT 0 CHECK(is_excluded IN (0,1))
);
CREATE INDEX IF NOT EXISTS idx_rules_priority ON Lifecycle_Rules(priority DESC, rule_id);
CREATE INDEX IF NOT EXISTS idx_logs_quarantine ON Activity_Logs(quarantine_id);
INSERT OR IGNORE INTO Settings VALUES ('scan_mode','manual');
INSERT OR IGNORE INTO Settings VALUES ('scan_interval_days','15');
INSERT OR IGNORE INTO Settings VALUES ('quarantine_retention_days','15');
