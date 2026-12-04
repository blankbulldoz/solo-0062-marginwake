"""把世界送到真实 HTTP 接口、跑独立参照与枚举，并汇总可判定结果。"""

import json
import time
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import diff, enumerate as enu, mutations, shrink, spec_oracle as ora
from .worlds import World

OUT_DIR = Path(__file__).resolve().parent / "out"


def visible_rows(world: World, revision: int | None) -> list[dict]:
    rev = len(world.batches) if revision is None else revision
    rows = []
    for batch in world.batches[:rev]:
        rows.extend(batch)
    return rows


@dataclass
class CheckRun:
    end: int
    revision: int
    api: dict
    oracle: dict
    findings: list = field(default_factory=list)
    traces: list = field(default_factory=list)
    contrast: dict | None = None


def run_world(client, world: World, *, hist_k: int = 6,
              write_clues: bool = True) -> dict:
    started = time.perf_counter()
    client.register(world.contract)
    for batch in world.batches:
        client.append(world.wid, batch)

    check_runs: list[CheckRun] = []
    all_findings = []

    for check in world.checks:
        rev = len(world.batches) if check.revision is None else check.revision
        rows = visible_rows(world, rev)
        api = client.assessment(world.wid, check.end, rev)
        oracle = ora.assess(world.contract, rows, check.end)
        findings = diff.compare_windows(api, oracle, world.wid, check.end)

        trace_runs = []
        acc_budget = ora.decompose_window(
            world.contract, ora.points_from_rows(rows), check.end,
            int(world.contract["policy"]["budget_window"]))
        for source in check.traces:
            tr = client.trace(world.wid, source, check.end, rev)
            tf = diff.compare_trace(tr, acc_budget, source)
            findings.extend(tf)
            trace_runs.append({"source": source, "api": tr, "findings": tf})

        contrast_payload = None
        if check.contrast:
            o, t = check.contrast
            contrast_payload = client.contrast(world.wid, check.end, o, t)

        cr = CheckRun(check.end, rev, api, oracle, findings, trace_runs,
                      contrast_payload)
        check_runs.append(cr)
        all_findings.extend(findings)

    primary = check_runs[0]
    rows0 = visible_rows(world, primary.revision)
    end0 = primary.end
    acc0 = ora.decompose_window(world.contract, ora.points_from_rows(rows0), end0,
                                int(world.contract["policy"]["budget_window"]))
    env_low = primary.oracle["windows"]["budget"]["remaining_low_frac"]
    env_high = primary.oracle["windows"]["budget"]["remaining_high_frac"]
    api_budget = primary.api["windows"]["budget"]
    # 是否属于「归属不确定性驱动的待核」由 diff.precision_flag 依据
    # api gate reasons 自行判定（budget_ambiguous / burn_unknown）。

    # ---- 具体事件位置世界：命名世界 + 种子抽样 ----
    named_results = {}
    hist_checked = 0
    hist_violations = 0
    precision_flags = []

    def evaluate_hist(name, hist, expect=None):
        nonlocal hist_checked, hist_violations
        we = ora.evaluate_histogram_world(world.contract, hist, end0)
        hf = diff.check_hist_world(env_low, env_high, api_budget, we,
                                   name, world.wid, end0)
        hard = [f for f in hf if f["severity"] == "hard"]
        hist_checked += 1
        hist_violations += len(hard)
        all_findings.extend(hf)
        pf = diff.precision_flag(primary.api["gate"], we, name,
                                 {"wid": world.wid, "end": end0,
                                  "window": "budget"},
                                 driver=world.pinned.get("driver"))
        if pf:
            precision_flags.append(pf)
            all_findings.append(pf)
        named_results[name] = {"eval": _jsonable_world(we),
                               "gate": we["gate"]["state"],
                               "expect_gate": expect}
        return we

    for nh in world.named_hists:
        evaluate_hist(nh.name, nh.hist, nh.expect_gate)

    seed = zlib.crc32(world.wid.encode("utf-8")) & 0xFFFF
    for name, hist in enu.sample_worlds(world.contract, rows0, end0,
                                         k=hist_k, seed=seed):
        evaluate_hist(name, hist)

    # ---- 精确归因网格（小世界）+ 角点归约验证 ----
    nodes = enu.grid_size(acc0)
    corner = enu.verify_corner_reduction(
        world.contract, rows0, end0,
        int(world.contract["policy"]["budget_window"]),
        budget_nodes=world.grid_budget)
    if corner.get("checked") and not corner.get("ok"):
        all_findings.append({
            "code": "CORNER_REDUCTION", "severity": "hard",
            "message": f"穷举网格极值与闭式角点不一致：{corner}",
            "locator": {"wid": world.wid, "end": end0, "window": "budget"},
            "detail": corner})

    pinned_results = evaluate_pinned(world, check_runs, named_results,
                                     nodes, corner, all_findings)

    hard_findings = [f for f in all_findings if f["severity"] == "hard"]
    pinned_ok = all(p["ok"] for p in pinned_results)
    ok = not hard_findings and pinned_ok

    clue_path = None
    if world.pinned.get("emit_precision_clue") or (
            world.wid == "lab-s1-split" and precision_flags):
        clue = shrink.clue_from_finding(
            kind="precision",
            title=f"{world.wid}：同组点存在可放行位置世界，接口稳健裁决待核",
            summary=world.pinned.get("driver", "边界差量归属包络跨越预算零点"),
            world_spec=shrink.world_spec_from_world(world),
            adapter={"kind": "live", "case": "s1-split"},
            findings=precision_flags or hard_findings,
            required_codes=["PRECISION_FALSE_REVIEW"],
            extra={"repro": "python3 -m verify_lab replay --case s1-split",
                   "precision_worlds": [p["locator"].get("world")
                                        for p in precision_flags]})
        clue_path = str(shrink.write_clue(clue))

    if hard_findings and write_clues:
        clue = shrink.clue_from_finding(
            kind="mismatch",
            title=f"{world.wid}：接口与独立参照存在硬差异",
            summary=hard_findings[0]["message"],
            world_spec=shrink.world_spec_from_world(world),
            adapter={"kind": "live"},
            findings=hard_findings,
            required_codes=sorted({f["code"] for f in hard_findings}))
        clue_path = str(shrink.write_clue(clue))

    return {
        "wid": world.wid, "title": world.title, "tags": world.tags,
        "ok": ok, "elapsed_seconds": round(time.perf_counter() - started, 3),
        "hard_findings": hard_findings,
        "info_findings": [f for f in all_findings if f["severity"] != "hard"],
        "pinned": pinned_results,
        "checks": [{"end": c.end, "revision": c.revision,
                    "api_gate": c.api.get("gate"), "oracle_gate": c.oracle.get("gate"),
                    "api_budget_status": c.api["windows"]["budget"]["status"],
                    "oracle_budget_status": c.oracle["windows"]["budget"]["status"],
                    "api_budget_range": [c.api["windows"]["budget"].get("remaining_low"),
                                         c.api["windows"]["budget"].get("remaining_high")],
                    "contrast": c.contrast}
                   for c in check_runs],
        "enumeration": {"grid_nodes": nodes, "corner": corner,
                        "hist_worlds_checked": hist_checked,
                        "hist_violations": hist_violations,
                        "precision_flags": [p["locator"].get("world")
                                            for p in precision_flags]},
        "named_worlds": named_results,
        "clue_path": clue_path,
    }


def _jsonable_world(we: dict) -> dict:
    def conv(v):
        if isinstance(v, ora.Fraction):
            return str(v)
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [conv(x) for x in v]
        return v
    return conv(we)


# ---------------------------------------------------------------------------
# 固定期望（把题目要求的三类样例钉死）
# ---------------------------------------------------------------------------

def _find_check(check_runs, revision, occurrence=0):
    matches = [c for c in check_runs if c.revision == revision]
    return matches[occurrence] if len(matches) > occurrence else (matches[0] if matches else None)


def evaluate_pinned(world: World, check_runs, named_results, nodes, corner,
                     all_findings) -> list[dict]:
    out = []

    def record(key, ok, expected=None, actual=None):
        out.append({"key": key, "ok": bool(ok), "expected": _safe(expected),
                    "actual": _safe(actual)})

    p = world.pinned
    primary = check_runs[0]
    bapi = primary.api["windows"]["budget"]
    bora = primary.oracle["windows"]["budget"]

    if "budget_range" in p:
        got = [bapi.get("remaining_low"), bapi.get("remaining_high")]
        record("budget_range", got == p["budget_range"], p["budget_range"], got)
    if "budget_frac" in p:
        num, den = p["budget_frac"]
        want = ora.Fraction(num, den)
        ok = bora["remaining_low_frac"] == want and bora["remaining_high_frac"] == want
        record("budget_frac", ok, [str(want), str(want)],
               [str(bora["remaining_low_frac"]), str(bora["remaining_high_frac"])])
    if "budget_status" in p:
        record("budget_status", bapi.get("status") == p["budget_status"],
               p["budget_status"], bapi.get("status"))
    if "burn" in p:
        record("burn", primary.api.get("burn") == p["burn"], p["burn"],
               primary.api.get("burn"))
    if "gate" in p:
        record("gate", primary.api.get("gate") == p["gate"], p["gate"],
               primary.api.get("gate"))
    if "budget_counts" in p:
        counts = bapi.get("counts", {})
        bad = {k: (p["budget_counts"][k], counts.get(k))
               for k in p["budget_counts"] if counts.get(k) != p["budget_counts"][k]}
        record("budget_counts", not bad, p["budget_counts"], counts)
    if "trace_segment" in p:
        want = p["trace_segment"]
        found = None
        for cr in check_runs:
            for tr in cr.traces:
                if tr["source"] != want["source"]:
                    continue
                for seg in tr["api"].get("segments", []):
                    if seg.get("span") == want["span"]:
                        found = seg
                        break
        checks = {k: (found or {}).get(k) == v
                  for k, v in want.items() if k not in ("source", "span")}
        record("trace_segment", found is not None and all(checks.values()),
               want, found)
    if "trace_kinds_include" in p:
        rows = []
        for cr in check_runs:
            for tr in cr.traces:
                rows.extend(tr["api"].get("segments", []))
        missing = []
        for want in p["trace_kinds_include"]:
            if not any(r.get("span") == want["span"] and r.get("kind") == want["kind"]
                       for r in rows):
                missing.append(want)
        record("trace_kinds_include", not missing, p["trace_kinds_include"],
               [{"span": r.get("span"), "kind": r.get("kind")} for r in rows])
    if "grid_nodes" in p:
        record("grid_nodes", nodes == p["grid_nodes"], p["grid_nodes"], nodes)
    if "reachable_allow" in p:
        bad = [name for name in p["reachable_allow"]
               if named_results.get(name, {}).get("gate") != "allow"]
        record("reachable_allow", not bad, p["reachable_allow"],
               {k: v["gate"] for k, v in named_results.items()})
    if p.get("rounding_trap"):
        codes = {f["code"] for f in all_findings}
        record("rounding_trap", "ROUNDING_TRAP" in codes, "ROUNDING_TRAP 旗标",
               sorted(codes))

    # S3 水位/补采专用钉点
    if "rev1_budget_status" in p:
        c1 = _find_check(check_runs, 1, 0)
        got = c1.api["windows"]["budget"]["status"] if c1 else None
        record("rev1_budget_status", got == p["rev1_budget_status"],
               p["rev1_budget_status"], got)
    if "rev1_east_missing" in p:
        c1 = _find_check(check_runs, 1, 0)
        got = (c1.api["windows"]["budget"]["sources"].get("east", {})
               .get("missing") if c1 else None)
        record("rev1_east_missing", got == p["rev1_east_missing"],
               p["rev1_east_missing"], got)
    if "rev1_gate" in p:
        c1 = _find_check(check_runs, 1, 0)
        got = c1.api.get("gate") if c1 else None
        record("rev1_gate", got == p["rev1_gate"], p["rev1_gate"], got)
    if "rev1_after_backfill_gate" in p:
        c1b = _find_check(check_runs, 1, 1)
        got = c1b.api.get("gate") if c1b else None
        record("rev1_after_backfill_gate", got == p["rev1_after_backfill_gate"],
               p["rev1_after_backfill_gate"], got)
    if "rev2_budget_status" in p:
        c2 = _find_check(check_runs, 2, 0)
        got = c2.api["windows"]["budget"]["status"] if c2 else None
        record("rev2_budget_status", got == p["rev2_budget_status"],
               p["rev2_budget_status"], got)
    if "rev2_range" in p:
        c2 = _find_check(check_runs, 2, 0)
        got = [c2.api["windows"]["budget"].get("remaining_low"),
               c2.api["windows"]["budget"].get("remaining_high")] if c2 else None
        record("rev2_range", got == p["rev2_range"], p["rev2_range"], got)
    if "rev2_covered_required" in p:
        c2 = _find_check(check_runs, 2, 0)
        got = ([c2.api["windows"]["budget"]["covered_minutes"],
                c2.api["windows"]["budget"]["required_minutes"]] if c2 else None)
        want = p["rev2_covered_required"]  # [covered, required]
        record("rev2_covered_required", got == want, want, got)
    if "rev2_gate" in p:
        c2 = _find_check(check_runs, 2, 0)
        got = c2.api.get("gate") if c2 else None
        record("rev2_gate", got == p["rev2_gate"], p["rev2_gate"], got)
    if "contrast_gained_east" in p:
        c2 = _find_check(check_runs, 2, 0)
        got = None
        if c2 and c2.contrast:
            got = c2.contrast["coverage_changes"]["east"]["gained"]
        record("contrast_gained_east", got == p["contrast_gained_east"],
               p["contrast_gained_east"], got)
    return out


def _safe(value):
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        return str(value)


# ---------------------------------------------------------------------------
# 变异自检（证明对照器能发现窄界与异常放宽，并产出缩小线索）
# ---------------------------------------------------------------------------

def _widen_flip_spec() -> dict:
    """构造「正确包络恒正可放行、双倍边界计数后翻成待核」的世界规格。

    几何：[0,60) 预算窗；源 w 名册 [0,120]；豁免 [25,35) 切开边界段
    [10,50)（Δgood=0, Δbad=6）；[0,10) 有 1000 好的精确核心段；
    [50,60) 有 100 好的精确尾段（让短窗燃烧明确 under → 清除）。
    正确预算下界 = 0.01*(1100+6)-6 = 5.06 > 0 → allow；
    边界量被重复一次后下界 = 0.01*(1100+12)-12 = -0.88 → ambiguous → review。
    """
    from .worlds import contract as make_contract, row
    pol = {"slo_ppm": 990_000, "budget_window": 60, "short_window": 10,
           "long_window": 30, "min_requests": 1, "burn_milli": 2000,
           "max_gap": 40}
    c = make_contract("lab-mut-widenflip", [("w", [[0, 120]])],
                      exemptions=[("ex-w", "w", [25, 35])], pol=pol,
                      title="变异用：放宽翻转")
    samples = [
        row("w", 0, "e1", 0, 0),
        row("w", 10, "e1", 1000, 0),     # 精确核心：Δgood=1000
        row("w", 50, "e1", 1006, 6),     # 边界段 [10,50)：Δgood=0, Δbad=6
        row("w", 60, "e1", 1106, 6),     # 精确尾段 [50,60)：Δgood=100
    ]
    return {"wid": "lab-mut-widenflip", "contract": c, "samples": samples, "end": 60}


def run_mutation_selftest() -> dict:
    from .worlds import s1_split_world
    s1 = s1_split_world()
    s1_spec = shrink.world_spec_from_world(s1)

    cases = [
        {"key": "narrow-drop", "mode": "narrow-drop", "spec": s1_spec,
         "required": ["RANGE_MISMATCH"],
         "title": "变异自检：漏掉最大边界差量（界偏窄）被捕获并缩小"},
        {"key": "widen-double", "mode": "widen-double", "spec": s1_spec,
         "required": ["RANGE_MISMATCH"],
         "title": "变异自检：边界差量重复计数（范围放宽）被捕获"},
        {"key": "widen-flip", "mode": "widen-double", "spec": _widen_flip_spec(),
         "required": ["RANGE_MISMATCH", "BUDGET_STATUS_MISMATCH", "GATE_MISMATCH"],
         "title": "变异自检：异常放宽把可放行窗口翻成待核，裁决差异被捕获"},
    ]
    report = {"modes": {}}
    clue_paths = []

    for case in cases:
        mode = case["mode"]
        spec = case["spec"]
        required = case["required"]
        fault = mutations.mutation_fault_fn(mode)
        findings = fault(spec)
        codes = sorted({f["code"] for f in findings})
        detected = set(required) <= set(codes)

        minimized = shrink.minimize(spec, fault, set(required))
        m_codes = sorted({f["code"] for f in minimized["findings"]})

        clue = shrink.clue_from_finding(
            kind=f"mutation-{case['key']}",
            title=case["title"],
            summary=("模拟接口漏掉最大边界差量，真实位置世界会超出窄界"
                     if mode == "narrow-drop"
                     else "模拟边界差量被重复计数，范围异常放宽并可能翻转裁决"),
            world_spec=minimized["spec"],
            adapter={"kind": "mutation", "mode": mode},
            findings=minimized["findings"] or findings,
            required_codes=required,
            extra={"minimization_steps": minimized["steps"],
                   "detected_codes": codes, "minimized_codes": m_codes,
                   "minimized_samples": len(minimized["spec"]["samples"])})
        path = shrink.write_clue(clue)
        clue_paths.append(str(path))

        replay = mutations.replay_mutation_clue(clue)
        report["modes"][case["key"]] = {
            "detected": detected, "codes": codes,
            "minimization_steps": minimized["steps"],
            "minimized_sample_count": len(minimized["spec"]["samples"]),
            "clue": str(path), "replay_reproduced": replay["reproduced"]}
    report["ok"] = all(m["detected"] and m["replay_reproduced"]
                       for m in report["modes"].values())
    report["clue_paths"] = clue_paths
    return report


def write_json_report(name: str, payload: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                               sort_keys=True, default=str), encoding="utf-8")
    return path
