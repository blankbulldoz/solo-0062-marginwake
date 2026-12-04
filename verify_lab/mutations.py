"""检测器变异自检：故意构造「漏算边界」和「异常放宽」两类故障适配器，
验证对照器确实能发现，并把故障缩小成可复现线索。

这些是核对工具自身的变异测试（mutation testing），不是裕刻产品的缺陷；
真实接口的对照结果由 runner 的 campaign/scenarios 给出。
"""

import copy
from dataclasses import replace

from . import diff, spec_oracle as ora


def api_shape_from_oracle(report: dict) -> dict:
    """把参照报告转成与 HTTP 接口同形的 JSON 安全字典（去掉 Fraction）。"""
    api = {"version": report.get("version", 1), "workspace": report["workspace"],
           "revision": report.get("revision", 1), "end": report["end"],
           "policy": report["policy"], "windows": {}, "burn": report["burn"],
           "gate": report["gate"]}
    for name, view in report["windows"].items():
        v = {k: val for k, val in view.items()
             if not k.endswith("_frac") and k not in ("low_frac", "high_frac")}
        # low/high 在 burn 窗里已是 round 后的 float 或 None
        api["windows"][name] = v
    return api


def _perturbed_budget_report(contract, rows, end, mode: str):
    """生成一个「有故障的接口报告」。

    mode:
      narrow-drop  —— 漏掉对最大边界差量的归属（界偏窄，会漏掉真实世界）；
      widen-double —— 边界差量被重复计一次（范围异常放宽，可能把可放行
                      窗口拖成待核）。
    返回 (mutated_api_report, correct_oracle_report, driver_row)。
    """
    correct = ora.assess(contract, rows, end)
    api = api_shape_from_oracle(correct)
    acc = ora.decompose_window(contract, ora.points_from_rows(rows), end,
                               int(contract["policy"]["budget_window"]))
    boundary = [r for r in acc.segments if r.kind == "boundary"]
    if not boundary:
        raise ValueError("变异需要至少一条 boundary 差量")
    driver = max(boundary, key=lambda r: abs(r.bad) + abs(r.good))

    bv = api["windows"]["budget"]
    counts = dict(bv["counts"])
    if mode == "narrow-drop":
        counts["boundary_good"] -= driver.good
        counts["boundary_bad"] -= driver.bad
    elif mode == "widen-double":
        counts["boundary_good"] += driver.good
        counts["boundary_bad"] += driver.bad
    else:
        raise ValueError(f"未知变异模式：{mode}")

    perturbed_acc = replace(
        acc,
        exact_good=acc.exact_good, exact_bad=acc.exact_bad,
        boundary_good=counts["boundary_good"], boundary_bad=counts["boundary_bad"])
    low_f, high_f, status = ora.budget_envelope(perturbed_acc, contract["policy"])
    counts["total_max"] = (counts["exact_good"] + counts["exact_bad"]
                           + counts["boundary_good"] + counts["boundary_bad"])
    bv["counts"] = counts
    bv["remaining_low_frac"] = low_f  # 内部使用（compare 不读）
    bv["remaining_high_frac"] = high_f
    bv["remaining_low"] = ora.round4(low_f)
    bv["remaining_high"] = ora.round4(high_f)
    bv["status"] = status
    api["gate"] = ora.gate_verdict(status, api["burn"])
    return api, correct, driver


def mutation_fault_fn(mode: str):
    """返回 shrink.minimize 所需的 fault(spec) 闭包。"""
    def fault(spec: dict):
        contract, samples, end = spec["contract"], spec["samples"], spec["end"]
        mutated, correct, _driver = _perturbed_budget_report(
            contract, samples, end, mode)
        return diff.compare_windows(mutated, correct, spec["wid"], end)
    return fault


def replay_mutation_clue(clue: dict) -> dict:
    """按线索记录重放变异，返回 findings 与是否复现期望码。"""
    adapter = clue["adapter"]
    if adapter.get("kind") != "mutation":
        raise ValueError("该线索不是变异线索")
    mode = adapter["mode"]
    spec = clue["world"]
    findings = mutation_fault_fn(mode)(spec)
    codes = {f["code"] for f in findings}
    expected = set(clue.get("required_codes", []))
    return {"reproduced": expected <= codes, "codes": sorted(codes),
            "findings": findings}
