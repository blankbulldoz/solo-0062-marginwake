"""请求世界构造：契约 + 名册 + 豁免 + 累计点。

三类必须可复演的样例在这里以固定参数落地：

* ``s1-split``      —— 同一段差量被一条维护豁免切成两块应参与区间；
* ``s2-zero-*``     —— 预算余量精确落在零附近（含四位显示把 1e-6 显示成 0.0
                       但精确裁决仍放行的舍入陷阱）；
* ``s3-backfill``   —— 石桥样例原水位 [25,40) 缺口在补采两条晚到点后消失。

另有边界世界与带种子的扩大覆盖家族（``generated_family``）。
"""

import json
import random
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = REPO_ROOT / "examples"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class Check:
    end: int
    revision: int | None = None
    traces: list[str] = field(default_factory=list)
    contrast: tuple[int, int] | None = None  # (origin, target)


@dataclass
class NamedHist:
    """一种具体事件发生位置（逐分钟好/坏事件数），与累计点相容。"""
    name: str
    hist: dict
    expect_gate: str | None = None


@dataclass
class World:
    wid: str
    title: str
    contract: dict
    batches: list[list[dict]]
    checks: list[Check]
    tags: list[str] = field(default_factory=list)
    named_hists: list[NamedHist] = field(default_factory=list)
    pinned: dict = field(default_factory=dict)
    grid_budget: int = 200_000


# ---------------------------------------------------------------------------
# 构造辅助
# ---------------------------------------------------------------------------

def policy(slo_ppm=990_000, budget_window=60, short_window=10, long_window=30,
           min_requests=100, burn_milli=2000, max_gap=10) -> dict:
    return {"slo_ppm": slo_ppm, "budget_window": budget_window,
            "short_window": short_window, "long_window": long_window,
            "min_requests": min_requests, "burn_milli": burn_milli,
            "max_gap": max_gap}


def contract(wid: str, sources, exemptions=(), pol=None, title=None) -> dict:
    """sources: [(id, [[start,end], ...]), ...]；exemptions: [(id, source, [s,e])]."""
    return {
        "id": wid,
        "title": title or wid,
        "policy": pol or policy(),
        "sources": [{"id": sid, "label": sid,
                     "roster": [list(span) for span in roster]}
                    for sid, roster in sources],
        "exemptions": [{"id": eid, "source": sid, "span": list(span),
                        "reason": "核对实验室豁免"}
                       for eid, sid, span in exemptions],
    }


def row(source, tick, epoch, total, bad) -> dict:
    return {"source": source, "tick": tick, "epoch": epoch,
            "total": int(total), "bad": int(bad)}


def series_rows(source, ticks, seg_deltas, epoch="e1", start_total=0, start_bad=0):
    """按刻度与每段 (Δtotal, Δbad) 生成单调累计样本。

    ticks 长度 = seg_deltas 长度 + 1；首点累计为 start_*。
    """
    rows = [row(source, ticks[0], epoch, start_total, start_bad)]
    total, bad = start_total, start_bad
    for tick, (dt_total, dt_bad) in zip(ticks[1:], seg_deltas):
        total += dt_total
        bad += dt_bad
        rows.append(row(source, tick, epoch, total, bad))
    return rows


def load_example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 样例 1：一段差量被豁免切成两块
# ---------------------------------------------------------------------------

def s1_split_world() -> World:
    wid = "lab-s1-split"
    pol = policy(slo_ppm=990_000, budget_window=60, short_window=10,
                 long_window=30, min_requests=1, burn_milli=2000, max_gap=40)
    c = contract(wid, [("s", [[0, 120]])],
                 exemptions=[("ex-split", "s", [25, 35])], pol=pol,
                 title="S1 一段差量被豁免切成两块")
    # 唯一的大差量 [10,50)：Δtotal=1000, Δbad=40（Δgood=960）。
    # 豁免 [25,35) 把它在预算窗 [0,60) 内的应参与交集切成 [10,25) 与 [35,50)。
    samples = [
        row("s", 0, "e1", 0, 0),
        row("s", 10, "e1", 0, 0),          # [0,10) 零差量，完全归属
        row("s", 50, "e1", 1000, 40),      # [10,50) 被切两块的边界差量
        row("s", 60, "e1", 1600, 40),      # [50,60) 完全归属：Δgood=600, Δbad=0
    ]

    # 同一组累计点对应的几种事件发生位置（逐分钟直方图）。
    def hist(pieces):
        h = {}
        for minute, g, b in pieces:
            key = ("s", minute)
            old = h.get(key, (0, 0))
            h[key] = (old[0] + g, old[1] + b)
        return h

    named = [
        NamedHist("s1-worst-corner",
                  hist([(27, 0, 960), (12, 0, 40), (55, 600, 0)]),
                  expect_gate="hold"),
        # 960 好事件落在豁免分钟 27；40 坏事件落在参与块 A 分钟 12；
        # 尾部 600 好落在 [50,60)。预算余量取到下界 -33.6。
        NamedHist("s1-best-corner",
                  hist([(40, 960, 0), (27, 0, 40), (55, 600, 0)]),
                  expect_gate="allow"),
        # 大差量的全部事件都发生在维护豁免带 [25,35) 内：同一组点下
        # 真实预算余量 +6，三窗燃烧均清除 → 这个具体世界本可放行。
        NamedHist("s1-all-in-exempt",
                  hist([(27, 960, 0), (28, 0, 40), (55, 600, 0)]),
                  expect_gate="allow"),
        NamedHist("s1-mixed-zone",
                  hist([(15, 480, 20), (42, 480, 20), (55, 600, 0)]),
                  expect_gate="hold"),
    ]
    pinned = {
        "budget_counts": {"exact_good": 600, "exact_bad": 0,
                          "boundary_good": 960, "boundary_bad": 40,
                          "total_min": 600, "total_max": 1600},
        "budget_range": [-33.6, 15.6],
        "budget_status": "ambiguous",
        "burn": "clear",
        "gate": {"state": "review", "reasons": ["budget_ambiguous"]},
        "trace_segment": {"source": "s", "span": [10, 50], "kind": "boundary",
                          "eligible": [[10, 25], [35, 50]],
                          "good": 960, "bad": 40},
        "grid_nodes": 961 * 41,
        "reachable_allow": ["s1-best-corner", "s1-all-in-exempt"],
        "driver": "s@[10,50) boundary 被豁免 [25,35) 切为 "
                  "[10,25)+[35,50)；下界角点 (ag=0,ab=40) 把余量压到 -33.6",
    }
    return World(wid, c["title"], c, [samples], [Check(60, 1, traces=["s"])],
                 tags=["required", "split-exemption", "false-review"],
                 named_hists=named, pinned=pinned)


# ---------------------------------------------------------------------------
# 样例 2：预算刚好落在零附近
# ---------------------------------------------------------------------------

def _zero_scaffold(wid, title, close_total, close_bad, slo_ppm, burn_milli,
                   pinned):
    pol = policy(slo_ppm=slo_ppm, budget_window=20, short_window=5,
                 long_window=10, min_requests=1, burn_milli=burn_milli,
                 max_gap=5)
    c = contract(wid, [("z", [[0, 100]])], pol=pol, title=title)
    samples = [
        row("z", 0, "e1", 0, 0),
        row("z", 5, "e1", 250_000 if slo_ppm == 999_999 else 25, 0),
        row("z", 10, "e1", 500_000 if slo_ppm == 999_999 else 50, 0),
        row("z", 15, "e1", 750_000 if slo_ppm == 999_999 else 75, 0),
        row("z", 20, "e1", close_total, close_bad),
    ]
    return World(wid, title, c, [samples], [Check(20, 1)],
                 tags=["required", "zero-near", "rounding"], pinned=pinned)


def s2_worlds() -> list[World]:
    exact = _zero_scaffold(
        "lab-s2-zero", "S2a 余量精确为零（等于零即耗尽）",
        100, 1, 990_000, 2000,
        {"budget_range": [0.0, 0.0], "budget_status": "exhausted",
         "burn": "active",
         "gate": {"state": "hold",
                  "reasons": ["budget_exhausted", "burn_active"]},
         "budget_frac": [0, 1]})
    plus = _zero_scaffold(
        "lab-s2-plus1", "S2b  closing 计数 +1：余量 +0.01 放行",
        101, 1, 990_000, 2000,
        {"budget_range": [0.01, 0.01], "budget_status": "positive",
         "burn": "clear",
         "gate": {"state": "allow", "reasons": []},
         "budget_frac": [1, 100]})
    minus = _zero_scaffold(
        "lab-s2-minus1", "S2c closing 计数 -1：余量 -0.01 退回",
        99, 1, 990_000, 2000,
        {"budget_range": [-0.01, -0.01], "budget_status": "exhausted",
         "burn": "active",
         "gate": {"state": "hold",
                  "reasons": ["budget_exhausted", "burn_active"]},
         "budget_frac": [-1, 100]})
    trap = _zero_scaffold(
        "lab-s2-round", "S2d 余量 1e-6：四位显示 0.0 但精确裁决放行",
        1_000_001, 1, 999_999, 100_000,
        {"budget_range": [0.0, 0.0], "budget_status": "positive",
         "burn": "clear",
         "gate": {"state": "allow", "reasons": []},
         "budget_frac": [1, 1_000_000], "rounding_trap": True})
    for w in (exact, plus, minus, trap):
        w.tags = ["required", "zero-near"]
    return [exact, plus, minus, trap]


# ---------------------------------------------------------------------------
# 样例 3：原水位缺口在补采后消失（直接复用 examples/ 真实样例）
# ---------------------------------------------------------------------------

def s3_backfill_world() -> World:
    c = load_example("stonebridge")
    base = load_example("base-readings")["samples"]
    late = load_example("late-readings")["samples"]
    return World(
        "stonebridge", "S3 石桥补采：东岸 [25,40) 缺口补齐后放行",
        c, [base, late],
        checks=[
            Check(60, revision=1, traces=["east"]),
            Check(60, revision=2, traces=["east", "west"], contrast=(1, 2)),
            Check(60, revision=1),  # 补采后旧水位仍按原水位复算
        ],
        tags=["required", "backfill", "watermark", "real-examples"],
        pinned={
            "rev1_budget_status": "missing",
            "rev1_east_missing": [[25, 40]],
            "rev1_gate": {"state": "review", "reasons": ["budget_missing"]},
            "rev2_budget_status": "positive",
            "rev2_range": [35.0, 35.0],
            "rev2_covered_required": [115, 115],
            "rev2_gate": {"state": "allow", "reasons": []},
            "contrast_gained_east": [[25, 40]],
            "rev1_after_backfill_gate": {"state": "review",
                                        "reasons": ["budget_missing"]},
        })


# ---------------------------------------------------------------------------
# 边界世界
# ---------------------------------------------------------------------------

def edge_worlds() -> list[World]:
    worlds = []

    # E1 豁免把应参与分钟减到零
    pol0 = policy(budget_window=30, short_window=5, long_window=10,
                  min_requests=1, burn_milli=2000, max_gap=10)
    c0 = contract("lab-edge-zero", [("q", [[0, 60]])],
                  exemptions=[("ex-all", "q", [0, 60])], pol=pol0,
                  title="E1 全部参与分钟被豁免")
    worlds.append(World("lab-edge-zero", c0["title"], c0,
                        [[row("q", 0, "e1", 0, 0),
                          row("q", 15, "e1", 150, 3),
                          row("q", 30, "e1", 300, 6)]],
                        [Check(30, 1)], tags=["edge", "required-zero"],
                        pinned={"budget_status": "outside", "burn": "unknown",
                                "gate": {"state": "review",
                                         "reasons": ["budget_outside",
                                                     "burn_unknown"]}}))

    # E2 两条重叠豁免合并，一段差量被切成两块
    pol2 = policy(budget_window=60, short_window=10, long_window=30,
                  min_requests=1, burn_milli=2000, max_gap=40)
    c2 = contract("lab-edge-overlap", [("o", [[0, 120]])],
                  exemptions=[("e1", "o", [20, 35]), ("e2", "o", [30, 45])],
                  pol=pol2, title="E2 重叠豁免并集切分")
    rows2 = [row("o", 0, "e1", 300, 3),
             row("o", 15, "e1", 300, 3),     # [0,15) 零差量
             row("o", 50, "e1", 1300, 23),   # [15,50) 跨合并豁免 [20,45)
             row("o", 60, "e1", 1600, 23)]   # [50,60) 完全归属
    worlds.append(World("lab-edge-overlap", c2["title"], c2, [rows2],
                        [Check(60, 1, traces=["o"])],
                        tags=["edge", "overlap-exemption", "split"],
                        pinned={"trace_segment": {
                            "source": "o", "span": [15, 50], "kind": "boundary",
                            "eligible": [[15, 20], [45, 50]],
                            "good": 980, "bad": 20}}))

    # E3 进程代次断点留在窗内
    pol3 = policy(budget_window=60, short_window=5, long_window=10,
                  min_requests=1, burn_milli=2000, max_gap=10)
    c3 = contract("lab-edge-epoch", [("p", [[0, 120]])], pol=pol3,
                  title="E3 窗内跨进程代次")
    rows3 = [row("p", 0, "e-a", 0, 0),
             row("p", 10, "e-a", 100, 2),
             row("p", 20, "e-a", 200, 4),
             row("p", 30, "e-b", 10, 0),
             row("p", 40, "e-b", 20, 0),
             row("p", 50, "e-b", 30, 1),
             row("p", 60, "e-b", 40, 1)]
    worlds.append(World("lab-edge-epoch", c3["title"], c3, [rows3],
                        [Check(60, 1, traces=["p"])],
                        tags=["edge", "epoch"],
                        pinned={"budget_status": "missing",
                                "gate": {"state": "review",
                                         "reasons": ["budget_missing"]},
                                "trace_kinds_include": [{"span": [20, 30],
                                                         "kind": "epoch"}]}))

    # E4 跨最大间隔缺口
    pol4 = policy(budget_window=60, short_window=10, long_window=30,
                  min_requests=1, burn_milli=2000, max_gap=10)
    c4 = contract("lab-edge-gap", [("g", [[0, 120]])], pol=pol4,
                  title="E4 超过最大可信间隔")
    rows4 = [row("g", 0, "e1", 0, 0),
             row("g", 10, "e1", 100, 2),
             row("g", 25, "e1", 250, 5),   # [10,25) 长度 15 > 10
             row("g", 30, "e1", 300, 6),
             row("g", 60, "e1", 600, 12)]
    worlds.append(World("lab-edge-gap", c4["title"], c4, [rows4],
                        [Check(60, 1, traces=["g"])],
                        tags=["edge", "gap"],
                        pinned={"budget_status": "missing",
                                "trace_kinds_include": [{"span": [10, 25],
                                                         "kind": "gap"}]}))

    # E5 全零空闲
    pol5 = policy(min_requests=10)
    c5 = contract("lab-edge-idle", [("i", [[0, 120]])], pol=pol5,
                  title="E5 零请求空闲")
    rows5 = [row("i", t, "e1", 0, 0) for t in (0, 10, 20, 30, 40, 50, 60)]
    worlds.append(World("lab-edge-idle", c5["title"], c5, [rows5],
                        [Check(60, 1)], tags=["edge", "idle"],
                        pinned={"budget_status": "idle"}))
    return worlds


# ---------------------------------------------------------------------------
# 扩大覆盖家族（带种子，可复现）
# ---------------------------------------------------------------------------

def _rng_policy(rng: random.Random) -> dict:
    b = rng.choice([20, 30, 60])
    s = rng.choice([x for x in (4, 5, 8, 10) if x < b])
    l = rng.choice([x for x in (8, 10, 15, 30) if s < x <= b])
    return policy(
        slo_ppm=rng.choice([990_000, 999_000, 999_900, 999_999]),
        budget_window=b, short_window=s, long_window=l,
        min_requests=rng.choice([1, 1, 10, 100]),
        burn_milli=rng.choice([200, 500, 1000, 2000, 100_000]),
        max_gap=rng.choice([5, 10, 15, 20, 40]))


def _counts(rng, scale=40):
    dt_total = rng.choice([0, 0, 1, 2, 3, 5, 8, scale, scale * 2])
    dt_bad = rng.randint(0, min(dt_total, rng.choice([0, 0, 1, 2, 5])))
    return dt_total, dt_bad


def generated_family(n: int = 48, seed: int = 20261204) -> list[World]:
    rng = random.Random(seed)
    templates = ["aligned", "shift-edge", "split-exemption", "cover-segment",
                 "overlap-exempt", "two-source", "near-zero", "epoch",
                 "wide-gap", "zero-required"]
    worlds: list[World] = []
    for i in range(n):
        wid = f"labg{i:03d}"
        tpl = templates[i % len(templates)]
        pol = _rng_policy(rng)
        b = pol["budget_window"]
        step = rng.choice([5, 10])
        end = b + rng.choice([0, 0, 1, 2, 3, 5])
        # 刻度覆盖到 end 之后一段，制造右边界跨界差量
        ticks = list(range(0, end + step + 1, step))
        if ticks[-1] < end + step:
            ticks.append(min(end + step, b + 80))
        ticks = sorted(set(ticks))[:9]

        sources = [("a", [[0, b + 120]])]
        exemptions = []
        rows = []

        if tpl == "two-source":
            sources.append(("b", [[0, b + 120]]))

        def gen_series(sid: str, tick_list, large=False):
            seg = []
            for _ in range(len(tick_list) - 1):
                seg.append(_counts(rng, scale=120 if large else 24))
            rows.extend(series_rows(sid, tick_list, seg,
                                    epoch=rng.choice(["e1", "e1"])))

        gen_series("a", ticks)
        if tpl == "two-source":
            gen_series("b", ticks)

        if tpl == "split-exemption":
            # 让豁免落在某条差量中段，切出两块
            mid = ticks[min(2, len(ticks) - 2)]
            span = [mid + step // 2, mid + step + step // 2]
            if span[1] <= end:
                exemptions.append((f"ex-{i}", "a", span))
        elif tpl == "cover-segment":
            # 豁免完整覆盖一条差量
            k = rng.randint(1, max(1, len(ticks) - 2))
            exemptions.append((f"ex-{i}", "a", [ticks[k], ticks[k + 1]]))
        elif tpl == "overlap-exempt":
            k = rng.randint(1, max(1, len(ticks) - 3))
            t0, t1 = ticks[k], ticks[k + 1]
            exemptions.append((f"ex-{i}a", "a", [t0 + 1, t1 + 2]))
            exemptions.append((f"ex-{i}b", "a", [t0 + 3, t1 + 4]))
        elif tpl == "zero-required":
            exemptions.append((f"ex-{i}", "a", [0, end]))
        elif tpl == "epoch":
            # 把中间一条差量改成跨代
            rows = [r for r in rows if r["source"] == "a"]
            k = min(2, len(ticks) - 2)
            for r in rows:
                if r["tick"] >= ticks[k + 1]:
                    r["epoch"] = "e-b"
                    r["total"] = max(r["total"] - 10_000, 0)
                    r["bad"] = 0
            # 重新保证 e-b 段单调：直接重建该源
            rows = [r for r in rows if r["source"] != "a"]
            ep_rows = [row("a", ticks[0], "e-a", 0, 0)]
            tot = bad = 0
            for j, tk in enumerate(ticks[1:], start=1):
                dt, db = _counts(rng, 24)
                if j == k + 1:
                    ep_rows.append(row("a", tk, "e-b", 0, 0))
                    tot = bad = 0
                    continue
                tot += dt
                bad += min(db, dt)
                ep_rows.append(row("a", tk, "e-a" if j <= k else "e-b", tot, bad))
            rows.extend(ep_rows)
        elif tpl == "wide-gap":
            # 拉大一个刻度间隔
            if len(ticks) >= 4:
                rows = [r for r in rows if r["source"] != "a"]
                gap_ticks = ticks[:3] + [ticks[2] + pol["max_gap"] + 2] + ticks[3:]
                gap_ticks = sorted(set(gap_ticks))
                seg = [_counts(rng, 24) for _ in range(len(gap_ticks) - 1)]
                rows.extend(series_rows("a", gap_ticks, seg))

        c = contract(wid, sources, exemptions, pol=pol,
                     title=f"家族 {i:03d} / {tpl}")
        traces = ["a"] + (["b"] if tpl == "two-source" else [])
        worlds.append(World(wid, c["title"], c, [rows],
                            [Check(end, 1, traces=traces)],
                            tags=["generated", tpl]))
    return worlds


# ---------------------------------------------------------------------------
# 汇总入口
# ---------------------------------------------------------------------------

def headline_worlds() -> list[World]:
    return [s1_split_world(), *s2_worlds(), s3_backfill_world()]


def all_fixed_worlds() -> list[World]:
    return [*headline_worlds(), *edge_worlds()]


def scale_world(n_sources: int = 4, points_per_source: int = 501,
                seed: int = 7) -> World:
    """较大但仍在生产限制内的世界（每批 ≤2048 点、每工作区 ≤24000 点）。

    用于验证日常快速办法在线性规模下的表现：4 源 × 501 点 ≈ 2004 点，
    刻度 5 分钟、预算窗 600 分钟，窗内每源约 120 条差量，含边缘跨界与
    若干豁免切分。点按 (source,tick) 排序后切成多个导入批次。
    """
    rng = random.Random(seed)
    wid = "lab-scale"
    pol = policy(slo_ppm=999_900, budget_window=600, short_window=60,
                 long_window=180, min_requests=100, burn_milli=2000,
                 max_gap=10)
    source_ids = [f"src{j}" for j in range(n_sources)]
    sources = [(sid, [[0, 20_000]]) for sid in source_ids]
    exemptions = []
    all_rows = []
    last_tick = (points_per_source - 1) * 5
    end = last_tick // 2 + 3  # 让结束窗右缘落在点序列中部附近，制造跨界
    end = max(end, pol["budget_window"] + 3)
    for j, sid in enumerate(source_ids):
        ticks = [t * 5 for t in range(points_per_source)]
        rows = [row(sid, ticks[0], "e1", 0, 0)]
        total = bad = 0
        for k in range(len(ticks) - 1):
            dt_total = rng.choice([20, 40, 60, 100, 150])
            dt_bad = rng.choice([0, 0, 1, 2, 4])
            total += dt_total
            bad += min(dt_bad, total)
            rows.append(row(sid, ticks[k + 1], "e1", total, bad))
        all_rows.extend(rows)
        # 每条源在预算窗内放两条豁免，切开部分差量
        for e, center in enumerate((end - 400 + 13 * j, end - 200 - 7 * j)):
            exemptions.append((f"ex-{j}-{e}", sid,
                               [center, center + rng.choice([10, 15, 20])]))
    all_rows.sort(key=lambda r: (r["source"], r["tick"]))
    # 按 1024 点切批（低于单批 2048 上限）
    batches = [all_rows[i:i + 1024] for i in range(0, len(all_rows), 1024)]
    c = contract(wid, sources, exemptions=exemptions, pol=pol,
                 title=f"规模世界 {n_sources} 源 × {points_per_source} 点")
    return World(wid, c["title"], c, batches,
                 [Check(end, revision=len(batches), traces=source_ids)],
                 tags=["scale", "daily"])
