"""旅程 SLO 核算。

一次入口请求经过若干个被观测位置（采集源）：登录失败可提前结束，也可继续走
鉴权与主链路，还能合法绕行。每个位置只持有自己的坏请求累计，不同位置的失败
可能属于同一批入口请求。本模块只依赖各位置在窗口内的源证据和额外登记的旅程
约束，推导端到端失败旅程数的可行上下界，并标出是哪条共享请求约束或旁路条件
收紧了界，以及应当去哪里补观测。

集合记号：位置 p 的失败集合为 F_p；旅程失败即并集 U = ⋃ F_p。同一请求在同一
位置最多记一次，因此 |F_p| 取窗口源证据给出的局部失败数区间 [l_p, h_p]。
旁路请求不经过任何位置，本身不算失败。
"""
import math
from dataclasses import dataclass

from .coverage import source_evidence
from .errors import Problem
from .roster import spans
from .series import by_source
from .venn import Infeasible, integer_upper
from .wire import integer, items, key, object_with

ENTRY_KINDS = {'entry', 'bypass', 'exclusive', 'shared'}


@dataclass(frozen=True)
class RangeNote:
    kind: str
    span: tuple
    revision: int
    positions: tuple = ()
    low: int | None = None
    high: int | None = None
    note_id: str = ''

    def view(self):
        return {'id': self.note_id, 'kind': self.kind, 'span': list(self.span),
                'revision': self.revision, 'positions': list(self.positions),
                'low': self.low, 'high': self.high}


@dataclass
class PositionEvidence:
    position: str
    fail_low: int
    fail_high: int
    exact_bad: int
    boundary_bad: int
    boundary_spans: list
    missing: list
    crossed: bool


@dataclass
class Block:
    """互斥分支把若干位置的失败集合压成一个互不相交的块。"""
    positions: list
    low: int
    high: int
    note_id: str | None = None


def _count(value, field_name, *, allow_none=False):
    if value is None and allow_none:
        return None
    return integer(value, field_name, 0)


def _position_list(rows, context, known):
    positions = []
    for row in items(rows, context, 32, 1):
        position = key(row, '位置标识')
        if position not in known:
            raise Problem(f'旅程约束引用了未登记的位置：{position}')
        if position in positions:
            raise Problem(f'{context}内位置须唯一：{position}')
        positions.append(position)
    return positions


def normalize_note(payload, known_sources, current_revision):
    if not isinstance(payload, dict) or not {'id', 'kind', 'span', 'revision'} <= set(payload):
        raise Problem('旅程约束须包含 id、kind、span、revision 字段')
    note_id = key(payload['id'], '旅程约束编号')
    kind = payload['kind']
    if kind not in ENTRY_KINDS:
        raise Problem('旅程约束类型须为 entry、bypass、exclusive 或 shared')
    integer(payload['revision'], '登记水位', 0, current_revision)
    span = tuple(spans([payload['span']], '旅程时间窗')[0])
    if kind in ('entry', 'bypass'):
        object_with(payload, 'id kind span revision low high', '入口或旁路约束')
        low = _count(payload['low'], '数量下界')
        high = _count(payload['high'], '数量上界', allow_none=True)
        if high is not None and high < low:
            raise Problem('数量上界不得小于下界')
        return RangeNote(kind, span, payload['revision'], (), low, high, note_id)
    field_name = 'positions'
    if kind == 'exclusive':
        object_with(payload, f'id kind span revision {field_name}', '互斥分支约束')
    else:
        object_with(payload, f'id kind span revision {field_name} low high', '共同请求约束')
    positions = tuple(_position_list(payload[field_name], '分支位置', known_sources))
    if len(positions) < 2:
        raise Problem('分支约束至少包含两个位置')
    if kind == 'exclusive':
        return RangeNote(kind, span, payload['revision'], positions, None, None, note_id)
    low = _count(payload['low'], '共同请求下界')
    high = _count(payload['high'], '共同请求上界', allow_none=True)
    if high is not None and high < low:
        raise Problem('共同请求上界不得小于下界')
    return RangeNote(kind, span, payload['revision'], positions, low, high, note_id)


def position_evidence(contract, grouped, window):
    result = {}
    for source in contract['sources']:
        detail = source_evidence(contract, source, grouped.get(source['id'], []), window)
        exact_bad = sum(row['bad'] for row in detail.contributions if row['kind'] == 'exact')
        boundary_bad = sum(row['bad'] for row in detail.contributions if row['kind'] == 'boundary')
        boundary_spans = [row['span'] for row in detail.contributions if row['kind'] == 'boundary']
        result[source['id']] = PositionEvidence(
            source['id'], exact_bad, exact_bad + boundary_bad, exact_bad, boundary_bad,
            boundary_spans, detail.missing, bool(boundary_bad))
    return result


def _exclusive_blocks(notes, evidence):
    blocks = []
    claimed = set()
    for note in notes:
        if note.kind != 'exclusive':
            continue
        overlap = claimed.intersection(note.positions)
        if overlap:
            raise Problem(f"互斥分支 {note.note_id} 与其他互斥分支共用位置：{sorted(overlap)}")
        claimed.update(note.positions)
        low = sum(evidence[p].fail_low for p in note.positions)
        high = sum(evidence[p].fail_high for p in note.positions)
        blocks.append(Block(list(note.positions), low, high, note.note_id))
    grouped = {p for block in blocks for p in block.positions}
    for position, detail in evidence.items():
        if position not in grouped:
            blocks.append(Block([position], detail.fail_low, detail.fail_high))
    return sorted(blocks, key=lambda block: block.positions)


def _block_lookup(blocks):
    owner = {}
    for block in blocks:
        for position in block.positions:
            owner[position] = block
    return owner


def _venn_inputs(notes, evidence, entry_room):
    """把旅程约束整理成 Venn 区域线性规划的入参。"""
    ranges = {position: (detail.fail_low, detail.fail_high)
              for position, detail in evidence.items()}
    exclusive_groups = [list(note.positions) for note in notes if note.kind == 'exclusive']
    shared_notes = [(list(note.positions), note.low, note.high)
                    for note in notes if note.kind == 'shared' and note.high is not None]
    return {'ranges': ranges, 'exclusive_groups': exclusive_groups,
            'shared_notes': shared_notes, 'entry_room': entry_room}


def compute_journey(contract, readings, notes, end, revision, window_length=None):
    length = contract['policy']['budget_window'] if window_length is None else window_length
    if end < length:
        raise Problem('核算结束分钟不足以容纳完整旅程窗')
    window = (end - length, end)
    grouped = by_source(readings)
    evidence = position_evidence(contract, grouped, window)
    active = [note for note in notes if note.span == window and note.revision <= revision]
    blocks = _exclusive_blocks(active, evidence)
    owner = _block_lookup(blocks)

    entry = next((note for note in active if note.kind == 'entry'), None)
    bypass = next((note for note in active if note.kind == 'bypass'), None)

    bound_evidence = []
    conflicts = []

    for detail in sorted(evidence.values(), key=lambda item: item.position):
        bound_evidence.append({
            'kind': 'local', 'position': detail.position, 'low': detail.fail_low,
            'high': detail.fail_high, 'note': None,
            'text': f"位置 {detail.position} 的窗口局部失败累计 [{detail.fail_low}, {detail.fail_high}]",
        })

    for block in blocks:
        if block.note_id:
            bound_evidence.append({
                'kind': 'exclusive', 'positions': block.positions, 'low': block.low,
                'high': block.high, 'note': block.note_id,
                'text': f"互斥分支 {block.note_id} 内失败集合不相交，块内失败为确定的 "
                        f"{block.low} ～ {block.high}",
            })

    # 下界：无共享信息时至少是最大的块；共同请求约束给出可证的重合量。
    lower = max((block.low for block in blocks), default=0)
    strongest = next(block for block in blocks if block.low == lower)
    bound_evidence.append({
        'kind': 'union_floor', 'positions': strongest.positions, 'low': lower, 'high': None,
        'note': strongest.note_id,
        'text': (f"互斥分支 {strongest.note_id} 的块内失败下界 {lower}" if strongest.note_id else
                 f"位置 {strongest.positions[0]} 的局部失败下界 {lower}，是当前最大的可证失败集合"),
    })
    for note in active:
        if note.kind != 'shared':
            continue
        members = [owner[p] for p in note.positions]
        if len({id(block) for block in members}) != len(note.positions):
            if note.high is None or note.high >= 1:
                conflicts.append({
                    'code': 'shared_inside_exclusive', 'note': note.note_id,
                    'text': f"共同请求约束 {note.note_id} 要求同一请求经过互斥分支内的多个位置，"
                            '与分支互斥矛盾',
                })
            continue
        sum_low = sum(evidence[p].fail_low for p in note.positions)
        k = len(note.positions)
        if note.high is not None:
            # 每个请求最多被 k 个位置重复计数，而共同经过者至多 note.high 个：
            # |⋃ F_p| ≥ (Σl_p − k·c_hi) / (k − 1)，Bonferroni 型整数下界。
            candidate = max(0, math.ceil((sum_low - k * note.high) / (k - 1)))
            before = lower
            lower = max(lower, candidate)
            bound_evidence.append({
                'kind': 'shared', 'positions': list(note.positions), 'low': candidate,
                'high': None, 'note': note.note_id,
                'text': f"共同请求约束 {note.note_id}（共同经过 ≤ {note.high}）把失败并集下界"
                        f"从 {before} 收紧到 {max(before, candidate)}",
            })
        if note.low:
            bound_evidence.append({
                'kind': 'shared_floor', 'positions': list(note.positions), 'low': note.low,
                'high': note.high, 'note': note.note_id,
                'text': f"共同请求约束 {note.note_id} 登记共同经过 ≥ {note.low}"
                        + (f" ～ {note.high}" if note.high is not None else ''),
            })

    # 上界：互斥块之间仍可重合，朴素上界为各块上界之和；再用 Venn 区域线性规划
    # 吸收局部失败区间、共同请求约束和入口旁路条件，取得可证的紧上界。
    naive_high = sum(block.high for block in blocks)
    upper = naive_high

    entry_low = entry.low if entry else None
    entry_high = entry.high if entry else None
    bypass_low = bypass.low if bypass else 0
    bypass_high = bypass.high if bypass else None

    if entry is not None:
        bound_evidence.append({
            'kind': 'entry', 'low': entry.low, 'high': entry.high, 'note': entry.note_id,
            'text': f"入口请求约束 {entry.note_id}：窗口入口请求 {entry.low}"
                    + (' 起' if entry.high is None else f" ～ {entry.high}"),
        })
    if bypass is not None:
        bound_evidence.append({
            'kind': 'bypass', 'low': bypass.low, 'high': bypass.high, 'note': bypass.note_id,
            'text': f"旁路约束 {bypass.note_id}：合法绕行 {bypass.low}"
                    + (' 起' if bypass.high is None else f" ～ {bypass.high}")
                    + '，绕行本身不计失败',
        })

    entry_room = None
    if entry is not None:
        # 只有经过至少一个位置的请求才可能出现在失败并集里。
        room_low = entry.low - (bypass_high if bypass is not None and bypass.high is not None else 0)
        if room_low < lower:
            conflicts.append({
                'code': 'entry_bypass_infeasible', 'note': entry.note_id,
                'text': f"入口 {entry.low}"
                        + (f" ～ {entry.high}" if entry.high is not None else ' 起')
                        + ' 扣除可行旁路上界后仍容不下已证明的失败并集下界',
            })
        if entry.high is not None:
            entry_room = entry.high - bypass_low
            bound_evidence.append({
                'kind': 'entry_bypass', 'low': None, 'high': entry_room,
                'note': bypass.note_id if bypass else entry.note_id,
                'text': f"入口上界 {entry.high} 扣除旁路下界 {bypass_low}，经过位置的请求至多 "
                        f"{entry_room}，作为失败并集的总量上限",
            })

    lp_inputs = _venn_inputs(active, evidence, entry_room)
    try:
        lp_high = integer_upper(**lp_inputs)
    except Infeasible:
        conflicts.append({
            'code': 'venn_infeasible', 'note': None,
            'text': '局部失败区间、共同请求约束与入口旁路条件联立后不存在可行的请求分配',
        })
    else:
        before = upper
        upper = min(upper, lp_high)
        if upper < before:
            bound_evidence.append({
                'kind': 'venn', 'low': None, 'high': upper, 'note': None,
                'text': f"Venn 区域联立把失败并集上界从 {before} 收紧到 {upper}",
            })

    if upper < lower:
        conflicts.append({
            'code': 'bounds_infeasible', 'note': None,
            'text': f'端到端失败下界 {lower} 已高于上界 {upper}，输入约束互相矛盾',
        })

    watch = _watch_list(evidence, active)
    budget = _budget(contract, lower, upper, entry_low, entry_high, bool(conflicts))
    return {
        'window': list(window), 'revision': revision,
        'positions': {name: _position_view(detail) for name, detail in
                      sorted(evidence.items(), key=lambda item: item[0])},
        'blocks': [{'positions': block.positions, 'low': block.low, 'high': block.high,
                    'note': block.note_id} for block in blocks],
        'notes': [note.view() for note in
                  sorted(active, key=lambda item: (item.kind, item.note_id))],
        'failed_journeys': {'low': lower, 'high': upper,
                            'naive_high': naive_high, 'contradictory': bool(conflicts)},
        'bound_evidence': bound_evidence,
        'conflicts': conflicts,
        'budget': budget,
        'watch': watch,
    }


def _position_view(detail):
    return {'fail_low': detail.fail_low, 'fail_high': detail.fail_high,
            'exact_bad': detail.exact_bad, 'boundary_bad': detail.boundary_bad,
            'boundary_spans': detail.boundary_spans, 'missing': detail.missing,
            'crossed_window_boundary': detail.crossed}


def _watch_list(evidence, notes):
    watch = []
    for detail in evidence.values():
        if detail.crossed:
            watch.append({
                'kind': 'boundary', 'position': detail.position, 'spans': detail.boundary_spans,
                'text': f"在位置 {detail.position} 补到窗口结束分钟的观测，可把跨界差量 "
                        f"{detail.boundary_spans} 的归属固定，局部失败区间当前为 "
                        f"[{detail.fail_low}, {detail.fail_high}]",
            })
        if detail.missing:
            watch.append({
                'kind': 'missing', 'position': detail.position, 'spans': detail.missing,
                'text': f"位置 {detail.position} 的参与分钟 {detail.missing} 缺测，补齐后可确认"
                        '局部失败累计',
            })
    for note in notes:
        if note.kind == 'shared' and note.high is None:
            watch.append({
                'kind': 'shared_range', 'note': note.note_id, 'positions': list(note.positions),
                'text': f"共同请求约束 {note.note_id} 只有下界，补采这组位置的共同经过请求数上界"
                        '才能继续收紧失败并集下界',
            })
        if note.kind in ('entry', 'bypass') and note.high is None:
            watch.append({
                'kind': 'entry_range', 'note': note.note_id,
                'text': f"{('入口请求' if note.kind == 'entry' else '旁路')}约束 {note.note_id} "
                        '只有下界，登记上界后才能给出失败并集的旁路收紧',
            })
    return watch


def _budget(contract, lower, upper, entry_low, entry_high, contradictory):
    from fractions import Fraction

    ppm = contract['policy']['slo_ppm']
    allowed_rate = Fraction(1_000_000 - ppm, 1_000_000)
    result = {'slo_ppm': ppm, 'status': 'undecided', 'allowed_low': None,
              'allowed_high': None, 'failed_low': lower, 'failed_high': upper}
    if contradictory:
        result['status'] = 'contradictory'
        return result
    if entry_low is None:
        result['status'] = 'no_entry'
        return result
    allowed_low = allowed_rate * entry_low
    allowed_high = allowed_rate * entry_high if entry_high is not None else None
    result['allowed_low'] = float(allowed_low)
    result['allowed_high'] = float(allowed_high) if allowed_high is not None else None
    if allowed_high is not None and Fraction(lower) > allowed_high:
        result['status'] = 'breach'
    elif Fraction(upper) <= allowed_low:
        result['status'] = 'within'
    else:
        result['status'] = 'undecided'
    return result
