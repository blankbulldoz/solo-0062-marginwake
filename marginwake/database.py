import sqlite3
from contextlib import contextmanager

from . import site

SCHEMA = '''
CREATE TABLE IF NOT EXISTS site (
    id TEXT PRIMARY KEY,
    born TEXT NOT NULL
);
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
    packet TEXT NOT NULL,
    PRIMARY KEY (workspace, id),
    UNIQUE (workspace, change_ref, end_tick, revision)
);
'''


class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.session() as conn:
            conn.executescript(SCHEMA)
        with self.session(write=True) as conn:
            self.identity = site.ensure(conn)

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
