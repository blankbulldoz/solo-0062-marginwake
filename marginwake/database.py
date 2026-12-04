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
    PRIMARY KEY (workspace, source, tick)
);
CREATE TABLE IF NOT EXISTS release_evidence (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    id TEXT NOT NULL,
    change_ref TEXT NOT NULL,
    end_tick INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    caliber INTEGER NOT NULL DEFAULT 0,
    packet TEXT NOT NULL,
    PRIMARY KEY (workspace, id),
    UNIQUE (workspace, change_ref, end_tick, revision, caliber)
);
CREATE TABLE IF NOT EXISTS exemption_revision (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    caliber INTEGER NOT NULL,
    id TEXT NOT NULL,
    note TEXT NOT NULL,
    exemptions TEXT NOT NULL,
    PRIMARY KEY (workspace, caliber),
    UNIQUE (workspace, id)
);
'''

MIGRATE_EVIDENCE = '''
CREATE TABLE release_evidence_migrated (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    id TEXT NOT NULL,
    change_ref TEXT NOT NULL,
    end_tick INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    caliber INTEGER NOT NULL DEFAULT 0,
    packet TEXT NOT NULL,
    PRIMARY KEY (workspace, id),
    UNIQUE (workspace, change_ref, end_tick, revision, caliber)
);
INSERT INTO release_evidence_migrated
    SELECT workspace, id, change_ref, end_tick, revision, 0, packet FROM release_evidence;
DROP TABLE release_evidence;
ALTER TABLE release_evidence_migrated RENAME TO release_evidence;
'''


class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.session() as conn:
            conn.executescript(SCHEMA)
            columns = {row['name'] for row in conn.execute('PRAGMA table_info(release_evidence)')}
            if 'caliber' not in columns:
                conn.executescript(MIGRATE_EVIDENCE)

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
