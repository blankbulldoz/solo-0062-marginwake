import json

from .codec import checksum, encode
from .errors import Problem
from .report import REPORT_VERSION
from .wire import integer, key, object_with


def build(change_ref, report, caliber):
    body = {'version': REPORT_VERSION, 'workspace': report['workspace'], 'change_ref': change_ref,
            'revision': report['revision'], 'caliber': caliber, 'end': report['end'],
            'digest': checksum(report), 'report': report}
    return {'id': checksum(body), **body}


def lookup_request(conn, workspace, change_ref, end, revision, caliber):
    row = conn.execute('''SELECT packet FROM release_evidence
                         WHERE workspace = ? AND change_ref = ? AND end_tick = ? AND revision = ? AND caliber = ?''',
                       (workspace, change_ref, end, revision, caliber)).fetchone()
    return json.loads(row['packet']) if row else None


def save(conn, packet):
    conn.execute('INSERT INTO release_evidence VALUES (?, ?, ?, ?, ?, ?, ?)',
                 (packet['workspace'], packet['id'], packet['change_ref'], packet['end'],
                  packet['revision'], packet['caliber'], encode(packet)))
    return packet


def load(conn, workspace, identity):
    row = conn.execute('SELECT packet FROM release_evidence WHERE workspace = ? AND id = ?',
                       (workspace, identity)).fetchone()
    if row is None:
        raise Problem('发布依据不存在', 404)
    return json.loads(row['packet'])


def recent(conn, workspace):
    return [dict(row) for row in conn.execute('''SELECT id, change_ref, end_tick, revision, caliber FROM release_evidence
                    WHERE workspace = ? ORDER BY revision DESC, end_tick DESC, change_ref LIMIT 100''', (workspace,))]


def at_end(conn, workspace, end):
    return [dict(row) for row in conn.execute('''SELECT id, change_ref, revision, caliber FROM release_evidence
                    WHERE workspace = ? AND end_tick = ? ORDER BY revision, caliber, change_ref''', (workspace, end))]


def validate(packet, workspace, current, caliber):
    object_with(packet, 'id version workspace change_ref revision caliber end digest report', '发布依据')
    if type(packet['version']) is not int or packet['version'] != REPORT_VERSION or packet['workspace'] != workspace:
        raise Problem('发布依据的版本或工作区不匹配', 409)
    key(packet['change_ref'], '变更编号')
    integer(packet['revision'], '证据水位', 0, current)
    integer(packet['caliber'], '维护口径', 0, caliber)
    if not isinstance(packet['report'], dict) or packet['digest'] != checksum(packet['report']):
        raise Problem('发布依据的报告摘要不匹配', 409)
    if packet['id'] != checksum({name: value for name, value in packet.items() if name != 'id'}):
        raise Problem('发布依据的标识不匹配', 409)


def confirm(packet, report):
    expected = build(packet['change_ref'], report, packet['caliber'])
    if expected['id'] != packet['id']:
        raise Problem('本工作区原水位复算结果与提交的依据不一致', 409)
    return {'valid': True, 'packet': expected}
