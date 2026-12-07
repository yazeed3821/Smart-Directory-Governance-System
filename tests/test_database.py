import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import database
from database import DatabaseManager

@contextmanager
def _open(path):
    """Like `with sqlite3.connect(path) as con`, but the connection is really closed afterwards.
    (sqlite3's own `with` only commits; on Windows an unclosed connection locks the file.)"""
    con = sqlite3.connect(path)
    try:
        with con:
            yield con
    finally:
        con.close()


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'test.db'
        self.db = DatabaseManager(self.path)
    def tearDown(self):
        self.temp.cleanup()
    def test_defaults_and_restart(self):
        self.assertEqual(self.db.get_setting('scan_mode'),'manual')   # D1: default is manual
        for key in ('scan_interval_days','quarantine_retention_days'):
            self.assertEqual(self.db.get_setting(key),'15')
        self.db.set_setting('scan_mode','manual')
        self.assertEqual(DatabaseManager(self.path).get_setting('scan_mode'),'manual')
    def test_rule_crud_contract_and_priority(self):
        a = self.db.insert_rule('pdf',0.5,180,'archive',1)
        b = self.db.insert_rule('ALL',0,30,'delete',5)
        rules = self.db.get_all_rules()
        self.assertEqual([r['rule_id'] for r in rules],[b,a])
        self.assertEqual(set(rules[0]),{'rule_id','extension','min_size','max_age_days','action','priority','name','folder_path'})
        self.assertTrue(self.db.update_rule(a,'.txt',2,60,'archive',8))
        self.assertEqual(self.db.get_all_rules()[0]['extension'],'.txt')
        self.assertTrue(self.db.delete_rule(a))
        self.assertFalse(self.db.delete_rule(a))
    def test_rule_name_is_optional_and_trimmed(self):
        a = self.db.insert_rule('pdf',0,30,'archive',1,name='  Old PDFs ')
        b = self.db.insert_rule('tmp',0,0,'delete',2)
        names = {r['rule_id']: r['name'] for r in self.db.get_all_rules()}
        self.assertEqual(names[a],'Old PDFs')
        self.assertIsNone(names[b])
        self.db.update_rule(a,'pdf',0,30,'archive',1,name='   ')
        self.assertIsNone({r['rule_id']: r['name'] for r in self.db.get_all_rules()}[a])
    def test_old_database_without_name_column_is_upgraded(self):
        old = Path(self.temp.name)/'old_rules.db'
        with _open(old) as con:
            con.execute('CREATE TABLE Lifecycle_Rules(rule_id INTEGER PRIMARY KEY AUTOINCREMENT, extension TEXT NOT NULL, min_size REAL NOT NULL DEFAULT 0, max_age_days INTEGER NOT NULL DEFAULT 0, action TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0)')
            con.execute("INSERT INTO Lifecycle_Rules(extension,action) VALUES('.pdf','archive')")
        db = DatabaseManager(old)
        rules = db.get_all_rules()
        self.assertEqual((rules[0]['extension'],rules[0]['name'],rules[0]['folder_path']),('.pdf',None,None))
        DatabaseManager(old)          # opening a second time must not fail
    def test_rule_folder_scope_is_optional_and_normalised(self):
        folder = Path(self.temp.name)/'docs'
        a = self.db.insert_rule('pdf',0,30,'archive',1,name='Scoped',folder_path=folder)
        b = self.db.insert_rule('tmp',0,0,'delete',2)
        rules = {r['rule_id']: r for r in self.db.get_all_rules()}
        self.assertEqual(rules[a]['folder_path'], database._path(folder))
        self.assertIsNone(rules[b]['folder_path'])
        self.assertTrue(self.db.update_rule(a,'pdf',0,30,'archive',1,name='Scoped',folder_path=None))
        self.assertIsNone({r['rule_id']: r for r in self.db.get_all_rules()}[a]['folder_path'])
    def test_identical_rule_is_refused(self):
        self.db.insert_rule('pdf',5,30,'archive',3,name='A',folder_path=Path(self.temp.name))
        with self.assertRaises(ValueError):
            self.db.insert_rule('.PDF',5,30,'archive',3,name='a',folder_path=Path(self.temp.name))   # same name
        self.db.insert_rule('tmp',0,7,'delete',1)
        with self.assertRaises(ValueError):
            self.db.insert_rule('tmp',0,7,'delete',1)                                               # all fields equal
        self.db.insert_rule('tmp',0,7,'delete',1,folder_path=Path(self.temp.name))                   # other folder: allowed
        self.assertEqual(len(self.db.get_all_rules()),3)
    def test_rule_names_must_be_unique_but_empty_is_allowed(self):
        self.db.insert_rule('pdf',0,1,'archive',1,name='Same')
        with self.assertRaises(ValueError):
            self.db.insert_rule('docx',0,2,'archive',2,name='same')
        self.db.insert_rule('docx',0,2,'archive',2)
        self.db.insert_rule('xlsx',0,3,'archive',3,name='  ')
        self.assertEqual(len(self.db.get_all_rules()),3)
    def test_update_may_keep_own_name_but_not_take_anothers(self):
        a = self.db.insert_rule('pdf',0,1,'archive',1,name='One')
        b = self.db.insert_rule('docx',0,2,'archive',2,name='Two')
        self.assertTrue(self.db.update_rule(a,'pdf',0,5,'archive',1,name='One'))
        with self.assertRaises(ValueError):
            self.db.update_rule(b,'docx',0,2,'archive',2,name='One')
    def test_rule_validation(self):
        for values in [('pdf',-1,0,'archive',0),('pdf',0,-1,'archive',0),('pdf',0,1.5,'archive',0),('pdf',float('nan'),0,'archive',0),('pdf',0,0,'bad',0)]:
            with self.assertRaises(ValueError): self.db.insert_rule(*values)
        self.assertEqual(self.db.get_all_rules(),[])
    def test_protection(self):
        p = Path(self.temp.name)/'report.pdf'
        a = self.db.add_protected_file(p)
        self.assertEqual(a,self.db.add_protected_file(p.parent/'.'/p.name))
        self.assertTrue(self.db.is_file_protected(p))
        self.assertEqual(len(self.db.get_protected_files()),1)
        self.assertTrue(self.db.remove_protected_file(p))
        self.assertFalse(self.db.is_file_protected(p))
    def test_duplicate_names_and_all_quarantine_events(self):
        self.db.log_action('Quarantined','same.pdf','folder-a/same.pdf',quarantine_id='id-a',stored_path='q/id-a.pdf')
        self.db.log_action('Quarantined','same.pdf','folder-b/same.pdf',quarantine_id='id-b',stored_path='q/id-b.pdf')
        self.db.log_action('Restored','same.pdf','folder-a/same.pdf',quarantine_id='id-a')
        self.db.log_action('Ignored','other.pdf','other.pdf')
        rows = self.db.get_quarantine_logs()
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[1]['original_path'],'folder-b/same.pdf')
        self.assertEqual(rows[1]['stored_path'],'q/id-b.pdf')
        self.assertTrue({'log_id','quarantine_id','action_taken','original_path','stored_path','timestamp'} <= set(rows[0]))
        self.assertEqual(len(self.db.get_logs()),4)
    def test_arbitrary_settings(self):
        value = "2026-10-07T11:45:04"
        self.db.set_setting('last_scan_time',value)
        self.assertEqual(self.db.get_setting('last_scan_time'),value)
        self.db.set_setting("custom'key", "value'); DROP TABLE Settings;--")
        self.assertEqual(self.db.get_setting("custom'key"),"value'); DROP TABLE Settings;--")
        self.assertIsNone(self.db.get_setting('missing'))
        self.assertEqual(self.db.get_setting('missing','fallback'),'fallback')
    def test_setting_validation(self):
        for key,value in [('scan_mode','bad'),('scan_interval_days',0),('quarantine_retention_days',-1)]:
            with self.assertRaises(ValueError): self.db.set_setting(key,value)
    def test_monitored_and_excluded(self):
        p = Path(self.temp.name)/'documents'
        i = self.db.add_monitored_directory(p)
        self.assertEqual(i,self.db.add_monitored_directory(p,True))
        self.assertEqual(self.db.get_monitored_directories()[0]['is_excluded'],1)
        self.db.add_monitored_directory(p,False)
        self.assertEqual(self.db.get_monitored_directories()[0]['is_excluded'],0)
        self.assertTrue(self.db.remove_monitored_directory(p))
        self.assertEqual(self.db.get_monitored_directories(),[])
    def test_original_schema_migration(self):
        old = Path(self.temp.name)/'old.db'
        with _open(old) as con:
            con.execute('CREATE TABLE Activity_Logs(log_id INTEGER PRIMARY KEY, file_name TEXT, original_path TEXT, action_taken TEXT, timestamp TEXT)')
            con.execute("INSERT INTO Activity_Logs VALUES(1,'a.pdf','a.pdf','Ignored','2026-01-01')")
        db = DatabaseManager(old)
        self.assertEqual(db.get_logs()[0]['file_name'],'a.pdf')
        db.log_action('Quarantined','a.pdf','a.pdf','id','q/id')
        self.assertEqual(db.get_quarantine_logs()[0]['quarantine_id'],'id')
    def test_threads(self):
        def write(i):
            return self.db.log_action('Ignored',f'{i}.txt',f'folder/{i}.txt')
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(write,range(80)))
        self.assertEqual(len(set(ids)),80)
        self.assertEqual(len(self.db.get_logs()),80)
    def test_module_helpers(self):
        database.initialize_database(self.path)
        rid = database.insert_rule('ALL',0,15,'archive')
        self.assertEqual(database.get_all_rules()[0]['rule_id'],rid)
        database.set_setting('last_scan_time','test')
        self.assertEqual(database.get_setting('last_scan_time'),'test')
    def test_integrity_and_aliases(self):
        self.db.addProtectedFile(Path(self.temp.name)/'a.pdf')
        self.assertEqual(len(self.db.get_protected_files()),1)
        self.assertEqual(self.db.retrieveRules(),[])
        with _open(self.path) as con:
            self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0],'ok')

if __name__ == '__main__':
    unittest.main(verbosity=2)
