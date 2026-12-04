"""接口响应 vs 独立参照报告的逐项对照与差错分类。

发现码（finding code）约定：

* ``RANGE_MISMATCH``            预算/燃烧显示范围与精确参照的四位口径不一致；
* ``BUDGET_STATUS_MISMATCH``    预算状态裁决不一致；
* ``BURN_STATE_MISMATCH``       单窗燃烧状态不一致；
* ``GATE_MISMATCH``             最终放行/退回/待核裁决不一致；
* ``COVERAGE_MISMATCH``         应参与/覆盖分钟或源区间不一致；
* ``SEGMENT_MISMATCH``          trace 差量分解（区间/归属/计数）不一致；
* ``CONTRAST_MISMATCH``         水位对照的覆盖增减不一致；
* ``WORLD_OUT_OF_ENVELOPE``     枚举的具体事件位置世界落在接口范围之外
                                （界漏掉真实结果 —— 硬差错）；
* ``PRECISION_FALSE_REVIEW``    精度旗标：接口稳健裁决待核/退回，但存在
                                与同组点相容的具体世界可放行
                                （范围异常保守 → 窗口一直待核的定位线索）；
* ``ROUNDING_TRAP``             显示值把零附近的精确有理数舍入成 0。
"""

from . import spec_oracle as ora

TOL = 5e-5  # 四位小数显示的最大舍入半宽


def norm_spans(value):
    if value is None:
        return None
    return sorted((int(a), int(b)) for a, b in value)


def _finding(code, severity, message, locator=None, detail=None):
    return {"code": code, "severity": severity, "message": message,
            "locator": locator or {}, "detail": detail or {}}


def compare_windows(api: dict, oracle: dict, wid: str, end: int):
    findings = []
    for name in ("budget", "short", "long"):
        a = api["windows"][name]
        o = oracle["windows"][name]
        loc = {"wid": wid, "end": end, "window": name}

        if tuple(a.get("span") or []) != tuple(o.get("span") or []):
            findings.append(_finding("COVERAGE_MISMATCH", "hard",
                                     f"{name} 窗跨度不一致", loc,
                                     {"api": a.get("span"), "oracle": o.get("span")}))
        for key in ("required_minutes", "covered_minutes"):
            if a.get(key) != o.get(key):
                findings.append(_finding("COVERAGE_MISMATCH", "hard",
                                         f"{name}.{key} 不一致：接口 {a.get(key)} / 参照 {o.get(key)}",
                                         loc, {"api": a.get(key), "oracle": o.get(key)}))

        api_sources = a.get("sources", {})
        for sid, osrc in o.get("sources", {}).items():
            asrc = api_sources.get(sid)
            if asrc is None:
                findings.append(_finding("COVERAGE_MISMATCH", "hard",
                                          f"{name} 缺少采集源 {sid}", loc))
                continue
            for key in ("required_minutes", "covered_minutes", "exempt_minutes",
                        "roster", "eligible", "covered", "missing", "exempt"):
                av, ov = asrc.get(key), osrc.get(key)
                if key.endswith("minutes"):
                    same = av == ov
                else:
                    same = norm_spans(av) == norm_spans(ov)
                if not same:
                    findings.append(_finding(
                        "COVERAGE_MISMATCH", "hard",
                        f"{name}.sources.{sid}.{key} 不一致",
                        {**loc, "source": sid},
                        {"api": av, "oracle": ov}))

        if name == "budget":
            ac, oc = a.get("counts", {}), o.get("counts", {})
            for key in ("exact_good", "exact_bad", "boundary_good",
                        "boundary_bad", "total_min", "total_max"):
                if ac.get(key) != oc.get(key):
                    findings.append(_finding("RANGE_MISMATCH", "hard",
                                             f"budget.counts.{key} 不一致："
                                             f"接口 {ac.get(key)} / 参照 {oc.get(key)}",
                                             {**loc, "source": "(aggregate)"},
                                             {"api": ac.get(key), "oracle": oc.get(key)}))
            for key in ("remaining_low", "remaining_high"):
                av, ov = a.get(key), o.get(key)
                if av is None or ov is None or abs(float(av) - float(ov)) > 1e-9:
                    findings.append(_finding(
                        "RANGE_MISMATCH", "hard",
                        f"budget.{key} 显示范围不一致：接口 {av!r} / 参照 {ov!r} "
                        f"（精确 {o['remaining_low_frac']} .. {o['remaining_high_frac']}）",
                        loc, {"api": av, "oracle": ov,
                              "frac": [str(o["remaining_low_frac"]),
                                       str(o["remaining_high_frac"])]}))
            if a.get("status") != o.get("status"):
                findings.append(_finding("BUDGET_STATUS_MISMATCH", "hard",
                                         f"budget 状态不一致：接口 {a.get('status')} / "
                                         f"参照 {o.get('status')}", loc,
                                         {"api": a.get("status"),
                                          "oracle": o.get("status")}))
            # 舍入陷阱旗标：精确端点非零但四位显示塌成 0.0
            for key, frac_key, disp in (("remaining_low", "remaining_low_frac", a.get("remaining_low")),
                                         ("remaining_high", "remaining_high_frac", a.get("remaining_high"))):
                if float(disp or 0) == 0.0 and o[frac_key] != 0:
                    findings.append(_finding("ROUNDING_TRAP", "info",
                                             f"budget.{key} 显示 {disp} 但精确值为 "
                                             f"{o[frac_key]}（四位舍入掩盖零附近余量）",
                                             loc, {"exact": str(o[frac_key]),
                                                   "display": disp}))
        else:
            for key in ("low", "high"):
                av, ov = a.get(key), o.get(key)
                if av is None and ov is None:
                    continue
                if av is None or ov is None or abs(float(av) - float(ov)) > 1e-9:
                    findings.append(_finding(
                        "RANGE_MISMATCH", "hard",
                        f"{name}.{key} 燃烧率范围不一致：接口 {av!r} / 参照 {ov!r}",
                        loc, {"api": av, "oracle": ov}))
            if a.get("state") != o.get("state"):
                findings.append(_finding("BURN_STATE_MISMATCH", "hard",
                                         f"{name} 燃烧状态不一致：接口 {a.get('state')} / "
                                         f"参照 {o.get('state')}", loc,
                                         {"api": a.get("state"),
                                          "oracle": o.get("state")}))

    if api.get("burn") != oracle.get("burn"):
        findings.append(_finding("BURN_STATE_MISMATCH", "hard",
                                 f"双窗燃烧合成不一致：接口 {api.get('burn')} / "
                                 f"参照 {oracle.get('burn')}", {"wid": wid, "end": end}))
    if api.get("gate") != oracle.get("gate"):
        findings.append(_finding("GATE_MISMATCH", "hard",
                                 f"裁决不一致：接口 {api.get('gate')} / "
                                 f"参照 {oracle.get('gate')}", {"wid": wid, "end": end}))
    return findings


def compare_trace(api_trace: dict, oracle_acc: ora.WindowAccount, source: str):
    """对照 trace 端点的差量证据与参照分解（只比有应参与交集的段）。"""
    findings = []
    api_rows = api_trace.get("segments", [])
    ora_rows = [r.wire() for r in oracle_acc.segments
                if r.source == source and r.eligible_parts]
    if len(api_rows) != len(ora_rows):
        findings.append(_finding("SEGMENT_MISMATCH", "hard",
                                 f"trace/{source} 差量条数不一致：接口 {len(api_rows)} / "
                                 f"参照 {len(ora_rows)}",
                                 {"source": source},
                                 {"api_spans": [r.get("span") for r in api_rows],
                                  "oracle_spans": [r["span"] for r in ora_rows]}))
    for i, (ar, orow) in enumerate(zip(api_rows, ora_rows)):
        for key in ("span", "kind", "good", "bad"):
            if ar.get(key) != orow.get(key):
                findings.append(_finding(
                    "SEGMENT_MISMATCH", "hard",
                    f"trace/{source} 第 {i} 段 {key} 不一致：接口 {ar.get(key)!r} / "
                    f"参照 {orow.get(key)!r}",
                    {"source": source, "segment": ar.get("span")},
                    {"api_row": ar, "oracle_row": orow}))
        if norm_spans(ar.get("eligible")) != norm_spans(orow["eligible"]):
            findings.append(_finding(
                "SEGMENT_MISMATCH", "hard",
                f"trace/{source} 第 {i} 段 eligible 切分不一致",
                {"source": source, "segment": ar.get("span")},
                {"api": ar.get("eligible"), "oracle": orow["eligible"]}))
    # 覆盖摘要与 assessment 同源，抽查关键分钟数
    cov = api_trace.get("coverage", {})
    osrc = oracle_acc.sources.get(source, {})
    for key in ("required_minutes", "covered_minutes", "exempt_minutes"):
        if cov.get(key) != osrc.get(key):
            findings.append(_finding("COVERAGE_MISMATCH", "hard",
                                     f"trace/{source}.coverage.{key} 不一致",
                                     {"source": source},
                                     {"api": cov.get(key), "oracle": osrc.get(key)}))
    return findings


def check_hist_world(envelope_low, envelope_high, api_budget_view, world_eval,
                     hist_name: str, wid: str, end: int):
    """检查一个具体事件位置世界是否被接口包络覆盖，并识别精度旗标。"""
    findings = []
    rem = world_eval["budget"]["remaining_frac"]
    if rem < envelope_low or rem > envelope_high:
        findings.append(_finding(
            "WORLD_OUT_OF_ENVELOPE", "hard",
            f"位置世界 {hist_name} 的真实余量 {rem} 超出参照包络 "
            f"[{envelope_low}, {envelope_high}]（枚举/参照本身矛盾）",
            {"wid": wid, "end": end, "world": hist_name},
            {"remaining": str(rem)}))
    disp_low = api_budget_view.get("remaining_low")
    disp_high = api_budget_view.get("remaining_high")
    rem_float = float(rem)
    if disp_low is not None and disp_high is not None:
        if rem_float < float(disp_low) - TOL or rem_float > float(disp_high) + TOL:
            findings.append(_finding(
                "WORLD_OUT_OF_ENVELOPE", "hard",
                f"位置世界 {hist_name} 的真实余量 {rem}（{rem_float:.6f}）落在接口显示范围 "
                f"[{disp_low}, {disp_high}] 之外 —— 界漏掉了真实结果",
                {"wid": wid, "end": end, "world": hist_name},
                {"remaining": str(rem), "api_range": [disp_low, disp_high]}))
    return findings


def precision_flag(api_gate: dict, world_eval: dict, hist_name: str,
                   locator: dict, driver: str | None = None,
                   uncertainty_only: bool = True):
    """接口稳健裁决非放行，但某个相容具体世界的真实裁决为放行。

    ``uncertainty_only`` 为真时，只在接口的待核理由全部属于归属不确定性
    （budget_ambiguous / burn_unknown）时发旗标；覆盖缺失、范围外、最小
    请求不足、耗尽或燃烧活跃都是任何事件位置都无法改变的结构性结论，
    不算「范围异常放宽误留待核」。
    """
    reasons = set(api_gate.get("reasons", []))
    if uncertainty_only and not reasons <= {"budget_ambiguous", "burn_unknown"}:
        return None
    if api_gate.get("state") != "allow" and world_eval["gate"].get("state") == "allow":
        return _finding(
            "PRECISION_FALSE_REVIEW", "flag",
            f"同组点的位置世界 {hist_name} 在 god's-eye 下裁决为 allow，"
            f"而现有接口稳健裁决为 {api_gate.get('state')} "
            f"{api_gate.get('reasons')}：范围不确定性把本可放行的窗口留在待核",
            {**locator, "world": hist_name},
            {"world_gate": world_eval["gate"],
             "world_budget": {k: (str(v) if isinstance(v, ora.Fraction) else v)
                              for k, v in world_eval["budget"].items()},
             "driver": driver})
    return None
