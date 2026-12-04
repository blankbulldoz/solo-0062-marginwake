from .errors import Problem
from .samples import Reading, parse_batch
from .series import merge_batch

MAX_POINTS = 24_000


def read(conn, workspace, revision):
    rows = conn.execute('''SELECT r.source, r.tick, r.epoch, r.total, r.bad
                          FROM reading r
                          JOIN (SELECT source, tick, MAX(revision) AS visible
                                FROM reading WHERE workspace = ? AND revision <= ?
                                GROUP BY source, tick) v
                            ON r.workspace = ? AND r.source = v.source
                           AND r.tick = v.tick AND r.revision = v.visible
                          ORDER BY r.source, r.tick''',
                        (workspace, revision, workspace))
    return [Reading(*row) for row in rows]


def append(conn, contract, current, payload):
    workspace = contract['id']
    proposed = parse_batch(payload, {source['id'] for source in contract['sources']})
    existing = read(conn, workspace, current)
    added = merge_batch(existing, proposed)
    if len(existing) + len(added) > MAX_POINTS:
        raise Problem(f'每个工作区最多保留 {MAX_POINTS} 个采集点', 409)
    if not added:
        return {'revision': current, 'inserted': 0}
    revision = current + 1
    conn.executemany('INSERT INTO reading VALUES (?, ?, ?, ?, ?, ?, ?, 0)',
                     [(workspace, r.source, r.tick, r.epoch, r.total, r.bad, revision) for r in added])
    conn.execute('UPDATE workspace SET revision = ? WHERE id = ?', (revision, workspace))
    return {'revision': revision, 'inserted': len(added)}
