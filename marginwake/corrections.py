from itertools import pairwise

from . import readings
from .compare import compare
from .errors import Problem
from .report import compute
from .samples import MAX_COUNTER, Reading
from .series import by_source, validate_sequence
from .wire import integer, items, key, label, object_with

MAX_CORRECTION_POINTS = 2_048
COMMIT_FIELDS = 'request_id revision reason operator corrections end'
PREVIEW_FIELDS = 'revision reason operator corrections end'


def parse_request(body, known_sources, *, commit):
    object_with(body, COMMIT_FIELDS if commit else PREVIEW_FIELDS, '观测纠正请求')
    request_id = key(body['request_id'], '纠正请求标识') if commit else None
    base_revision = integer(body['revision'], '确认水位', 0)
    reason = label(body['reason'], '纠正理由')
    operator = label(body['operator'], '值守人')
    end = integer(body['end'], '预览结束分钟', 1)
    seen = {}
    for row in items(body['corrections'], '观测纠正点', MAX_CORRECTION_POINTS, 1):
        object_with(row, 'source tick epoch total bad', '观测纠正点')
        source = key(row['source'], '采集源标识')
        if source not in known_sources:
            raise Problem(f'采集源未登记：{source}')
        total = integer(row['total'], '累计请求', 0, MAX_COUNTER)
        reading = Reading(source, integer(row['tick'], '观测分钟'),
                          key(row['epoch'], '进程代次'), total,
                          integer(row['bad'], '累计坏请求', 0, total))
        identity = source, reading.tick
        if identity in seen and seen[identity] != reading:
            raise Problem(f'纠正批次内同一采集点有不同的计数：{source} @ {reading.tick}', 409)
        seen[identity] = reading
    return {'request_id': request_id, 'base_revision': base_revision, 'reason': reason,
            'operator': operator, 'end': end, 'corrections': seen}


def _replacement_series(current, proposed):
    """Apply proposed facts onto the current facts and validate the whole group."""
    facts = {(entry.source, entry.tick): entry for entry in current}
    targets = []
    for identity, reading in proposed.items():
        if identity not in facts:
            raise Problem(f'纠正目标不存在，须先导入原观测：{reading.source} @ {reading.tick}', 409)
        original = facts[identity]
        if reading.epoch != original.epoch:
            raise Problem(
                f'纠正须沿用原采集身份（进程代次 {original.epoch}）：{reading.source} @ {reading.tick}', 409)
        targets.append({'identity': identity, 'before': original, 'after': reading})
    if all(item['before'] == item['after'] for item in targets):
        raise Problem('纠正点与现有观测完全相同，没有可替换的事实', 400)
    facts.update(proposed)
    touched = {reading.source for reading in proposed.values()}
    for source in touched:
        validate_sequence(by_source(facts.values())[source])
    return facts, targets


def _affected_spans(before_series, after_series, identities):
    """Spans between a corrected point and each of its neighbors, in either series."""
    before_grouped = by_source(before_series)
    after_grouped = by_source(after_series)
    spans = set()
    for source, tick in sorted(identities):
        for grouped in (before_grouped, after_grouped):
            points = grouped.get(source, [])
            index = next((i for i, point in enumerate(points) if point.tick == tick), None)
            if index is None:
                continue
            if index > 0:
                spans.add((source, points[index - 1].tick, tick))
            if index + 1 < len(points):
                spans.add((source, tick, points[index + 1].tick))
    return sorted(spans, key=lambda item: (item[0], item[1], item[2]))


def _segment_lookup(series, contract):
    grouped = by_source(series)
    max_gap = contract['policy']['max_gap']

    def lookup(source, start, end):
        for left, right in pairwise(grouped.get(source, [])):
            if (left.tick, right.tick) != (start, end):
                continue
            if left.epoch != right.epoch:
                return {'kind': 'epoch', 'good': None, 'bad': None}
            if right.tick - left.tick > max_gap:
                return {'kind': 'gap', 'good': None, 'bad': None}
            return {'kind': 'observed', 'good': right.good - left.good, 'bad': right.bad - left.bad}
        return None

    return lookup


def plan(conn, contract, current, request):
    workspace = contract['id']
    if request['base_revision'] != current:
        raise Problem('确认期间有新的观测推进，请刷新确认水位后再提交纠正', 409)
    before_series = readings.read(conn, workspace, current)
    facts, targets = _replacement_series(before_series, request['corrections'])
    after_series = list(facts.values())
    identities = {item['identity'] for item in targets}
    spans = _affected_spans(before_series, after_series, identities)
    before_report = compute(contract, before_series, current, request['end'])
    after_report = compute(contract, after_series, current + 1, request['end'])
    contrast = compare(before_report, after_report)
    before_lookup = _segment_lookup(before_series, contract)
    after_lookup = _segment_lookup(after_series, contract)
    changes = []
    for source, start, end in spans:
        old = before_lookup(source, start, end)
        new = after_lookup(source, start, end)
        changes.append({'source': source, 'span': [start, end], 'before': old, 'after': new,
                        'changed': old != new})
    points = [{'source': item['before'].source, 'tick': item['before'].tick,
               'epoch': item['before'].epoch,
               'before': {'total': item['before'].total, 'bad': item['before'].bad},
               'after': {'total': item['after'].total, 'bad': item['after'].bad}}
              for item in sorted(targets, key=lambda item: item['identity'])]
    return {
        'base_revision': current, 'revision': current + 1, 'end': request['end'],
        'reason': request['reason'], 'operator': request['operator'],
        'points': points, 'affected_spans': changes,
        'coverage_changes': contrast['coverage_changes'],
        'gate_before': before_report['gate'], 'gate_after': after_report['gate'],
        'before': before_report, 'after': after_report,
    }, targets


def commit(conn, contract, current, request):
    workspace = contract['id']
    _, targets = plan(conn, contract, current, request)
    existing = conn.execute('SELECT 1 FROM correction WHERE workspace = ? AND request_id = ?',
                            (workspace, request['request_id'])).fetchone()
    if existing is not None:
        raise Problem('同一纠正请求标识已经使用，请更换标识后重试', 409)
    revision = current + 1
    conn.executemany('''UPDATE reading SET superseded = 1
                        WHERE workspace = ? AND source = ? AND tick = ? AND superseded = 0''',
                     [(workspace, source, tick) for source, tick in
                      sorted(item['identity'] for item in targets)])
    conn.executemany('INSERT INTO reading VALUES (?, ?, ?, ?, ?, ?, ?, 0)',
                     [(workspace, reading.source, reading.tick, reading.epoch, reading.total,
                       reading.bad, revision) for reading in request['corrections'].values()])
    conn.execute('INSERT INTO correction VALUES (?, ?, ?, ?, ?, ?)',
                 (workspace, request['request_id'], revision, current,
                  request['reason'], request['operator']))
    conn.executemany('INSERT INTO correction_point VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     [(workspace, request['request_id'], item['before'].source, item['before'].tick,
                       item['after'].epoch, item['after'].total, item['after'].bad,
                       item['before'].total, item['before'].bad)
                      for item in sorted(targets, key=lambda item: item['identity'])])
    conn.execute('UPDATE workspace SET revision = ? WHERE id = ?', (revision, workspace))
    return {'request_id': request['request_id'], 'revision': revision,
            'base_revision': current, 'replaced': len(targets),
            'reason': request['reason'], 'operator': request['operator']}


def history(conn, workspace):
    rows = conn.execute('''SELECT request_id, revision, base_revision, reason, operator
                          FROM correction WHERE workspace = ?
                          ORDER BY revision DESC, request_id''', (workspace,))
    result = []
    for row in rows:
        points = conn.execute('''SELECT source, tick, epoch, total, bad, previous_total, previous_bad
                                FROM correction_point WHERE workspace = ? AND request_id = ?
                                ORDER BY source, tick''', (workspace, row['request_id']))
        result.append({
            'request_id': row['request_id'], 'revision': row['revision'],
            'base_revision': row['base_revision'], 'reason': row['reason'], 'operator': row['operator'],
            'points': [{'source': point['source'], 'tick': point['tick'], 'epoch': point['epoch'],
                        'before': {'total': point['previous_total'], 'bad': point['previous_bad']},
                        'after': {'total': point['total'], 'bad': point['bad']}} for point in points],
        })
    return result
