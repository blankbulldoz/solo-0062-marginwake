"""独立参照核算器（oracle）。

完全依据 ``PROJECT_SPEC.md``「核算边界」一节重新实现，**不导入**
``marginwake`` 的任何核算模块，因此与现有接口是两套独立代码路径。

核心模型（与契约文字逐条对应）：

* 时间为整数分钟、半开区间 ``[start, end)``；
* 每个采集源的应参与分钟 = 名册区间 ∩ 核算窗，再减去该源全部豁免的并集
  （重合豁免合并，不重复扣除）；
* 相邻同代样本给出一条可信差量 ``[tick_left, tick_right)`` 与好/坏增量；
  跨代或超过 ``max_gap`` 的差量不可采信，记为 epoch/gap 断点；
* 可信差量与应参与分钟求交：
  - 交集分钟数等于整段长度 → 差量完全归属（exact）；
  - 否则整段差量作为边界不确定量（boundary），好、坏各自在
    ``[0, 整段增量]`` 上独立取极值；同一段被豁免切成多块也只计一次；
* 预算余量 ``R = 容许坏请求比例 * 总请求 - 已消耗坏请求``，
  上下界用 ``fractions.Fraction`` 精确计算，显示才做四位小数四舍五入；
* 燃烧率倍数 = (坏请求 / 总请求) / 容许比例，同样取包络；
* 裁决严格复刻契约的准入顺序（含等于阈值算超限、预算上界 <=0 耗尽、
  下界 >0 为正、其余未决）。

此外提供 ``histogram_world``：把同一份累计点分解成一种具体的事件发生
位置（每分钟好/坏事件数直方图），从而支持「同一组点 ↔ 多种事件位置」
的世界枚举。
"""

from dataclasses import dataclass, field
from fractions import Fraction
from itertools import pairwise

ONE_MILLION = 1_000_000

# ---------------------------------------------------------------------------
# 区间原语（独立实现，语义与 marginwake/intervals.py 相同但代码独立）
# ---------------------------------------------------------------------------

Span = tuple[int, int]


def intersect(left: Span, right: Span) -> Span | None:
    start = max(left[0], right[0])
    end = min(left[1], right[1])
    return (start, end) if start < end else None


def merge_spans(spans) -> list[Span]:
    """合并相交或相邻的区间；输入可为任意可迭代对象。"""
    merged: list[Span] = []
    for start, end in sorted((int(a), int(b)) for a, b in spans):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def subtract_spans(spans, holes) -> list[Span]:
    """从 spans 中扣除 holes（两者都先视为已排序/可合并）。"""
    result: list[Span] = []
    for start, end in merge_spans(spans):
        cursor = start
        for h_start, h_end in merge_spans(holes):
            if h_end <= cursor:
                continue
            if h_start >= end:
                break
            if h_start > cursor:
                result.append((cursor, min(h_start, end)))
            cursor = max(cursor, h_end)
            if cursor >= end:
                break
        if cursor < end:
            result.append((cursor, end))
    return result


def span_minutes(spans) -> int:
    return sum(end - start for start, end in spans)


def round4(value: Fraction) -> float:
    """复刻生产接口的显示口径：round(float(Fraction), 4)。"""
    return round(float(value), 4)


# ---------------------------------------------------------------------------
# 输入事实
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Point:
    source: str
    tick: int
    epoch: str
    total: int
    bad: int

    @property
    def good(self) -> int:
        return self.total - self.bad


def points_from_rows(rows) -> list[Point]:
    return [Point(r["source"], int(r["tick"]), str(r["epoch"]),
                  int(r["total"]), int(r["bad"])) for r in rows]


@dataclass
class SegmentRow:
    source: str
    span: Span
    kind: str            # exact | boundary | epoch | gap
    good: int | None
    bad: int | None
    eligible_parts: list[Span]

    def wire(self) -> dict:
        return {"span": list(self.span), "eligible": [list(p) for p in self.eligible_parts],
                "kind": self.kind, "good": self.good, "bad": self.bad}


@dataclass
class WindowAccount:
    name: str
    length: int
    window: Span
    required_minutes: int
    covered_minutes: int
    sources: dict
    exact_good: int
    exact_bad: int
    boundary_good: int
    boundary_bad: int
    segments: list[SegmentRow] = field(default_factory=list)

    @property
    def total_min(self) -> int:
        return self.exact_good + self.exact_bad

    @property
    def total_max(self) -> int:
        return (self.exact_good + self.exact_bad
                + self.boundary_good + self.boundary_bad)

    def counts_wire(self) -> dict:
        return {"exact_good": self.exact_good, "exact_bad": self.exact_bad,
                "boundary_good": self.boundary_good, "boundary_bad": self.boundary_bad,
                "total_min": self.total_min, "total_max": self.total_max}


# ---------------------------------------------------------------------------
# 几何与差量分解
# ---------------------------------------------------------------------------

def participation(contract: dict, source_id: str, window: Span):
    source = next(s for s in contract["sources"] if s["id"] == source_id)
    roster_in_window = merge_spans(intersect(slot, window) for slot in source["roster"])
    masks = merge_spans(e["span"] for e in contract.get("exemptions", [])
                        if e["source"] == source_id)
    eligible = subtract_spans(roster_in_window, masks)
    waived = subtract_spans(roster_in_window, eligible)
    return source, roster_in_window, eligible, waived


def decompose_window(contract: dict, points: list[Point], end: int, length: int,
                     name: str = "budget") -> WindowAccount:
    """对一个核算窗做完整的几何切分 + 差量归属（独立参照）。"""
    policy = contract["policy"]
    window = (end - length, end)
    max_gap = int(policy["max_gap"])

    by_source: dict[str, list[Point]] = {s["id"]: [] for s in contract["sources"]}
    for point in points:
        by_source.setdefault(point.source, []).append(point)

    required_total = covered_total = 0
    eg = eb = bg = bb = 0
    source_summary: dict[str, dict] = {}
    all_segments: list[SegmentRow] = []

    for source_id in (s["id"] for s in contract["sources"]):
        _source, roster, eligible, waived = participation(contract, source_id, window)
        required = span_minutes(eligible)
        required_total += required

        ordered = sorted(by_source.get(source_id, []), key=lambda p: p.tick)
        covered_parts: list[Span] = []
        rows: list[SegmentRow] = []

        for left, right in pairwise(ordered):
            seg_span = (left.tick, right.tick)
            if seg_span[0] >= window[1]:
                break
            if seg_span[1] <= window[0]:
                continue

            if left.epoch != right.epoch:
                kind, delta_good, delta_bad = "epoch", None, None
            elif right.tick - left.tick > max_gap:
                kind, delta_good, delta_bad = "gap", None, None
            else:
                kind = "observed"
                delta_good = right.good - left.good
                delta_bad = right.bad - left.bad

            parts = [part for slot in eligible
                     if (part := intersect(seg_span, slot)) is not None]
            row = SegmentRow(source_id, seg_span, kind, delta_good, delta_bad, parts)
            rows.append(row)
            all_segments.append(row)

            if not parts or kind != "observed":
                continue

            covered_parts.extend(parts)
            if span_minutes(parts) == seg_span[1] - seg_span[0]:
                row.kind = "exact"
                eg += delta_good
                eb += delta_bad
            else:
                # 整段差量作为边界量；同一差量即使被豁免切成多块也只加一次。
                row.kind = "boundary"
                bg += delta_good
                bb += delta_bad

        covered_union = merge_spans(covered_parts)
        covered = span_minutes(covered_union)
        covered_total += covered
        source_summary[source_id] = {
            "required_minutes": required,
            "covered_minutes": covered,
            "exempt_minutes": span_minutes(waived),
            "roster": [list(s) for s in roster],
            "eligible": [list(s) for s in eligible],
            "covered": [list(s) for s in covered_union],
            "missing": [list(s) for s in subtract_spans(eligible, covered_union)],
            "exempt": [list(s) for s in waived],
        }

    return WindowAccount(name, length, window, required_total, covered_total,
                         source_summary, eg, eb, bg, bb, all_segments)


# ---------------------------------------------------------------------------
# 预算 / 燃烧 / 裁决（精确有理数）
# ---------------------------------------------------------------------------

def allowance_rate(policy: dict) -> Fraction:
    return Fraction(ONE_MILLION - int(policy["slo_ppm"]), ONE_MILLION)


def budget_envelope(acc: WindowAccount, policy: dict):
    """返回 (low, high) 余量 Fraction，以及生产口径的 status。"""
    rate = allowance_rate(policy)
    upper_bad = acc.exact_bad + acc.boundary_bad
    upper_good = acc.exact_good + acc.boundary_good
    low = rate * (acc.exact_good + upper_bad) - upper_bad
    high = rate * (upper_good + acc.exact_bad) - acc.exact_bad

    required, covered = acc.required_minutes, acc.covered_minutes
    min_requests = int(policy["min_requests"])
    if required == 0:
        status = "outside"
    elif covered < required:
        status = "missing"
    elif acc.total_max == 0:
        status = "idle"
    elif acc.total_min < min_requests:
        status = "insufficient"
    elif high <= 0:
        status = "exhausted"
    elif low > 0:
        status = "positive"
    else:
        status = "ambiguous"
    return low, high, status


def burn_envelope(acc: WindowAccount, policy: dict):
    required, covered = acc.required_minutes, acc.covered_minutes
    min_requests = int(policy["min_requests"])
    if required == 0 or covered < required or acc.total_min < min_requests:
        return None, None, "unknown"
    rate = allowance_rate(policy)
    low_ratio = Fraction(acc.exact_bad, acc.exact_good + acc.boundary_good + acc.exact_bad) / rate
    high_ratio = Fraction(acc.exact_bad + acc.boundary_bad,
                         acc.exact_good + acc.exact_bad + acc.boundary_bad) / rate
    threshold = Fraction(int(policy["burn_milli"]), 1000)
    if low_ratio >= threshold:       # 等于阈值算超限
        state = "over"
    elif high_ratio < threshold:     # 上界仍严格低于阈值才可证明清除
        state = "under"
    else:
        state = "unknown"
    return low_ratio, high_ratio, state


def agreement(short_state: str, long_state: str) -> str:
    if short_state == "over" and long_state == "over":
        return "active"
    if "under" in (short_state, long_state):
        return "clear"
    return "unknown"


def gate_verdict(budget_status: str, burn_state: str) -> dict:
    reasons = []
    if budget_status != "positive":
        reasons.append(f"budget_{budget_status}")
    if burn_state != "clear":
        reasons.append(f"burn_{burn_state}")
    if budget_status == "exhausted" or burn_state == "active":
        state = "hold"
    elif not reasons:
        state = "allow"
    else:
        state = "review"
    return {"state": state, "reasons": reasons}


def assess(contract: dict, rows, end: int) -> dict:
    """产出与生产 report.compute 同构的独立参照报告（Fraction 保留在 *_frac）。"""
    policy = contract["policy"]
    points = points_from_rows(rows)
    windows: dict[str, dict] = {}
    for name, key in (("budget", "budget_window"), ("short", "short_window"),
                      ("long", "long_window")):
        length = int(policy[key])
        acc = decompose_window(contract, points, end, length, name)
        view = {
            "span": list(acc.window),
            "required_minutes": acc.required_minutes,
            "covered_minutes": acc.covered_minutes,
            "sources": acc.sources,
            "counts": acc.counts_wire(),
        }
        if name == "budget":
            low, high, status = budget_envelope(acc, policy)
            view.update({"status": status,
                         "remaining_low_frac": low, "remaining_high_frac": high,
                         "remaining_low": round4(low), "remaining_high": round4(high)})
        else:
            low, high, state = burn_envelope(acc, policy)
            view.update({"state": state,
                         "low_frac": low, "high_frac": high,
                         "low": None if low is None else round4(low),
                         "high": None if high is None else round4(high)})
        windows[name] = view
    burn_state = agreement(windows["short"]["state"], windows["long"]["state"])
    gate = gate_verdict(windows["budget"]["status"], burn_state)
    return {"workspace": contract["id"], "end": end, "policy": policy,
            "windows": windows, "burn": burn_state, "gate": gate}


# ---------------------------------------------------------------------------
# 具体事件位置世界（god's-eye histogram）
# ---------------------------------------------------------------------------

@dataclass
class Placement:
    """把每条边界差量的好/坏事件分配到具体分钟。

    allocations: {(source, seg_start, seg_end): {"good": {minute: count},
                                                  "bad": {minute: count}}}
    未列出的差量视为完全归属（exact 段的事件按其差量整体落在段内即可，
    评估时直接使用 exact 计数）。
    """
    allocations: dict

    def histograms(self) -> dict:
        return self.allocations


def world_counts_for_window(contract: dict, hist: dict, end: int, length: int):
    """从逐分钟事件直方图计算某窗、某源几何下的真实好/坏计数。

    hist: {(source, minute): (good_events, bad_events)}。
    只统计落在该窗 eligible 分钟集合内的事件。
    """
    window = (end - length, end)
    good = bad = 0
    per_source = {}
    for source in contract["sources"]:
        sid = source["id"]
        _r, roster, eligible, _w = participation(contract, sid, window)
        eligible_minutes = {m for start, stop in eligible for m in range(start, stop)}
        sg = sb = 0
        for (src, minute), (g, b) in hist.items():
            if src == sid and minute in eligible_minutes:
                sg += g
                sb += b
        good += sg
        bad += sb
        per_source[sid] = (sg, sb)
    return good, bad, per_source


def evaluate_histogram_world(contract: dict, hist: dict, end: int) -> dict:
    """对一个具体事件位置世界给出三窗真实指标与裁决。

    覆盖/最小请求等准入前提沿用观测几何（造世界时保证样点支撑完整）；
    这里对真实计数直接做有理数判定。
    """
    policy = contract["policy"]
    rate = allowance_rate(policy)
    result = {}
    world_budget = {}
    for name, key in (("budget", "budget_window"), ("short", "short_window"),
                      ("long", "long_window")):
        length = int(policy[key])
        g, b, per_source = world_counts_for_window(contract, hist, end, length)
        if name == "budget":
            remaining = rate * (g + b) - b
            bstatus = "positive" if remaining > 0 else "exhausted"
            world_budget = {"good": g, "bad": b, "remaining_frac": remaining,
                            "status": bstatus}
        else:
            threshold = Fraction(int(policy["burn_milli"]), 1000)
            if g + b == 0:
                state = "unknown"
                ratio = None
            else:
                ratio = Fraction(b, g + b) / rate
                state = "over" if ratio >= threshold else "under"
            result[name] = {"good": g, "bad": b, "ratio_frac": ratio, "state": state}
    burn_state = agreement(result["short"]["state"], result["long"]["state"])
    gate = gate_verdict(world_budget["status"], burn_state)
    return {"budget": world_budget, "burn_windows": result, "burn": burn_state,
            "gate": gate}


def corner_attribution_vectors(acc: WindowAccount):
    """预算包络四个极值角对应的 (ag, ab) 聚合向量（按边界段）。

    返回 (low_corner, high_corner)，每个是 {segment_index: (ag, ab)}。
    """
    boundary = [r for r in acc.segments if r.kind == "boundary"]
    low_corner, high_corner = {}, {}
    for i, row in enumerate(boundary):
        dg, db = row.good, row.bad
        # R 对 ag 单调增、对 ab 单调减：下界取 ag=0, ab=db
        low_corner[i] = (0, db)
        # 上界取 ag=dg, ab=0
        high_corner[i] = (dg, 0)
    return boundary, low_corner, high_corner
