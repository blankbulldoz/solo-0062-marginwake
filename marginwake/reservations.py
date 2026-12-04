"""预算预占台账。

一个工作区持有一本预占台账，台账内有若干「已有目标」。每个目标在某一观测水位
上发布一份可信坏请求余量快照；同一目标的所有预占（held）与已确认消耗（consumed）
共享这一份余量。一次变更携带多个目标申请，整笔在单个写事务内判定：全部占齐才
落账，任一目标被挡住则整笔拒绝且不留任何预占行。

顺序认定：所有写操作都在 ``BEGIN IMMEDIATE`` 事务内完成读-判-写，SQLite 写锁
把并发事务线性化，``reservation_event.seq`` 即提交全序。变更号是幂等键：同一
``change_ref`` 的相同申请原样返回首次结果（成功收据或阻断报告），不同内容复用同
一编号返回 409。
"""
import json
import math
import time

from . import readings, windows
from .budget import remaining
from .codec import encode
from .errors import Problem
from .series import by_source
from .wire import integer, key, label

TRUSTED = 'trusted'
PENDING = 'pending'
INSUFFICIENT = 'insufficient'
WATER_STATES = (TRUSTED, PENDING, INSUFFICIENT)

HELD = 'held'
CONSUMED = 'consumed'
RELEASED = 'released'
REJECTED = 'rejected'
LINE_STATES = (HELD, CONSUMED, RELEASED)

MAX_ITEMS = 32
MAX_AMOUNT = 10**12
MAX_BASIS = 200
MAX_NOTE = 200


def now_ms():
    return int(time.time() * 1000)


def _loads(text, default):
    if not text:
        return default
    return json.loads(text)


def _next_seq(conn, workspace):
    row = conn.execute('SELECT COALESCE(MAX(seq), 0) + 1 AS seq FROM reservation_event '
                       'WHERE workspace = ?', (workspace,)).fetchone()
    return row['seq']


def _event(conn, workspace, seq, action, now, *, change_ref=None, target_id=None, detail=None):
    conn.execute('''INSERT INTO reservation_event
                   (workspace, seq, change_ref, target_id, action, detail, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)''',
                 (workspace, seq, change_ref, target_id, action,
                  encode(detail or {}), now))


# ---------------------------------------------------------------------------
# 请求规范化
# ---------------------------------------------------------------------------

def normalize_apply(body):
    if not isinstance(body, dict) or set(body) != {'change_ref', 'items'}:
        raise Problem('预占申请字段应为：change_ref items')
    ref = key(body['change_ref'], '变更编号')
    rows = body['items']
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ITEMS:
        raise Problem(f'items 应包含 1 至 {MAX_ITEMS} 个目标申请')
    merged = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'target', 'bad_requests'}:
            raise Problem('每个目标申请字段应为：target bad_requests')
        target = key(row['target'], '目标标识')
        amount = integer(row['bad_requests'], f'目标 {target} 的坏请求额度', 1, MAX_AMOUNT)
        merged[target] = merged.get(target, 0) + amount
    items = [{'target': target, 'bad_requests': merged[target]} for target in sorted(merged)]
    return {'change_ref': ref, 'items': items}


def _basis(value):
    if value is None:
        return ''
    if not isinstance(value, str) or len(value.strip()) > MAX_BASIS:
        raise Problem(f'依据说明须为不超过 {MAX_BASIS} 个字符的字符串')
    return value.strip()


def _water_mode(body, allowed):
    """区分显式水位与评估水位两种发布方式，返回规范化描述。"""
    keys = set(body)
    if not keys <= allowed:
        raise Problem(f'水位字段应为：{" ".join(sorted(allowed))}')
    explicit = {'revision', 'margin'} <= keys
    assessed = {'assessment_end', 'assessment_revision'} <= keys
    if explicit and assessed:
        raise Problem('显式水位与评估水位只能二选一')
    if not explicit and not assessed:
        raise Problem('水位须给出 revision+margin，或 assessment_end+assessment_revision')
    if explicit:
        revision = integer(body['revision'], '观测水位', 0, 10_000_000)
        margin = integer(body['margin'], '可信余量（坏请求数）', 0, MAX_AMOUNT)
        state = body.get('state', TRUSTED)
        if state not in WATER_STATES:
            raise Problem('目标水位状态须为 trusted、pending 或 insufficient')
        detail = body.get('detail', {})
        if detail is not None and not isinstance(detail, dict):
            raise Problem('水位明细 detail 须为对象')
        return {'mode': 'snapshot', 'revision': revision, 'margin': margin,
                'state': state, 'end': body.get('end'), 'detail': detail or {},
                'basis': _basis(body.get('basis'))}
    end = integer(body['assessment_end'], '核算结束分钟', 1)
    revision = integer(body['assessment_revision'], '评估观测水位', 0, 10_000_000)
    return {'mode': 'assessment', 'assessment_end': end, 'assessment_revision': revision,
            'basis': _basis(body.get('basis'))}


def normalize_target_registration(body):
    if not isinstance(body, dict):
        raise Problem('目标登记须为 JSON 对象')
    allowed = {'target_id', 'label', 'basis', 'revision', 'margin', 'state', 'end',
               'detail', 'assessment_end', 'assessment_revision'}
    if not set(body) <= allowed or 'target_id' not in body or 'label' not in body:
        raise Problem('目标登记须包含 target_id 与 label，并可带一组水位字段')
    target_id = key(body['target_id'], '目标标识')
    label_text = label(body['label'], '目标名称')
    water = _water_mode(body, allowed)
    if water['mode'] == 'snapshot' and water['state'] != TRUSTED:
        raise Problem('新登记目标的首份水位须为 trusted；降级请随后发布新水位')
    return {'target_id': target_id, 'label': label_text, **water}


def normalize_water(body, current_revision):
    if not isinstance(body, dict):
        raise Problem('水位发布须为 JSON 对象')
    spec = _water_mode(body, {'revision', 'margin', 'state', 'end', 'detail', 'basis',
                              'assessment_end', 'assessment_revision'})
    if spec['mode'] == 'assessment' and spec['assessment_revision'] > current_revision:
        raise Problem('评估水位不能超过工作区当前观测水位', 409)
    return spec


def normalize_settle(body):
    if body is None:
        return {'note': '', 'evidence_ref': None}
    if not isinstance(body, dict) or not set(body) <= {'note', 'evidence_ref'}:
        raise Problem('结算请求字段应为：note evidence_ref')
    note = body.get('note', '')
    if note is not None and (not isinstance(note, str) or len(note.strip()) > MAX_NOTE):
        raise Problem(f'备注须为不超过 {MAX_NOTE} 个字符的字符串')
    ref = body.get('evidence_ref')
    if ref is not None:
        ref = key(ref, '耗用依据编号')
    return {'note': note.strip() if isinstance(note, str) else '', 'evidence_ref': ref}


# ---------------------------------------------------------------------------
# 由真实核算引擎求可信水位
# ---------------------------------------------------------------------------

def assessment_water(conn, contract, revision, end):
    """按既有核算边界计算目标水位的保守可信坏请求整数余量。

    trusted 时 ``margin = floor(预算下界)``——下界是最坏归属下仍可证明的剩余
    坏请求数；pending/insufficient 时不给出可承诺余量（margin=0），明细保留
    上下界与预算状态供值守定位。
    """
    policy = contract['policy']
    end = integer(end, '核算结束分钟', policy['budget_window'])
    revision = integer(revision, '观测水位', 0)
    grouped = by_source(readings.read(conn, contract['id'], revision))
    view, counts = windows.describe(contract, grouped, end, policy['budget_window'])
    required = view['required_minutes']
    covered = view['covered_minutes']
    detail = {'budget_status': None, 'remaining_low': None, 'remaining_high': None,
               'required_minutes': required, 'covered_minutes': covered, 'span': view['span']}
    if required == 0:
        status, state, margin = 'outside', PENDING, 0
    elif covered < required:
        status, state, margin = 'missing', PENDING, 0
    elif counts.total_max == 0:
        status, state, margin = 'idle', PENDING, 0
    elif counts.total_min < policy['min_requests']:
        status, state, margin = 'insufficient', PENDING, 0
    else:
        low, high = remaining(counts, policy)
        detail['remaining_low'] = round(float(low), 4)
        detail['remaining_high'] = round(float(high), 4)
        detail['low_exact'] = f'{low.numerator}/{low.denominator}'
        detail['high_exact'] = f'{high.numerator}/{high.denominator}'
        if high <= 0:
            status, state, margin = 'exhausted', INSUFFICIENT, 0
        elif low > 0:
            status, state, margin = 'positive', TRUSTED, math.floor(low)
        else:
            status, state, margin = 'ambiguous', PENDING, 0
    detail['budget_status'] = status
    basis = f'评估 end={end} revision={revision}：预算 {status}'
    return {'mode': 'assessment', 'revision': revision, 'end': end, 'margin': margin,
            'state': state, 'detail': detail, 'basis': basis}


def resolve_water(conn, contract, spec, current_revision):
    if spec['mode'] == 'assessment':
        return assessment_water(conn, contract, spec['assessment_revision'],
                                spec['assessment_end'])
    return {'mode': 'snapshot', 'revision': spec['revision'], 'end': spec.get('end'),
            'margin': spec['margin'], 'state': spec['state'], 'detail': spec.get('detail') or {},
            'basis': spec.get('basis') or ''}


# ---------------------------------------------------------------------------
# 读取与视图
# ---------------------------------------------------------------------------

def _target_row(conn, workspace, target_id):
    row = conn.execute('SELECT * FROM reservation_target WHERE workspace=? AND target_id=?',
                       (workspace, target_id)).fetchone()
    if row is None:
        raise Problem(f'预算目标不存在：{target_id}', 404)
    return row


def _line_sums(conn, workspace):
    sums = {HELD: {}, CONSUMED: {}, RELEASED: {}}
    for row in conn.execute('''SELECT target_id, status, COALESCE(SUM(amount), 0) AS amount
                               FROM reservation_line WHERE workspace = ?
                               GROUP BY target_id, status''', (workspace,)):
        sums[row['status']][row['target_id']] = row['amount']
    return sums


def target_view(conn, workspace, target_id, sums=None):
    row = _target_row(conn, workspace, target_id)
    if sums is None:
        sums = _line_sums(conn, workspace)
    held = sums[HELD].get(target_id, 0)
    consumed = sums[CONSUMED].get(target_id, 0)
    released = sums[RELEASED].get(target_id, 0)
    margin = row['margin']
    occupied = held + consumed
    lines = [dict(r) for r in conn.execute('''SELECT change_ref, target_id, amount, status,
                                                     water_seq, revision, margin_at_grant,
                                                     held_before, decided_at, settled_at,
                                                     settle_action
                                              FROM reservation_line
                                              WHERE workspace=? AND target_id=?
                                              ORDER BY decided_at, change_ref''',
                                            (workspace, target_id))]
    return {
        'target_id': row['target_id'], 'label': row['label'], 'kind': row['kind'],
        'water': {'seq': row['water_seq'], 'revision': row['revision'], 'end': row['end_tick'],
                  'state': row['state'], 'margin': row['margin'], 'basis': row['basis'],
                  'detail': _loads(row['detail'], {})},
        'totals': {'trusted_margin': margin, 'held': held, 'consumed': consumed,
                   'released': released, 'withdrawable': held, 'occupied': occupied,
                   'free': margin - occupied,
                   'over_occupied': max(0, occupied - margin)},
        'lines': [{**line, 'amount': line['amount']} for line in lines],
    }


def change_view(conn, workspace, change_ref):
    row = conn.execute('''SELECT change_ref, status, seq, request, outcome, http_status,
                                 created_at, updated_at
                          FROM reservation_change WHERE workspace=? AND change_ref=?''',
                       (workspace, change_ref)).fetchone()
    if row is None:
        return None
    lines = conn.execute('''SELECT l.target_id, l.amount, l.status, l.water_seq, l.revision,
                                  l.margin_at_grant, l.held_before, l.decided_at,
                                  l.settled_at, l.settle_action, t.label AS target_label
                           FROM reservation_line l
                           LEFT JOIN reservation_target t
                             ON t.workspace = l.workspace AND t.target_id = l.target_id
                           WHERE l.workspace=? AND l.change_ref=?
                           ORDER BY l.target_id''', (workspace, change_ref)).fetchall()
    return {
        'workspace': workspace, 'change_ref': change_ref, 'status': row['status'],
        'seq': row['seq'], 'created_at': row['created_at'], 'updated_at': row['updated_at'],
        'request': _loads(row['request'], {}),
        'items': [{'target_id': r['target_id'], 'label': r['target_label'] or r['target_id'],
                   'bad_requests': r['amount'], 'status': r['status'],
                   'grant_water_seq': r['water_seq'], 'grant_revision': r['revision'],
                   'margin_at_grant': r['margin_at_grant'], 'held_before': r['held_before'],
                   'settled_at': r['settled_at'], 'settle_action': r['settle_action']}
                  for r in lines],
    }


def ledger_view(conn, workspace):
    target_ids = [r['target_id'] for r in conn.execute(
        'SELECT target_id FROM reservation_target WHERE workspace=? ORDER BY rowid', (workspace,))]
    sums = _line_sums(conn, workspace)
    targets = [target_view(conn, workspace, tid, sums) for tid in target_ids]
    changes = [change_view(conn, workspace, r['change_ref'])
               for r in conn.execute('''SELECT change_ref FROM reservation_change
                                         WHERE workspace=? ORDER BY seq DESC, rowid DESC LIMIT 100''',
                                      (workspace,))]
    event_rows = conn.execute('''SELECT seq, change_ref, target_id, action, detail, created_at
                                 FROM reservation_event WHERE workspace=?
                                 ORDER BY seq DESC LIMIT 100''', (workspace,)).fetchall()
    events = [{'seq': r['seq'], 'change_ref': r['change_ref'], 'target_id': r['target_id'],
               'action': r['action'], 'detail': _loads(r['detail'], {}),
               'created_at': r['created_at']} for r in reversed(event_rows)]
    sequence = conn.execute('SELECT COALESCE(MAX(seq), 0) AS seq FROM reservation_event '
                           'WHERE workspace=?', (workspace,)).fetchone()['seq']
    return {'workspace': workspace, 'sequence': sequence, 'targets': targets,
            'changes': changes, 'events': events}


# ---------------------------------------------------------------------------
# 目标与水位写入
# ---------------------------------------------------------------------------

def register_target(conn, contract, workspace, body, current_revision):
    spec = normalize_target_registration(body)
    tid = spec['target_id']
    exists = conn.execute('SELECT 1 FROM reservation_target WHERE workspace=? AND target_id=?',
                          (workspace, tid)).fetchone()
    if exists:
        raise Problem(f'预算目标已登记：{tid}；更新水位请调用 water 入口', 409,
                      details={'code': 'target_exists', 'target_id': tid})
    water = resolve_water(conn, contract, spec, current_revision)
    now = now_ms()
    seq = _next_seq(conn, workspace)
    conn.execute('''INSERT INTO reservation_target
                   (workspace, target_id, label, kind, end_tick, revision, water_seq,
                    margin, state, detail, basis, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                 (workspace, tid, spec['label'], water['mode'], water['end'],
                  water['revision'], seq, water['margin'], water['state'],
                  encode(water['detail']), water['basis'], now))
    conn.execute('''INSERT INTO reservation_water
                   (workspace, seq, target_id, revision, end_tick, margin, state, detail, basis)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                 (workspace, seq, tid, water['revision'], water['end'], water['margin'],
                  water['state'], encode(water['detail']), water['basis']))
    _event(conn, workspace, seq, 'target_register', now, target_id=tid,
           detail={'label': spec['label'], 'water_state': water['state'],
                    'margin': water['margin'], 'revision': water['revision'],
                    'end': water['end']})
    return target_view(conn, workspace, tid)


def publish_water(conn, contract, workspace, target_id, body, current_revision):
    _target_row(conn, workspace, target_id)
    spec = normalize_water(body, current_revision)
    water = resolve_water(conn, contract, spec, current_revision)
    now = now_ms()
    seq = _next_seq(conn, workspace)
    conn.execute('''UPDATE reservation_target
                    SET kind=?, end_tick=?, revision=?, water_seq=?, margin=?, state=?,
                        detail=?, basis=?
                    WHERE workspace=? AND target_id=?''',
                 (water['mode'], water['end'], water['revision'], seq, water['margin'],
                  water['state'], encode(water['detail']), water['basis'],
                  workspace, target_id))
    conn.execute('''INSERT INTO reservation_water
                   (workspace, seq, target_id, revision, end_tick, margin, state, detail, basis)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                 (workspace, seq, target_id, water['revision'], water['end'], water['margin'],
                  water['state'], encode(water['detail']), water['basis']))
    _event(conn, workspace, seq, 'water_publish', now, target_id=target_id,
           detail={'water_state': water['state'], 'margin': water['margin'],
                    'revision': water['revision'], 'end': water['end'],
                    'budget_status': water['detail'].get('budget_status')})
    return target_view(conn, workspace, target_id)


# ---------------------------------------------------------------------------
# 申请判定（试算与正式落账共用）
# ---------------------------------------------------------------------------

def evaluate(conn, workspace, items):
    targets = {r['target_id']: dict(r) for r in conn.execute(
        'SELECT * FROM reservation_target WHERE workspace=?', (workspace,))}
    sums = _line_sums(conn, workspace)
    blocks = []
    projections = []
    for item in items:
        tid, requested = item['target'], item['bad_requests']
        target = targets.get(tid)
        if target is None:
            blocks.append({'target_id': tid, 'label': tid, 'code': 'unknown_target',
                           'water_seq': None, 'revision': None, 'end': None, 'state': None,
                           'trusted_margin': None, 'held': 0, 'consumed': 0,
                           'requested': requested, 'free': None, 'shortfall': requested,
                           'message': f'目标 {tid} 尚未登记，无法申请预占'})
            continue
        held = sums[HELD].get(tid, 0)
        consumed = sums[CONSUMED].get(tid, 0)
        margin = target['margin']
        free = margin - held - consumed
        base = {'target_id': tid, 'label': target['label'], 'water_seq': target['water_seq'],
                'revision': target['revision'], 'end': target['end_tick'],
                'state': target['state'], 'trusted_margin': margin, 'held': held,
                'consumed': consumed, 'requested': requested, 'free': free}
        projections.append({**base, 'shortfall': max(0, requested - free)})
        if target['state'] != TRUSTED:
            code = 'target_pending' if target['state'] == PENDING else 'target_exhausted'
            status = _loads(target['detail'], {}).get('budget_status')
            reason = {'pending': '观测证据未达可信水位（待核）',
                      'insufficient': '新水位显示额度不足（预算已耗尽）'}[target['state']]
            blocks.append({**base, 'code': code, 'budget_status': status,
                           'water_detail': _loads(target['detail'], {}),
                           'shortfall': requested,
                           'message': f'目标 {target["label"]}（{tid}）在水位 '
                                      f'{target["water_seq"]}（观测版 {target["revision"]}'
                                      f'{("，结束分钟 " + str(target["end_tick"])) if target["end_tick"] is not None else ""}）'
                                      f'为{reason}'
                                      f'（预算状态 {status or target["state"]}），不能承诺新预占'})
            continue
        if requested > free:
            blocks.append({**base, 'code': 'quota_exceeded', 'shortfall': requested - free,
                           'message': f'目标 {target["label"]}（{tid}）在水位 {target["water_seq"]}'
                                      f'（观测版 {target["revision"]}）可信余量 {margin}，'
                                      f'已预占 {held}、已消耗 {consumed}，尚余 {free}；'
                                      f'本次申请 {requested}，缺口 {requested - free}'})
    return blocks, projections


def plan(conn, workspace, body):
    request = normalize_apply(body)
    blocks, projections = evaluate(conn, workspace, request['items'])
    sequence = conn.execute('SELECT COALESCE(MAX(seq), 0) AS seq FROM reservation_event '
                             'WHERE workspace=?', (workspace,)).fetchone()['seq']
    return {'workspace': workspace, 'change_ref': request['change_ref'],
            'feasible': not blocks, 'blocks': blocks, 'projections': projections,
            'sequence': sequence}


def _rejection_report(workspace, request, blocks):
    worst = blocks[0]
    return {'error': f'变更 {request["change_ref"]} 未能占齐：{len(blocks)} 个目标在当前水位挡住排期，整笔未落账',
            'workspace': workspace, 'change_ref': request['change_ref'], 'accepted': False,
            'blocks': blocks, 'items': request['items'],
            'blocked_targets': [b['target_id'] for b in blocks],
            'primary_block': worst['target_id']}


def apply(conn, workspace, body):
    """返回 ``{'status': 201|409, 'body': ...}``；不抛业务冲突之外的异常。"""
    request = normalize_apply(body)
    ref = request['change_ref']
    existing = conn.execute('''SELECT request, outcome, http_status FROM reservation_change
                              WHERE workspace=? AND change_ref=?''', (workspace, ref)).fetchone()
    if existing is not None:
        if _loads(existing['request'], {}) == request:
            return {'status': existing['http_status'], 'body': _loads(existing['outcome'], {}),
                    'replay': True}
        raise Problem(f'变更编号 {ref} 已用于不同的目标或额度，同一变更号不能改单重提', 409,
                      details={'code': 'change_ref_conflict', 'change_ref': ref})

    blocks, _projections = evaluate(conn, workspace, request['items'])
    now = now_ms()
    seq = _next_seq(conn, workspace)
    if blocks:
        report = _rejection_report(workspace, request, blocks)
        conn.execute('''INSERT INTO reservation_change
                       (workspace, change_ref, status, seq, request, outcome, http_status,
                        created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 409, ?, ?)''',
                     (workspace, ref, REJECTED, seq, encode(request), encode(report), now, now))
        _event(conn, workspace, seq, 'apply_rejected', now, change_ref=ref,
               detail={'blocks': [{'target': b['target_id'], 'code': b['code'],
                                   'shortfall': b['shortfall']} for b in blocks]})
        return {'status': 409, 'body': report, 'replay': False}

    sums = _line_sums(conn, workspace)
    conn.execute('''INSERT INTO reservation_change
                   (workspace, change_ref, status, seq, request, outcome, http_status,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, '{}', 201, ?, ?)''',
                 (workspace, ref, HELD, seq, encode(request), now, now))
    for item in request['items']:
        tid, amount = item['target'], item['bad_requests']
        target = _target_row(conn, workspace, tid)
        held_before = sums[HELD].get(tid, 0)
        conn.execute('''INSERT INTO reservation_line
                       (workspace, change_ref, target_id, amount, status, water_seq, revision,
                        margin_at_grant, held_before, decided_at, settled_at, settle_action)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)''',
                     (workspace, ref, tid, amount, HELD, target['water_seq'],
                      target['revision'], target['margin'], held_before, now))
    receipt = change_view(conn, workspace, ref)
    conn.execute('UPDATE reservation_change SET outcome=?, updated_at=? WHERE workspace=? AND change_ref=?',
                 (encode(receipt), now, workspace, ref))
    _event(conn, workspace, seq, 'apply', now, change_ref=ref,
           detail={'items': request['items'],
                   'water_seqs': {item['target']: _target_row(conn, workspace, item['target'])['water_seq']
                                  for item in request['items']}})
    return {'status': 201, 'body': receipt, 'replay': False}


# ---------------------------------------------------------------------------
# 撤回 / 确认消耗（整笔原子结算）
# ---------------------------------------------------------------------------

def settle(conn, workspace, change_ref, action, body):
    if action not in ('withdraw', 'confirm'):
        raise Problem('结算动作只能是 withdraw 或 confirm', 400)
    settlement = normalize_settle(body)
    row = conn.execute('''SELECT status FROM reservation_change
                          WHERE workspace=? AND change_ref=?''', (workspace, change_ref)).fetchone()
    if row is None:
        raise Problem(f'预占变更不存在：{change_ref}', 404,
                      details={'code': 'change_not_found', 'change_ref': change_ref})
    current = row['status']
    target_status = RELEASED if action == 'withdraw' else CONSUMED
    if current == REJECTED:
        raise Problem('该变更的申请未占齐，没有可撤回或确认的预占', 409,
                      details={'code': 'change_not_held', 'change_ref': change_ref,
                               'status': current})
    if current == target_status:
        view = change_view(conn, workspace, change_ref)
        view['idempotent'] = True
        return view
    if current == CONSUMED and action == 'withdraw':
        raise Problem('额度已确认消耗，不能撤回；如需追加额度请提交新的变更申请', 409,
                      details={'code': 'already_consumed', 'change_ref': change_ref,
                               'status': current})
    if current == RELEASED and action == 'confirm':
        raise Problem('预占已撤回、额度已回池，不能再确认消耗', 409,
                      details={'code': 'already_released', 'change_ref': change_ref,
                               'status': current})
    now = now_ms()
    seq = _next_seq(conn, workspace)
    updated = conn.execute('''UPDATE reservation_line
                              SET status=?, settled_at=?, settle_action=?
                              WHERE workspace=? AND change_ref=? AND status=?''',
                           (target_status, now, action, workspace, change_ref, HELD))
    line_count = conn.execute('SELECT COUNT(*) AS n FROM reservation_line '
                              'WHERE workspace=? AND change_ref=?',
                              (workspace, change_ref)).fetchone()['n']
    if updated.rowcount != line_count or line_count == 0:
        raise Problem('变更的预占行状态与预期不一致，结算已中止', 409)
    conn.execute('UPDATE reservation_change SET status=?, updated_at=? '
                 'WHERE workspace=? AND change_ref=?',
                 (target_status, now, workspace, change_ref))
    _event(conn, workspace, seq, action, now, change_ref=change_ref,
           detail={'note': settlement['note'], 'evidence_ref': settlement['evidence_ref'],
                   'lines': line_count})
    view = change_view(conn, workspace, change_ref)
    view['idempotent'] = False
    return view
