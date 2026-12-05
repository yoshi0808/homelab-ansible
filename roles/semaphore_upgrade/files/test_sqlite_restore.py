"""Exercise real SQLite WAL/restore paths; service and notification calls are mocked."""
from contextlib import closing, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'detached', Path(__file__).with_name('semaphore-upgrade-detached.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Same schema changes as upstream v2.20.1.sql. The checkpoint makes task_id's
# table declaration live in the main DB while the index declaration is in WAL.
# os._exit models a stopped process that leaves sidecars, without open handles.
MIGRATE = '''
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute('pragma wal_autocheckpoint=0')
c.execute('alter table access_key add task_id int null references task(id) on delete cascade')
c.execute('alter table access_key add expire_at datetime null')
c.commit()
c.execute('pragma wal_checkpoint(truncate)')
c.execute('create index access_key__task_id on access_key(task_id)')
c.execute("update access_key set name='migrated'")
c.commit()
os._exit(0)
'''


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='semaphore-restore-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'semaphore.db'
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript('''
                pragma page_size=512;
                pragma journal_mode=wal;
                create table task(id integer primary key, status text);
                insert into task values(1, 'success');
                create table access_key(id integer primary key, name text);
                insert into access_key values(1, 'legacy');
                create table project__template(id integer);
                insert into project__template values(1);
                create table project__schedule(id integer, active integer);
                insert into project__schedule values(1, 0);
            ''')
            # Keep access_key on an earlier sqlite_schema leaf than the index,
            # with room for ALTER TABLE to grow its declaration in that leaf.
            conn.execute('create table reserve(id integer, ' + ','.join(
                f'col{i} text' for i in range(15)) + ')')
            for i in range(40):
                conn.execute(f'create table padding_{i}(id integer primary key, value text)')
            conn.execute('drop table reserve')
            conn.commit()
        self.snapshot = self.root / 'semaphore-final.db'
        self.backup(self.db, self.snapshot)
        (self.root / 'semaphore.bin').write_text('2.19.12')
        self.binary = self.root / 'binary'
        self.binary.write_text('2.20.23')
        recovery = self.root / 'pre-rollback'
        recovery.mkdir()
        self.cfg = dict(
            mode='rollback', origin_job_id='', job_wait_timeout=2,
            db=str(self.db), binary=str(self.binary), backup_dir=str(self.root),
            pre_rollback_dir=str(recovery), service='fixture.service',
            current_version='2.19.12', target_version='2.20.23',
            current_edition='community', target_edition='community',
            current_binary_sha256=mod.sha256(self.root / 'semaphore.bin'),
            target_binary_sha256=mod.sha256(self.binary),
            db_uid=os.getuid(), db_gid=os.getgid(), db_mode='0640',
            baseline=mod.counts(self.db), skip_reading_path_check=True,
            skip_notifications=True, result_file=str(self.root / 'result.json'),
            webhook_file=str(self.root / 'webhook'),
            notification_suppress_marker=str(self.root / 'marker'))

    @staticmethod
    def backup(source, destination):
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)

    def migrate(self):
        subprocess.run([sys.executable, '-c', MIGRATE, str(self.db)], check=True)
        self.assertGreater(Path(str(self.db) + '-wal').stat().st_size, 0)
        self.assertTrue(Path(str(self.db) + '-shm').exists())

    def assert_database(self, migrated):
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('pragma integrity_check').fetchall(), [('ok',)])
            columns = [r[1] for r in conn.execute('pragma table_info(access_key)')]
            self.assertEqual('task_id' in columns, migrated)
            indexes = [r[1] for r in conn.execute('pragma index_list(access_key)')]
            self.assertEqual('access_key__task_id' in indexes, migrated)
            self.assertEqual(conn.execute('select name from access_key').fetchone()[0],
                             'migrated' if migrated else 'legacy')
        self.assertEqual(mod.counts(self.db), self.cfg['baseline'])

    def run_main(self, verify):
        config = self.root / 'config.json'
        config.write_text(json.dumps(self.cfg))
        with patch.object(sys, 'argv', ['detached', str(config)]), \
             patch.object(mod, 'stop') as stop, \
             patch.object(mod, 'start_and_verify', side_effect=verify), \
             patch.object(mod, 'version', side_effect=lambda path: Path(path).read_text()), \
             patch.object(mod, 'notify') as notify, \
             patch.object(mod, 'run', side_effect=AssertionError('unexpected host command')), \
             redirect_stdout(io.StringIO()):
            rc = mod.main()
        notify.assert_not_called()
        return rc, json.loads(Path(self.cfg['result_file']).read_text()), stop

    def verify(self, cfg, expected_version, expected_hash, expected_counts):
        self.assertEqual(self.binary.read_text(), expected_version)
        self.assertEqual(mod.sha256(self.binary), expected_hash)
        self.assert_database(expected_version == '2.20.23')
        self.assertEqual(mod.counts(self.db), expected_counts)

    def test_old_copy_reproduces_observed_schema_error(self):
        self.migrate()
        shutil.copy2(self.snapshot, self.db)
        with closing(sqlite3.connect(self.db)) as conn:
            with self.assertRaisesRegex(sqlite3.DatabaseError,
                    r'malformed database schema \(access_key__task_id\) - no such column: task_id'):
                conn.execute('pragma integrity_check').fetchall()

    def test_restore_removes_sidecars_and_preserves_snapshot_and_metadata(self):
        self.migrate()
        expected_hash = mod.sha256(self.snapshot)
        mod.restore_database(self.cfg, self.snapshot)
        self.assertEqual(mod.sha256(self.db), expected_hash)
        self.assertEqual(mod.sha256(self.snapshot), expected_hash)
        for suffix in ('-wal', '-shm', '.upgrade-restore'):
            self.assertFalse(Path(str(self.db) + suffix).exists())
        stat = self.db.stat()
        self.assertEqual((stat.st_uid, stat.st_gid), (os.getuid(), os.getgid()))
        self.assertEqual(stat.st_mode & 0o777, 0o640)
        self.assert_database(False)
        # Idempotent when no sidecars remain.
        mod.restore_database(self.cfg, self.snapshot)
        self.assert_database(False)

    def test_helpers_close_connections_on_success_and_failure(self):
        opened = []
        connect = sqlite3.connect
        empty = self.root / 'backup-without-tables.db'
        connect(empty).close()

        def track(*args, **kwargs):
            conn = connect(*args, **kwargs)
            opened.append(conn)  # Strong references keep GC out of this test.
            return conn

        with patch.object(mod.sqlite3, 'connect', side_effect=track):
            mod.counts(self.db)
            mod.sqlite_backup(self.db, self.root / 'backup.db')
            with self.assertRaises(sqlite3.OperationalError):
                mod.counts(empty)
            with self.assertRaises(sqlite3.OperationalError):
                mod.sqlite_backup(self.db, self.root / 'missing' / 'backup.db')
        self.assertEqual(len(opened), 5)
        for conn in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute('select 1')

    def test_rollback_then_reupgrade(self):
        self.migrate()
        rc, result, stop = self.run_main(self.verify)
        self.assertEqual((rc, result['status']), (0, 'success'))
        stop.assert_called_once_with('fixture.service')
        self.assert_database(False)
        self.cfg['mode'] = 'upgrade'
        self.binary.write_text('2.20.23')  # Model the package installation.

        def start_upgrade(*args):
            self.migrate()  # Model server startup migration.
            self.verify(*args)

        rc, result, _ = self.run_main(start_upgrade)
        self.assertEqual((rc, result['status']), (0, 'success'))
        self.assert_database(True)

    def test_upgrade_failure_automatically_restores_legacy_db(self):
        self.cfg['mode'] = 'upgrade'
        calls = []

        def failed_start(*args):
            calls.append(args[1])
            if len(calls) == 1:
                self.migrate()
                raise RuntimeError('injected post-migration health failure')
            self.verify(*args)

        rc, result, stop = self.run_main(failed_start)
        self.assertEqual((rc, result['status'], result['rollback']), (1, 'failed', 'success'))
        self.assertEqual(stop.call_count, 2)
        self.assertEqual(calls, ['2.20.23', '2.19.12'])
        self.assert_database(False)

    def test_failed_rollback_recovers_migrated_db_including_wal_data(self):
        self.migrate()
        calls = []
        injected = []

        def failed_start(*args):
            calls.append(args[1])
            if len(calls) == 1:
                self.verify(*args)
                # Simulate writes by the old server before verification fails.
                subprocess.run([sys.executable, '-c', '''
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("update access_key set name='failed rollback'")
c.commit()
os._exit(0)
''', str(self.db)], check=True)
                injected.append(True)
                raise RuntimeError('injected rollback health failure')
            self.verify(*args)

        rc, result, stop = self.run_main(failed_start)
        self.assertEqual((rc, result['status'], result['pre_rollback_recovery']),
                         (1, 'failed', 'success'))
        self.assertEqual(stop.call_count, 2)
        self.assertEqual(calls, ['2.19.12', '2.20.23'])
        self.assertEqual(injected, [True])
        self.assert_database(True)

    def test_upgrade_and_rollback_without_schema_change(self):
        self.binary.write_text('2.19.12')
        (self.root / 'semaphore.bin').write_text('2.19.8')
        self.cfg.update(current_version='2.19.8', target_version='2.19.12',
                        current_binary_sha256=mod.sha256(self.root / 'semaphore.bin'),
                        target_binary_sha256=mod.sha256(self.binary))
        self.cfg['mode'] = 'upgrade'
        rc, result, _ = self.run_main(self.verify)
        self.assertEqual((rc, result['status']), (0, 'success'))
        self.cfg['mode'] = 'rollback'
        rc, result, _ = self.run_main(self.verify)
        self.assertEqual((rc, result['status']), (0, 'success'))
        self.assert_database(False)

    def test_stop_failure_does_not_replace_database_or_remove_sidecars(self):
        self.migrate()
        before = {p: p.read_bytes() for p in
                  (self.db, Path(str(self.db) + '-wal'), Path(str(self.db) + '-shm'))}
        with patch.object(mod, 'stop', side_effect=RuntimeError('not inactive')), \
             patch.object(mod, 'start_and_verify') as start:
            with self.assertRaisesRegex(RuntimeError, 'not inactive'):
                mod.restore(self.cfg)
        start.assert_not_called()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_prepare_failure_leaves_database_and_sidecars_untouched(self):
        self.migrate()
        before = {p: p.read_bytes() for p in
                  (self.db, Path(str(self.db) + '-wal'), Path(str(self.db) + '-shm'))}
        with self.assertRaises(FileNotFoundError):
            mod.restore_database(self.cfg, self.root / 'missing.db')
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)


if __name__ == '__main__':
    unittest.main()
