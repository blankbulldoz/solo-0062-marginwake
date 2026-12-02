import json

from .codec import encode
from .errors import Problem
from .wire import integer


def register(conn, contract):
    result = conn.execute('INSERT INTO workspace(id, contract) VALUES (?, ?) ON CONFLICT DO NOTHING',
                          (contract['id'], encode(contract)))
    if result.rowcount != 1:
        raise Problem('工作区标识已经存在', 409)
    return {'contract': contract, 'revision': 0}


def get(conn, workspace):
    row = conn.execute('SELECT contract, revision FROM workspace WHERE id = ?', (workspace,)).fetchone()
    if row is None:
        raise Problem('工作区不存在', 404)
    return json.loads(row['contract']), row['revision']


def directory(conn):
    return [{'id': row['id'], 'title': json.loads(row['contract'])['title'], 'revision': row['revision']}
            for row in conn.execute('SELECT id, contract, revision FROM workspace ORDER BY id')]


def resolve_revision(value, current):
    if value is None:
        return current
    return integer(value, '观测水位', 0, current)
