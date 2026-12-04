"""世界枚举与日常扩大覆盖办法。

三层手段，成本与证明力不同：

1. ``grid_outcomes`` —— 精确归因网格：对每条边界差量枚举
   ``ag ∈ [0,Δgood]``、``ab ∈ [0,Δbad]`` 的全部组合。这是「完整枚举」，
   节点数 ∏(Δg_i+1)(Δb_i+1)，输入一大就爆炸，只用于小规模锚点世界和
   差错缩小后的局部精确对照。
2. ``corner_check`` —— 角点代数：预算余量与燃烧率都是归因变量的单调
   分式，极值必在网格角点；用 ``spec_oracle`` 的 Fraction 闭式直接算
   包络（O(段数)），并在所有小网格世界上用穷举验证角点归约成立。
3. ``sample_histograms`` —— 日常运行的扩大覆盖：带固定种子生成多种
   「同一组点、不同事件发生位置」的逐分钟直方图世界（角点位置 +
   随机分区位置），逐一验证真实结果落在接口包络内，并标记
   「接口稳健裁决为待核/退回、但存在具体世界可放行」的精度线索。
"""

import random
import time
from fractions import Fraction
from itertools import product

from . import spec_oracle as ora


# ---------------------------------------------------------------------------
# 精确归因网格
# ---------------------------------------------------------------------------

def grid_size(acc: ora.WindowAccount) -> int:
    nodes = 1
    for row in acc.segments:
        if row.kind == "boundary":
            nodes *= (row.good + 1) * (row.bad + 1)
    return nodes


def grid_outcomes_paired(contract, rows, end, length):
    """对齐每条边界段的 (ag, ab) 联合枚举（每个段一个 (ag,ab) 笛卡尔）。"""
    policy = contract["policy"]
    acc = ora.decompose_window(contract, ora.points_from_rows(rows), end, length)
    boundary = [r for r in acc.segments if r.kind == "boundary"]
    choices = [[(ag, ab) for ag in range(r.good + 1) for ab in range(r.bad + 1)]
                for r in boundary]
    rate_num = 1_000_000 - int(policy["slo_ppm"])
    rate_den = 1_000_000
    outcomes = []
    eg, eb = acc.exact_good, acc.exact_bad
    for combo in product(*choices):
        ag_sum = sum(pair[0] for pair in combo)
        ab_sum = sum(pair[1] for pair in combo)
        g, b = eg + ag_sum, eb + ab_sum
        rem_num = rate_num * (g + b) - rate_den * b
        outcomes.append({"good": g, "bad": b, "remaining_num": rem_num,
                        "attribution": [list(pair) for pair in combo]})
    return acc, boundary, outcomes


def verify_corner_reduction(contract, rows, end, length, budget_nodes=200_000):
    """穷举小网格，验证闭式上下界 == 网格真实 min/max。

    返回 dict：checked（是否真的跑了网格）、nodes、grid_min/max（Fraction）、
    closed_low/high（Fraction）、ok。
    """
    acc = ora.decompose_window(contract, ora.points_from_rows(rows), end, length)
    nodes = grid_size(acc)
    low_f, high_f, status = ora.budget_envelope(acc, contract["policy"])
    if nodes > budget_nodes:
        return {"checked": False, "nodes": nodes,
                "closed_low": str(low_f), "closed_high": str(high_f),
                "reason": f"grid {nodes} > budget {budget_nodes}"}
    _acc2, _boundary, outcomes = grid_outcomes_paired(contract, rows, end, length)
    nums = [o["remaining_num"] for o in outcomes]
    den = 1_000_000
    grid_min = Fraction(min(nums), den)
    grid_max = Fraction(max(nums), den)
    ok = grid_min == low_f and grid_max == high_f
    return {"checked": True, "nodes": nodes, "outcomes": len(outcomes),
            "grid_min": str(grid_min), "grid_max": str(grid_max),
            "closed_low": str(low_f), "closed_high": str(high_f), "ok": ok}


# ---------------------------------------------------------------------------
# 种子化事件位置直方图世界
# ---------------------------------------------------------------------------

def distribute_counts(total: int, minutes: list[int], rng: random.Random) -> dict[int, int]:
    """把 total 个同类事件分配到若干分钟（整数计数，带种子随机权重）。"""
    if total == 0 or not minutes:
        return {m: 0 for m in minutes}
    weights = [rng.random() + 0.05 for _ in minutes]
    wsum = sum(weights)
    raw = [total * w / wsum for w in weights]
    counts = [int(x) for x in raw]
    remainder = total - sum(counts)
    frac_order = sorted(range(len(minutes)),
                        key=lambda i: raw[i] - counts[i], reverse=True)
    for k in range(remainder):
        counts[frac_order[k % len(frac_order)]] += 1
    return {m: c for m, c in zip(minutes, counts) if c}


def random_histogram(contract: dict, rows, end: int, seed: int,
                     mode: str = "random") -> dict:
    """生成一个与累计点完全相容的逐分钟事件位置世界。

    对每条相邻样本差量，把 Δgood/Δbad 分配到差量覆盖的分钟槽
    ``[tick_left, tick_right)``。mode:
    * ``random`` —— 种子加权随机分配；
    * ``corner-low`` —— 好事件尽量移出应参与区、坏事件压进应参与区
      （预算下界角点的一种可实现位置）；
    * ``corner-high`` —— 反向（预算上界角点）。
    """
    rng = random.Random(seed)
    points = ora.points_from_rows(rows)
    by_source: dict[str, list[ora.Point]] = {}
    for p in points:
        by_source.setdefault(p.source, []).append(p)

    hist: dict[tuple[str, int], list[int]] = {}

    def add(minute, g, b, sid):
        if g == 0 and b == 0:
            return
        key = (sid, minute)
        cur = hist.get(key, [0, 0])
        cur[0] += g
        cur[1] += b
        hist[key] = cur

    # 预算窗几何，用于角点模式判断分钟是否应参与
    bw = (end - int(contract["policy"]["budget_window"]), end)
    for sid, pts in by_source.items():
        pts = sorted(pts, key=lambda p: p.tick)
        _src, roster, eligible, _waived = ora.participation(contract, sid, bw)
        eligible_minutes = {m for s, e in eligible for m in range(s, e)}
        for left, right in zip(pts, pts[1:]):
            if left.epoch != right.epoch or right.tick - left.tick > contract["policy"]["max_gap"]:
                continue  # 不可采信差量没有事件归属，跳过
            dg, db = right.good - left.good, right.bad - left.bad
            minutes = list(range(left.tick, right.tick))
            if not minutes:
                continue
            in_zone = [m for m in minutes if m in eligible_minutes]
            out_zone = [m for m in minutes if m not in eligible_minutes]
            if mode == "random":
                g_map = distribute_counts(dg, minutes, rng)
                b_map = distribute_counts(db, minutes, rng)
                for m, c in g_map.items():
                    add(m, c, 0, sid)
                for m, c in b_map.items():
                    add(m, 0, c, sid)
            elif mode in ("corner-low", "corner-high"):
                # 角点只在「该段与应参与区部分相交」时才有意义；
                # 完全归属段任意放（放在段首）。
                if set(minutes) <= eligible_minutes or not in_zone or not out_zone:
                    add(minutes[0], dg, db, sid)
                    continue
                if mode == "corner-low":
                    # 下界：good 放区外，bad 放区内
                    g_map = distribute_counts(dg, out_zone, rng)
                    b_map = distribute_counts(db, in_zone, rng)
                else:
                    g_map = distribute_counts(dg, in_zone, rng)
                    b_map = distribute_counts(db, out_zone, rng)
                for m, c in g_map.items():
                    add(m, c, 0, sid)
                for m, c in b_map.items():
                    add(m, 0, c, sid)
    return {k: tuple(v) for k, v in hist.items()}


def sample_worlds(contract: dict, rows, end: int, k: int = 10, seed: int = 0):
    """生成 k 个日常抽样世界：2 个角点 + (k-2) 个种子随机世界。"""
    worlds = []
    worlds.append((f"corner-low#{seed}", random_histogram(contract, rows, end, seed + 1, "corner-low")))
    worlds.append((f"corner-high#{seed}", random_histogram(contract, rows, end, seed + 2, "corner-high")))
    for j in range(max(0, k - 2)):
        worlds.append((f"random#{seed}-{j}",
                       random_histogram(contract, rows, end, seed + 100 + j, "random")))
    return worlds


# ---------------------------------------------------------------------------
# 规模证据：枚举复杂度增长 vs 角点代数
# ---------------------------------------------------------------------------

def growth_table(segment_counts=(1, 2, 3, 5, 8), max_nodes=20_000_000):
    """每条边界段取 (dg=db=c)，网格节点 = (c+1)^(2k) 的单段口径演示。

    这里固定 k=1..6 条同规格段，给出节点数与是否仍可穷举。
    """
    table = []
    for k in (1, 2, 3, 4, 5, 6):
        row = {"segments": k}
        for c in segment_counts:
            nodes = ((c + 1) ** 2) ** k
            row[f"c={c}"] = {"nodes": nodes,
                             "exhaustive": nodes <= max_nodes}
        table.append(row)
    return table


def timing_benchmark():
    """比较完整网格与闭式角点在大差量下的耗时量级。

    构造 k 条被豁免在中段切开的差量段（每段都是 boundary），这样网格节点
    数随计数与段数爆炸，而角点代数始终 O(段数)。
    """
    from .worlds import contract as make_contract, row

    def build(k, c_good, c_bad, tag):
        wid = f"lab-bench-{tag}"
        step = 100
        ticks = [j * step for j in range(k + 1)]
        pol = {"slo_ppm": 990_000, "budget_window": k * step,
               "short_window": 20, "long_window": 60, "min_requests": 1,
               "burn_milli": 2000, "max_gap": 10_000}
        exemptions = [(f"ex-{j}", "a", [j * step + 40, j * step + 60])
                      for j in range(k)]
        c = make_contract(wid, [("a", [[0, k * step + 1000]])],
                          exemptions=exemptions, pol=pol)
        rows = [row("a", ticks[0], "e1", 0, 0)]
        total = bad = 0
        for j in range(k):
            total += c_good + c_bad
            bad += c_bad
            rows.append(row("a", ticks[j + 1], "e1", total, bad))
        return c, rows, ticks[-1]

    out = []
    # 网格仍可跑的中小规格：实测穷举耗时
    for k, c in ((2, 1), (4, 1), (6, 1), (4, 2)):
        ccontract, crows, cend = build(k, c, c, f"small-{k}-{c}")
        t0 = time.perf_counter()
        report = ora.assess(ccontract, crows, cend)
        t_algebra = time.perf_counter() - t0
        acc = ora.decompose_window(ccontract, ora.points_from_rows(crows), cend,
                                   ccontract["policy"]["budget_window"])
        nodes = grid_size(acc)
        t0 = time.perf_counter()
        enu_out = grid_outcomes_paired(ccontract, crows, cend,
                                       ccontract["policy"]["budget_window"])
        t_grid = time.perf_counter() - t0
        out.append({"kind": "small-grid", "segments": k,
                    "delta_good": c, "delta_bad": c, "grid_nodes": nodes,
                    "grid_outcomes": len(enu_out[2]),
                    "algebra_seconds": round(t_algebra, 6),
                    "grid_seconds": round(t_grid, 6), "grid_skipped": False,
                    "budget_low": str(report["windows"]["budget"]["remaining_low_frac"]),
                    "budget_high": str(report["windows"]["budget"]["remaining_high_frac"])})

    # 大计数：网格不可行，角点代数仍瞬时
    for k, cg, cb in ((8, 5_000, 500), (8, 50_000, 5_000), (16, 1_000_000, 100_000)):
        ccontract, crows, cend = build(k, cg, cb, f"big-{k}-{cg}")
        t0 = time.perf_counter()
        report = ora.assess(ccontract, crows, cend)
        t_algebra = time.perf_counter() - t0
        acc = ora.decompose_window(ccontract, ora.points_from_rows(crows), cend,
                                   ccontract["policy"]["budget_window"])
        nodes = grid_size(acc)
        out.append({"kind": "large-algebra", "segments": k,
                    "delta_good": cg, "delta_bad": cb, "grid_nodes": nodes,
                    "algebra_seconds": round(t_algebra, 6),
                    "grid_seconds": None, "grid_skipped": True,
                    "budget_low": str(report["windows"]["budget"]["remaining_low_frac"]),
                    "budget_high": str(report["windows"]["budget"]["remaining_high_frac"])})
    return out
