"""生成「夜守」燃烧履历复演所需的合成观测。

脚本只写文件、不依赖 marginwake 包，输出三份 JSON：
- nightwatch.json       核算契约（长窗 15、短窗 5、每分钟一采、最大可信间隔 1）
- nightwatch-base.json  初始观测，刻意抽掉 tick 33（两源）以及两段证据空缺
- nightwatch-backfill.json 较早的补采观测（tick 33，两源），影响多个滚动分钟

最大可信间隔取 1：补采把 32→34 的两分钟差量拆成两条一分钟差量后才恢复可信；
补采前的两分钟差量，以及持续空缺 45→48（间隔 3）、77→83（间隔 6）都超过
间隔上限，按缺口处理，不会被平均分配掩盖。空缺两侧保留观测点，缺口才能作为
一条不可信差量进入覆盖核算。

设计的时间线（双窗燃烧状态，触发与恢复连续阈值默认各 3 分钟）：
  [30, 60)  高燃烧段，36 起首个双窗超限分钟，38 首次满足触发；
            抽掉的 tick 33 在补采前会使这一段的滚动分钟证据不足、触发推迟
  46..47    短暂证据空缺，已打开的履历转为未决（短窗未决到 52、长窗未决到 62）
  53..62    证据回来后短窗立刻恢复超限，长窗仍记得缺口 → 持续未决
  63..65    恢复平静后的连续清除分钟，65 满足恢复、第一段履历关闭
  [67, 91)  再次高燃烧，70 再次触发；78..82 第二段空缺，履历再次保持未决
"""
import json
import sys
from pathlib import Path

CALM_TOTAL = 100          # 每个源每分钟请求量
CALM_BAD = 0
BURN_TOTAL = 100
BURN_BAD = 5              # 单源 5% 坏请求，双源合计 5%，为 SLO 容许 1% 的 5 倍
START = 0
END = 91
BLOCKS = [(30, 60), (67, 91)]          # 高燃烧分钟块（半开区间）
# 空缺两侧的观测保留，内部分钟抽掉，使缺口落在一条超最大间隔的差量上。
MISSING = (46, 47, 78, 79, 80, 81, 82)
EARLY_BACKFILL = 33                    # 初始批次抽掉、补采批次送回的较早观测
SOURCES = ('north', 'south')


def is_burn(tick):
    return any(start <= tick < end for start, end in BLOCKS)


def counters(tick):
    total = CALM_TOTAL
    bad = BURN_BAD if is_burn(tick) else CALM_BAD
    return total, bad


def build_samples(drop_early):
    rows = []
    totals = {source: 0 for source in SOURCES}
    bads = {source: 0 for source in SOURCES}
    for tick in range(START, END):
        if tick in MISSING or (drop_early and tick == EARLY_BACKFILL):
            continue
        step_total, step_bad = counters(tick)
        for source in SOURCES:
            totals[source] += step_total
            bads[source] += step_bad
            rows.append({'source': source, 'tick': tick, 'epoch': 'boot-a',
                         'total': totals[source], 'bad': bads[source]})
    return rows


def build_contract():
    return {
        'id': 'nightwatch',
        'title': '夜守双窗 · 燃烧履历复演',
        'policy': {
            'slo_ppm': 990000,
            'budget_window': 30,
            'short_window': 5,
            'long_window': 15,
            'min_requests': 100,
            'burn_milli': 2000,
            'max_gap': 1,
        },
        'sources': [
            {'id': 'north', 'label': '北岸采集', 'roster': [[0, 120]]},
            {'id': 'south', 'label': '南岸采集', 'roster': [[0, 120]]},
        ],
        'exemptions': [],
    }


def main(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        'nightwatch.json': build_contract(),
        'nightwatch-base.json': {'samples': build_samples(drop_early=True)},
        'nightwatch-backfill.json': {
            'samples': [
                {'source': source, 'tick': EARLY_BACKFILL, 'epoch': 'boot-a',
                 'total': (EARLY_BACKFILL + 1) * BURN_TOTAL,
                 'bad': sum(1 for t in range(EARLY_BACKFILL + 1) if is_burn(t)) * BURN_BAD}
                for source in SOURCES
            ]
        },
    }
    for name, payload in files.items():
        (out / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    base_points = len(files['nightwatch-base.json']['samples'])
    backfill_points = len(files['nightwatch-backfill.json']['samples'])
    print(f'写入 {len(files)} 个文件到 {out}')
    print(f'初始观测 {base_points} 点，补采观测 {backfill_points} 点，合计 {base_points + backfill_points} 点')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'examples')
