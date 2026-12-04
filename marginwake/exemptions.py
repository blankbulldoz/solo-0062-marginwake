import json

from .codec import checksum, encode
from .errors import Problem
from .roster import spans
from .wire import integer, items, key, label, object_with


def normalize(value, source_ids):
    exemptions = []
    ids = set()
    for row in items(value, '维护豁免', 128):
        object_with(row, 'id source span reason', '维护豁免')
        exempt_id = key(row['id'], '豁免编号')
        source = key(row['source'], '采集源标识')
        if exempt_id in ids or source not in source_ids:
            raise Problem('豁免编号须唯一，且采集源须已登记')
        ids.add(exempt_id)
        exemptions.append({'id': exempt_id, 'source': source,
                           'span': spans([row['span']], '豁免区间')[0],
                           'reason': label(row['reason'], '豁免原因')})
    return sorted(exemptions, key=lambda entry: entry['id'])


def current(conn, workspace):
    row = conn.execute('SELECT MAX(caliber) AS top FROM exemption_revision WHERE workspace = ?',
                       (workspace,)).fetchone()
    return row['top'] or 0


def resolve(conn, contract, caliber):
    top = current(conn, contract['id'])
    if caliber is None:
        caliber = top
    caliber = integer(caliber, '维护口径', 0, top)
    if caliber == 0:
        return caliber, contract['exemptions']
    row = conn.execute('SELECT exemptions FROM exemption_revision WHERE workspace = ? AND caliber = ?',
                       (contract['id'], caliber)).fetchone()
    return caliber, json.loads(row['exemptions'])


def listing(conn, contract):
    rows = conn.execute('''SELECT caliber, id, note, exemptions FROM exemption_revision
                          WHERE workspace = ? ORDER BY caliber''', (contract['id'],)).fetchall()
    entries = [{'caliber': 0, 'id': None, 'note': None, 'exemptions': contract['exemptions']}]
    entries += [{'caliber': row['caliber'], 'id': row['id'], 'note': row['note'],
                 'exemptions': json.loads(row['exemptions'])} for row in rows]
    return entries


def confirm(conn, contract, body):
    object_with(body, 'base note exemptions', '豁免修订')
    top = current(conn, contract['id'])
    base = integer(body['base'], '基准口径', 0, top)
    note = label(body['note'], '修订说明')
    source_ids = {source['id'] for source in contract['sources']}
    proposed = normalize(body['exemptions'], source_ids)
    _, active = resolve(conn, contract, top)
    if proposed == active:
        entry = next(item for item in listing(conn, contract) if item['caliber'] == top)
        return {**entry, 'created': False}
    if base != top:
        raise Problem('维护口径已变化，刷新预演后再确认', 409)
    caliber = top + 1
    identity = checksum({'workspace': contract['id'], 'caliber': caliber, 'exemptions': proposed})
    conn.execute('INSERT INTO exemption_revision VALUES (?, ?, ?, ?, ?)',
                 (contract['id'], caliber, identity, note, encode(proposed)))
    return {'caliber': caliber, 'id': identity, 'note': note,
            'exemptions': proposed, 'created': True}
