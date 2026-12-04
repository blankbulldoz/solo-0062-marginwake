"""旅程约束的登记与读取。

旅程约束和累计观测一样按观测水位追加，但它不推进读数水位：同一 (工作区, 编号)
重复投递保持幂等，新编号只追加。核算时按精确时间窗和水位过滤。
"""
import json

from .errors import Problem
from .journey import RangeNote, normalize_note

MAX_NOTES = 2_000


def _row_to_note(row):
    return RangeNote(row['kind'], (row['span_start'], row['span_end']), row['revision'],
                     tuple(json.loads(row['positions'])), row['low'], row['high'], row['note_id'])


def list_notes(conn, workspace, revision):
    rows = conn.execute('''SELECT note_id, kind, span_start, span_end, revision, positions, low, high
                          FROM journey_note WHERE workspace = ? AND revision <= ?
                          ORDER BY kind, note_id''', (workspace, revision))
    return [_row_to_note(row) for row in rows]


def append_notes(conn, contract, current, payload):
    if not isinstance(payload, dict) or set(payload) != {'notes'}:
        raise Problem('旅程约束批次字段应为：notes')
    raw_notes = payload['notes']
    if not isinstance(raw_notes, list) or not 1 <= len(raw_notes) <= 256:
        raise Problem('旅程约束每批应包含 1 至 256 项')
    known = {source['id'] for source in contract['sources']}
    workspace = contract['id']
    proposed = []
    seen = set()
    for row in raw_notes:
        note = normalize_note(row, known, current)
        if note.note_id in seen:
            raise Problem(f'批次内旅程约束编号重复：{note.note_id}', 409)
        seen.add(note.note_id)
        proposed.append(note)

    existing = {row['note_id']: _row_to_note(row) for row in conn.execute(
        'SELECT * FROM journey_note WHERE workspace = ?', (workspace,))}
    total = len(existing)
    inserted = []
    for note in proposed:
        if note.note_id in existing:
            if existing[note.note_id] != note:
                raise Problem(f'旅程约束编号已用于不同内容：{note.note_id}', 409)
            continue
        inserted.append(note)
    if total + len(inserted) > MAX_NOTES:
        raise Problem(f'每个工作区最多保留 {MAX_NOTES} 条旅程约束', 409)
    conn.executemany(
        'INSERT INTO journey_note VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [(workspace, note.note_id, note.kind, note.span[0], note.span[1], note.revision,
          json.dumps(list(note.positions), ensure_ascii=False), note.low, note.high)
         for note in inserted])
    return {'revision': current, 'inserted': len(inserted),
            'note_ids': [note.note_id for note in inserted]}
