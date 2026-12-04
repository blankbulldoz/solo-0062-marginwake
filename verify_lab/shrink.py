"""差错缩小与定位线索（delta-debugging 风格的贪心最小化）。

线索是一份 JSON 记录：它自带最小世界、复现命令、接口适配器描述和
期望发现码，值守侧可以用 ``python3 -m verify_lab replay --clue <文件>``
一条命令缩小复现。
"""

import json
from pathlib import Path

from . import spec_oracle as ora

CLUE_DIR = Path(__file__).resolve().parent / "out" / "clues"


def clue_id(kind: str, wid: str) -> str:
    import hashlib
    digest = hashlib.sha1(f"{kind}|{wid}".encode("utf-8")).hexdigest()[:10]
    return f"CLUE-{kind.upper()}-{digest}"


def write_clue(record: dict, clue_dir: Path | None = None) -> Path:
    folder = clue_dir or CLUE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    cid = record.get("clue_id") or clue_id(record.get("kind", "x"),
                                           record.get("locator", {}).get("wid", "w"))
    record["clue_id"] = cid
    path = folder / f"{cid}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True),
                    encoding="utf-8")
    return path


def load_clue(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def world_spec_from_world(world) -> dict:
    """把 worlds.World 抽成可序列化的单批候选规格。"""
    batches = world.batches
    samples = [r for batch in batches for r in batch]
    return {"wid": world.wid, "contract": world.contract, "samples": samples,
            "end": world.checks[0].end}


def _fault_codes(findings) -> set:
    return {f["code"] for f in findings}


def minimize(candidate: dict, fault_fn, required_codes: set[str],
             max_rounds: int = 6) -> dict:
    """贪心删除采样点 / 裁剪源，直到得到仍触发 required_codes 的最小世界。

    ``fault_fn(spec) -> list[Finding]`` 由调用方提供（真实接口或变异适配器）。
    返回 ``{spec, steps, findings}``。
    """
    spec = json.loads(json.dumps(candidate, ensure_ascii=False))  # 深拷贝
    steps = []

    def fires(cand):
        try:
            findings = fault_fn(cand)
        except Exception as exc:  # 非法缩小（如序列冲突）视为该删除不可行
            return [], f"exception:{type(exc).__name__}:{exc}"
        codes = _fault_codes(findings)
        missing = required_codes - codes
        return (findings if not missing else []), None

    # 轮次 1：只保留定位到的源（以及它的豁免）
    findings, err = fires(spec)
    if findings:
        loc_source = None
        for f in findings:
            if f.get("locator", {}).get("source"):
                loc_source = f["locator"]["source"]
                break
        if loc_source:
            contract = spec["contract"]
            keep_sources = [s for s in contract["sources"] if s["id"] == loc_source]
            keep_exempt = [e for e in contract.get("exemptions", [])
                           if e["source"] == loc_source]
            if len(keep_sources) == 1 and (len(keep_sources) < len(contract["sources"])
                                            or len(keep_exempt) < len(contract.get("exemptions", []))):
                trial = json.loads(json.dumps(spec))
                trial["contract"]["sources"] = keep_sources
                trial["contract"]["exemptions"] = keep_exempt
                trial["samples"] = [r for r in spec["samples"]
                                    if r["source"] == loc_source]
                tf, terr = fires(trial)
                if tf:
                    spec = trial
                    findings = tf
                    steps.append(f"裁剪到源 {loc_source} 及其豁免")
                elif terr:
                    steps.append(f"裁剪源被拒：{terr}")

    # 轮次 2：逐点尝试删除（delta-debugging 贪心）
    changed = True
    rounds = 0
    while changed and rounds < max_rounds:
        changed = False
        rounds += 1
        i = 0
        while i < len(spec["samples"]):
            trial = json.loads(json.dumps(spec))
            removed = trial["samples"].pop(i)
            tf, terr = fires(trial)
            if tf:
                spec = trial
                findings = tf
                steps.append(f"删除样本 {removed['source']}@{removed['tick']}")
                changed = True
                # 删除后索引不变（下一个点移到 i），不递增
            else:
                i += 1

    final_findings, _ = fires(spec)
    return {"spec": spec, "steps": steps, "findings": final_findings}


def clue_from_finding(*, kind: str, title: str, summary: str, world_spec: dict,
                      adapter: dict, findings: list, required_codes: list[str],
                      extra: dict | None = None) -> dict:
    primary = findings[0] if findings else {}
    record = {
        "kind": kind,
        "title": title,
        "summary": summary,
        "repro": "python3 -m verify_lab replay --clue <本文件路径>",
        "adapter": adapter,
        "world": world_spec,
        "locator": primary.get("locator", {}),
        "finding_codes": sorted(_fault_codes(findings)),
        "required_codes": required_codes,
        "findings": [{"code": f["code"], "severity": f["severity"],
                      "message": f["message"], "locator": f["locator"],
                      "detail": f["detail"]} for f in findings],
        "minimization_steps": [],
    }
    if extra:
        record.update(extra)
    return record
