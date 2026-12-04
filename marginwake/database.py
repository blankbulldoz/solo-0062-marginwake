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
    packet TEXT NOT NULL,
    PRIMARY KEY (workspace, id),
    UNIQUE (workspace, change_ref, end_tick, revision)
);
CREATE TABLE IF NOT EXISTS reservation_target (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    target_id TEXT NOT NULL,
    label TEXT NOT NULL,
    kind TEXT NOT NULL,
    end_tick INTEGER,
    revision INTEGER NOT NULL,
    water_seq INTEGER NOT NULL,
    margin INTEGER NOT NULL,
    state TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    basis TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (workspace, target_id)
);
CREATE TABLE IF NOT EXISTS reservation_water (
    workspace TEXT NOT NULL,
    seq INTEGER NOT NULL,
    target_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    end_tick INTEGER,
    margin INTEGER NOT NULL,
    state TEXT NOT NULL,
    detail TEXT NOT NULL,
    basis TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (workspace, target_id, seq)
);
CREATE TABLE IF NOT EXISTS reservation_change (
    workspace TEXT NOT NULL REFERENCES workspace(id),
    change_ref TEXT NOT NULL,
    status TEXT NOT NULL,
    seq INTEGER NOT NULL,
    request TEXT NOT NULL,
    outcome TEXT NOT NULL,
    http_status INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (workspace, change_ref)
);
CREATE TABLE IF NOT EXISTS reservation_line (
    workspace TEXT NOT NULL,
    change_ref TEXT NOT NULL,
    target_id TEXT NOT NULL,
    amount INTEGER NOT NULL,
    status TEXT NOT NULL,
    water_seq INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    margin_at_grant INTEGER NOT NULL,
    held_before INTEGER NOT NULL,
    decided_at INTEGER NOT NULL,
    settled_at INTEGER,
    settle_action TEXT,
    PRIMARY KEY (workspace, change_ref, target_id)
);
CREATE TABLE IF NOT EXISTS reservation_event (
    workspace TEXT NOT NULL,
    seq INTEGER NOT NULL,
    change_ref TEXT,
    target_id TEXT,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (workspace, seq)
);
'''


class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.session() as conn:
            conn.executescript(SCHEMA)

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
