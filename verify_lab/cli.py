"""verify_lab 命令行入口。

子命令：
  scenarios   运行三类必复演样例（S1 切两块 / S2 零附近 / S3 补采消缺口）
  campaign    在带种子的扩大世界家族上做 HTTP 接口 vs 独立参照全量对照
  exact       小世界归因网格穷举 + 角点归约验证 + 枚举规模增长表/计时
  daily       日常值守一条龙：scenarios + campaign + exact 锚点 + 变异自检
  replay      按线索文件或样例名缩小复现一条差错定位线索
"""

import argparse
import json
import sys
from pathlib import Path

from . import enumerate as enu
from . import mutations, runner, shrink, worlds
from .api_client import live_server


def _print_line(char="-", n=72):
    print(char * n)


def _print_world_result(result: dict, verbose=True):
    mark = "PASS" if result["ok"] else "FAIL"
    print(f"[{mark}] {result['wid']:<18} {result['title']}")
    for p in result["pinned"]:
        if p["ok"]:
            continue
        print(f"    ✗ 钉点 {p['key']}: 期望 {p['expected']!r} 实际 {p['actual']!r}")
    for f in result["hard_findings"]:
        print(f"    ✗ {f['code']}: {f['message']}")
        if verbose:
            print(f"        locator={json.dumps(f['locator'], ensure_ascii=False)}")
    for f in result["info_findings"]:
        if f["code"] in ("PRECISION_FALSE_REVIEW", "ROUNDING_TRAP"):
            print(f"    · {f['code']}: {f['message']}")
    enum = result["enumeration"]
    corner = enum["corner"]
    corner_txt = ("角点归约OK" if corner.get("ok")
                  else (f"网格{corner.get('nodes')}节点" if not corner.get("checked")
                        else "角点归约失败"))
    print(f"    枚举：grid_nodes={enum['grid_nodes']} {corner_txt}；"
          f"位置世界 {enum['hist_worlds_checked']} 个，越界 {enum['hist_violations']}，"
          f"可放行位置 {enum['precision_flags'] or '无'}")
    if result.get("clue_path"):
        print(f"    线索文件：{result['clue_path']}")


def _aggregate(results) -> dict:
    hard = [f for r in results for f in r["hard_findings"]]
    pinned_total = sum(len(r["pinned"]) for r in results)
    pinned_failed = sum(1 for r in results for p in r["pinned"] if not p["ok"])
    precision = sum(len(r["enumeration"]["precision_flags"]) for r in results)
    hist_checked = sum(r["enumeration"]["hist_worlds_checked"] for r in results)
    hist_violations = sum(r["enumeration"]["hist_violations"] for r in results)
    corner_checked = [r["enumeration"]["corner"] for r in results
                      if r["enumeration"]["corner"].get("checked")]
    corner_bad = [c for c in corner_checked if not c.get("ok")]
    return {"worlds": len(results), "passed_worlds": sum(1 for r in results if r["ok"]),
            "hard_findings": len(hard), "hard_codes": sorted({f["code"] for f in hard}),
            "pinned_total": pinned_total, "pinned_failed": pinned_failed,
            "hist_worlds_checked": hist_checked, "hist_violations": hist_violations,
            "precision_flags": precision,
            "corner_grids_checked": len(corner_checked),
            "corner_reduction_failures": len(corner_bad)}


def cmd_scenarios(args) -> int:
    selected = worlds.headline_worlds()
    if args.only:
        wanted = set(args.only.split(","))
        selected = [w for w in selected if w.wid in wanted
                    or any(t in wanted for t in w.tags)]
    print("== 必复演样例：S1 豁免切两块 / S2 零附近 / S3 补采消缺口 ==")
    with live_server() as client:
        results = [runner.run_world(client, w, hist_k=args.hist_k) for w in selected]
    for r in results:
        _print_world_result(r)
    summary = _aggregate(results)
    runner.write_json_report("scenarios.json", {"summary": summary, "results": results})
    _print_line()
    print(f"样例世界 {summary['passed_worlds']}/{summary['worlds']} 通过；"
          f"钉点 {summary['pinned_total'] - summary['pinned_failed']}/{summary['pinned_total']}；"
          f"硬差异 {summary['hard_findings']}；位置世界越界 {summary['hist_violations']}")
    print("报告：verify_lab/out/scenarios.json")
    return 0 if summary["hard_findings"] == 0 and summary["pinned_failed"] == 0 else 1


def cmd_campaign(args) -> int:
    print(f"== 扩大覆盖家族：{args.worlds} 个生成世界（seed={args.seed}）+ "
          f"{len(worlds.edge_worlds())} 个边界世界 ==")
    family = worlds.generated_family(args.worlds, args.seed)
    edge = worlds.edge_worlds() if args.edges else []
    all_worlds = family + edge
    with live_server() as client:
        results = []
        for i, w in enumerate(all_worlds, 1):
            r = runner.run_world(client, w, hist_k=args.hist_k)
            results.append(r)
            if not r["ok"] or args.verbose:
                _print_world_result(r, verbose=not r["ok"])
            if i % 10 == 0:
                print(f"  ...已核对 {i}/{len(all_worlds)}")
    summary = _aggregate(results)
    runner.write_json_report("campaign.json",
                             {"seed": args.seed, "summary": summary, "results": results})
    _print_line()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("报告：verify_lab/out/campaign.json")
    return 0 if summary["hard_findings"] == 0 and summary["pinned_failed"] == 0 \
        and summary["corner_reduction_failures"] == 0 and summary["hist_violations"] == 0 else 1


def cmd_exact(args) -> int:
    print("== 精确对照：小世界归因网格穷举 + 角点归约证明 + 规模增长 ==")
    anchor_specs = []
    s1 = worlds.s1_split_world()
    anchor_specs.append(("S1-budget", s1.contract, s1.batches[0], s1.checks[0].end,
                         s1.contract["policy"]["budget_window"], 200_000))
    for w in worlds.s2_worlds():
        anchor_specs.append((w.wid, w.contract, w.batches[0], w.checks[0].end,
                            w.contract["policy"]["budget_window"], 200_000))
    for w in worlds.edge_worlds()[:3]:
        anchor_specs.append((w.wid, w.contract, w.batches[0], w.checks[0].end,
                             w.contract["policy"]["budget_window"], 200_000))

    anchors = []
    all_ok = True
    for name, c, rows, end, length, budget in anchor_specs:
        res = enu.verify_corner_reduction(c, rows, end, length, budget)
        res["case"] = name
        anchors.append(res)
        status = "穷举OK" if res.get("ok") else ("跳过(网格过大)" if not res.get("checked") else "失败")
        if res.get("checked") and not res.get("ok"):
            all_ok = False
        print(f"  {name:<16} nodes={res.get('nodes'):<8} {status} "
              f"closed=[{res.get('closed_low')}, {res.get('closed_high')}]")

    table = enu.growth_table()
    print("\n归因网格节点增长（每条边界段 Δgood=Δbad=c，k 条同规格段）：")
    for row in table:
        cells = "  ".join(
            f"c={c}:{row[f'c={c}']['nodes']}"
            + ("" if row[f'c={c}']['exhaustive'] else "(爆)")
            for c in (1, 2, 3, 5, 8))
        print(f"  k={row['segments']}  {cells}")

    bench = enu.timing_benchmark()
    print("\n角点代数 vs 网格计时（大差量合成世界）：")
    for b in bench:
        grid = f"{b['grid_seconds']}s" if b["grid_seconds"] is not None else \
            f"跳过({b['grid_nodes']}节点)"
        print(f"  segs={b['segments']:<2} Δg={b['delta_good']:<6} Δb={b['delta_bad']:<5} "
              f"nodes={b['grid_nodes']:<12} algebra={b['algebra_seconds']}s grid={grid}")

    runner.write_json_report("exact.json",
                             {"anchors": anchors, "growth_table": table,
                              "timing": bench, "all_corner_ok": all_ok})
    print("报告：verify_lab/out/exact.json")
    return 0 if all_ok else 1


def cmd_scale(args) -> int:
    print(f"== 规模快速办法验证：{args.sources} 源 × {args.points} 点 ==")
    world = worlds.scale_world(args.sources, args.points, args.seed)
    t0 = __import__("time").perf_counter()
    with live_server() as client:
        result = runner.run_world(client, world, hist_k=args.hist_k)
    elapsed = __import__("time").perf_counter() - t0
    _print_world_result(result)
    print(f"端到端（含注册/分批导入/三窗核算/4 源 trace/位置世界）：{elapsed:.2f}s")
    runner.write_json_report("scale.json", {"elapsed_seconds": round(elapsed, 3),
                                            "result": result})
    print("报告：verify_lab/out/scale.json")
    return 0 if result["ok"] else 1


def cmd_daily(args) -> int:
    print("########## 裕刻值守日常核对（daily）##########")
    rc_sc = cmd_scenarios(argparse.Namespace(only=None, hist_k=args.hist_k))
    print()
    rc_ca = cmd_campaign(argparse.Namespace(
        worlds=args.worlds, seed=args.seed, edges=True, hist_k=args.hist_k,
        verbose=False))
    print()
    rc_ex = cmd_exact(argparse.Namespace())
    print()
    rc_scale = cmd_scale(argparse.Namespace(
        sources=args.scale_sources, points=args.scale_points, seed=args.seed,
        hist_k=max(2, args.hist_k - 2)))
    print()
    print("== 检测器变异自检（窄界漏真 / 放宽误待核）==")
    mut = runner.run_mutation_selftest()
    for mode, m in mut["modes"].items():
        print(f"  变异 {mode}: 检出={m['detected']} 复现={m['replay_reproduced']} "
              f"缩小后样本点={m['minimized_sample_count']} 步骤={m['minimization_steps']}")
        print(f"    线索：{m['clue']}")
    runner.write_json_report("mutation-selftest.json", mut)

    daily = {"scenarios_rc": rc_sc, "campaign_rc": rc_ca, "exact_rc": rc_ex,
             "scale_rc": rc_scale, "mutation_ok": mut["ok"],
             "clue": _canonical_clue_hint()}
    runner.write_json_report("daily-report.json", daily)
    _print_line("=")
    ok_all = all(rc == 0 for rc in (rc_sc, rc_ca, rc_ex, rc_scale)) and mut["ok"]
    print("日常核对结论：", "全部通过 ✅" if ok_all else "存在失败 ❌")
    print(_canonical_clue_hint())
    print("总报告：verify_lab/out/daily-report.json；明细见同目录 scenarios/campaign/exact/scale")
    return 0 if ok_all else 1


def _canonical_clue_hint() -> str:
    return ("差错定位线索（可缩小/可复现）：世界 lab-s1-split，end=60，budget 窗 [0,60)，"
            "源 s 的差量段 [10,50)（Δgood=960/Δbad=40）被豁免 [25,35) 切成 "
            "eligible=[10,25)+[35,50)；接口范围 [-33.6, 15.6] 与精确参照一致，"
            "但同组点的位置世界 s1-all-in-exempt（事件落在豁免带）真实余量 +6、"
            "裁决 allow，而接口稳健裁决 review(budget_ambiguous)。"
            "复现：python3 -m verify_lab replay --case s1-split；"
            "线索文件 verify_lab/out/clues/CLUE-PRECISION-*.json")


def cmd_replay(args) -> int:
    if args.clue:
        clue = shrink.load_clue(args.clue)
        print(f"重放线索 {clue.get('clue_id')}：{clue.get('title')}")
        adapter = clue.get("adapter", {})
        if adapter.get("kind") == "mutation":
            result = mutations.replay_mutation_clue(clue)
            print(f"期望码 {clue.get('required_codes')}；实际码 {result['codes']}；"
                  f"复现={'是' if result['reproduced'] else '否'}")
            for f in result["findings"]:
                print(f"  [{f['severity']}] {f['code']}: {f['message']}")
            return 0 if result["reproduced"] else 1
        if adapter.get("kind") == "live" and adapter.get("case"):
            return _replay_case(adapter["case"], args.hist_k)
        print("未知适配器，已输出线索内容：")
        print(json.dumps(clue, ensure_ascii=False, indent=2))
        return 0
    if args.case:
        return _replay_case(args.case, args.hist_k)
    print("请指定 --case <world-id> 或 --clue <clue.json>")
    return 2


def _replay_case(case: str, hist_k: int) -> int:
    mapping = {w.wid: w for w in worlds.headline_worlds()}
    alias = {"s1-split": "lab-s1-split", "s2-zero": "lab-s2-zero",
             "s2-plus1": "lab-s2-plus1", "s2-minus1": "lab-s2-minus1",
             "s2-round": "lab-s2-round", "s3-backfill": "stonebridge"}
    wid = alias.get(case, case)
    world = mapping.get(wid)
    if world is None:
        print(f"未知样例 {case}；可选：{', '.join(alias)} 或完整世界 id")
        return 2
    print(f"== 复演 {world.wid}：{world.title} ==")
    with live_server() as client:
        result = runner.run_world(client, world, hist_k=hist_k)
    _print_world_result(result)
    ok = result["ok"]
    print("复演结果：", "通过 ✅" if ok else "失败 ❌")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m verify_lab",
                                     description="裕刻计数归属与预算准入独立核对")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sc = sub.add_parser("scenarios", help="运行三类必复演样例")
    p_sc.add_argument("--only", default=None, help="只跑指定世界 id（逗号分隔）")
    p_sc.add_argument("--hist-k", type=int, default=6)
    p_sc.set_defaults(func=cmd_scenarios)

    p_ca = sub.add_parser("campaign", help="扩大世界家族对照")
    p_ca.add_argument("--worlds", type=int, default=48)
    p_ca.add_argument("--seed", type=int, default=20261204)
    p_ca.add_argument("--hist-k", type=int, default=6)
    p_ca.add_argument("--no-edges", dest="edges", action="store_false")
    p_ca.add_argument("--verbose", action="store_true")
    p_ca.set_defaults(func=cmd_campaign)

    p_ex = sub.add_parser("exact", help="小世界穷举与规模边界")
    p_ex.set_defaults(func=cmd_exact)

    p_sc2 = sub.add_parser("scale", help="较大世界上的日常快速办法计时对照")
    p_sc2.add_argument("--sources", type=int, default=4)
    p_sc2.add_argument("--points", type=int, default=501)
    p_sc2.add_argument("--seed", type=int, default=7)
    p_sc2.add_argument("--hist-k", type=int, default=4)
    p_sc2.set_defaults(func=cmd_scale)

    p_da = sub.add_parser("daily", help="日常扩大覆盖一条龙")
    p_da.add_argument("--worlds", type=int, default=48)
    p_da.add_argument("--seed", type=int, default=20261204)
    p_da.add_argument("--hist-k", type=int, default=6)
    p_da.add_argument("--scale-sources", type=int, default=4)
    p_da.add_argument("--scale-points", type=int, default=501)
    p_da.set_defaults(func=cmd_daily)

    p_re = sub.add_parser("replay", help="复现线索或样例")
    p_re.add_argument("--case", default=None)
    p_re.add_argument("--clue", default=None)
    p_re.add_argument("--hist-k", type=int, default=6)
    p_re.set_defaults(func=cmd_replay)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
