import sqlite3
from contextlib import contextmanager

SCHEMA = '''
CREATE TABLE IF NOT EXISTS workspace (
    id TEXT PRIMARY KEY,
    contract TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reading (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    source TEXT NOT NULL,
    tick INTEGER NOT NULL,
    epoch TEXT NOT NULL,
    total INTEGER NOT NULL,
    bad INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    superseded INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (workspace, source, tick, revision)
);
CREATE TABLE IF NOT EXISTS correction (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    request_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    base_revision INTEGER NOT NULL,
    reason TEXT NOT NULL,
    operator TEXT NOT NULL,
    PRIMARY KEY (workspace, request_id)
);
CREATE TABLE IF NOT EXISTS correction_point (
    workspace TEXT NOT NULL,
    request_id TEXT NOT NULL,
    source TEXT NOT NULL,
    tick INTEGER NOT NULL,
    epoch TEXT NOT NULL,
    total INTEGER NOT NULL,
    bad INTEGER NOT NULL,
    previous_total INTEGER NOT NULL,
    previous_bad INTEGER NOT NULL,
    PRIMARY KEY (workspace, request_id, source, tick),
    FOREIGN KEY (workspace, request_id) REFERENCES correction(workspace, request_id)
);
CREATE TABLE IF NOT EXISTS release_evidence (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    id TEXT NOT NULL,
    change_ref TEXT NOT NULL,
    end_tick INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    packet TEXT NOT NULL,
    PRIMARY KEY (workspace, id),
    UNIQUE (workspace, change_ref, end_tick, revision)
);
'''

LEGACY_COLUMNS = {'workspace', 'source', 'tick', 'epoch', 'total', 'bad', 'revision'}


class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate_legacy()
        with self.session() as conn:
            conn.executescript(SCHEMA)

    def _migrate_legacy(self):
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            conn.execute('PRAGMA foreign_keys = ON')
            columns = {row[1] for row in conn.execute('PRAGMA table_info(reading)')}
            if columns and columns != LEGACY_COLUMNS | {'superseded'}:
                conn.execute('BEGIN IMMEDIATE')
                conn.execute('ALTER TABLE reading RENAME TO reading_legacy')
                conn.execute('''CREATE TABLE reading (
                    workspace TEXT NOT NULL,
                    source TEXT NOT NULL,
                    tick INTEGER NOT NULL,
                    epoch TEXT NOT NULL,
                    total INTEGER NOT NULL,
                    bad INTEGER NOT NULL,
                    revision INTEGER NOT NULL,
                    superseded INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (workspace, source, tick, revision)
                )''')
                conn.execute('''INSERT INTO reading
                    (workspace, source, tick, epoch, total, bad, revision, superseded)
                    SELECT workspace, source, tick, epoch, total, bad, revision, 0 FROM reading_legacy''')
                conn.execute('DROP TABLE reading_legacy')
                conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def session(self, *, write=False):
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA foreign_keys = ON')
            conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
