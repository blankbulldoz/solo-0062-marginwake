"""Instance identity.

A restored or rebuilt SQLite file can carry the same workspace rows and the
same revision numbers while belonging to a different deployment.  The site
identity travels with the database so a reconnect can tell "the same
instance came back" from "an old or foreign instance is answering".
"""
import secrets
from datetime import datetime, timezone


def ensure(conn):
    row = conn.execute('SELECT id, born FROM site').fetchone()
    if row is not None:
        return {'site': row['id'], 'born': row['born']}
    identity = {'site': secrets.token_hex(16),
                'born': datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
    conn.execute('INSERT INTO site(id, born) VALUES (?, ?)', (identity['site'], identity['born']))
    return identity


def get(conn):
    row = conn.execute('SELECT id, born FROM site').fetchone()
    if row is None:
        return None
    return {'site': row['id'], 'born': row['born']}
