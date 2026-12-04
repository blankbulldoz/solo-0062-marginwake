"""决策复演脚本（据实可复演）。

用 marginwake 生产核算引擎（marginwake.report.compute / Service / 同一套采集校验）
在临时 SQLite 上重放：
  1. 石桥入口水位 2 在结束分钟 60/61/85/100 的准入与不确定来源；
  2. 构造对 M（维护边界）、W（窗口边界）：粗粒度同累计 -> 同一待核，
     细粒度同累计 -> 准入相反（allow vs hold），证明加密同步采样可分辨；
  3. 构造对 R（进程重启跨代）：即便每分钟同步，跨代差量仍不可采信，
     准入对两种相反的真实世界保持未知，证明必须补请求边界/重启期采集。

运行：python3 -I analysis/replay.py
所有输入是本仓库 analysis/fixtures 下的合成 JSON，不访问外部系统。
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIX = ROOT / 'analysis' / 'fixtures'
OUT = ROOT / 'analysis' / 'output'

from marginwake.demo import example  # noqa: E402
from marginwake.report import compute  # noqa: E402
from marginwake.samples import Reading  # noqa: E402
from marginwake.service import Service  # noqa: E402

FAILURES = []


def check(label, condition, detail=''):
    mark = 'PASS' if condition else 'FAIL'
    print(f'[{mark}] {label}' + (f' :: {detail}' if detail else ''))
    if not condition:
        FAILURES.append(label)


def load_json(name):
    payload = json.loads((FIX / name).read_text(encoding='utf-8'))
    payload.pop('_comment', None)  # 复演说明字段，不进入生产采集协议
    return payload


def fresh_service():
    tmp = tempfile.TemporaryDirectory()
    return Service(Path(tmp.name) / 'ws.sqlite'), tmp


def ingest(service, workspace, contract, payload):
    service.register(contract) if not service.list_workspaces() else None
    return service.append(workspace, payload)['revision']


def readings(service, workspace, revision):
    with service.db.session() as conn:
        rows = conn.execute(
            'SELECT source, tick, epoch, total, bad FROM reading '
            'WHERE workspace = ? AND revision <= ? ORDER BY source, tick',
            (workspace, revision)).fetchall()
    return [Reading(*row) for row in rows]


def assess(service, contract, revision, end):
    return compute(contract, readings(service, contract['id'], revision), revision, end)


def gate_of(report):
    return report['gate']['state']


def budget_view(report):
    win = report['windows']['budget']
    return {k: win[k] for k in ('span', 'required_minutes', 'covered_minutes', 'counts',
                                'status', 'remaining_low', 'remaining_high')}


def replay_stonebridge():
    print('\n================ 1) 石桥入口（内置样例，水位 1->2） ================')
    service, tmp = fresh_service()
    try:
        contract = example('stonebridge')
        service.register(contract)
        r1 = service.append('stonebridge', example('base-readings'))['revision']
        r2 = service.append('stonebridge', example('late-readings'))['revision']
        snapshot = {}
        for end in (60, 61, 85, 100):
            report = assess(service, contract, r2, end)
            snapshot[f'end-{end}'] = report
            print(f'水位2 end={end:>3}: gate={gate_of(report):<6} burn={report["burn"]:<7} '
                  f'budget={report["windows"]["budget"]["status"]:<9} '
                  f'covered={report["windows"]["budget"]["covered_minutes"]}/'
                  f'{report["windows"]["budget"]["required_minutes"]}')
        (OUT / 'stonebridge-revision2.json').write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2, default=list), encoding='utf-8')
        e61, e100 = snapshot['end-61'], snapshot['end-100']
        b61 = e61['windows']['budget']
        check('end=61 覆盖完整但预算歧义（窗口边界型不确定）',
              b61['covered_minutes'] == b61['required_minutes'] == 115
              and b61['status'] == 'ambiguous'
              and b61['counts']['boundary_good'] + b61['counts']['boundary_bad'] > 0,
              f"boundary={b61['counts']['boundary_good']}/{b61['counts']['boundary_bad']} "
              f"range=({b61['remaining_low']},{b61['remaining_high']})")
        b100 = e100['windows']['budget']
        check('end=100 预算缺测且根因是跨代缺口（重启型不确定）',
              b100['status'] == 'missing'
              and [list(span) for span in b100['sources']['west']['missing']] == [[85, 90]],
              f"west.missing={b100['sources']['west']['missing']}")
        check('end=100 不能用已观测负余量判耗尽（滚动预算无覆盖不得下结论）',
              gate_of(e100) == 'review' and 'budget_missing' in e100['gate']['reasons'])
        check('end=60 对照点确定放行', gate_of(snapshot['end-60']) == 'allow')
        check('end=85 对照点确定退回', gate_of(snapshot['end-85']) == 'hold')
        # 水位 1 对照：同一结束分钟的晚到样本可补齐缺口
        e60_r1 = assess(service, contract, r1, 60)
        check('水位1 end=60 因东岸缺口待核，水位2 放行',
              gate_of(e60_r1) == 'review' and gate_of(snapshot['end-60']) == 'allow')
        return snapshot
    finally:
        tmp.cleanup()


def replay_boundary_pair(pair, contract_file, coarse_file, fine_a, fine_b, end,
                         expect_a, expect_b):
    print(f'\n================ 构造对 {pair} ================')
    contract = load_json(contract_file)
    coarse = load_json(coarse_file)
    # 粗粒度：两个真实世界共享同一份累计观测
    service, tmp = fresh_service()
    try:
        rev = ingest(service, pair, contract, coarse)
        coarse_report = assess(service, contract, rev, end)
        print(f'{pair} 粗粒度 gate={gate_of(coarse_report)} '
              f'reasons={coarse_report["gate"]["reasons"]} budget={budget_view(coarse_report)}')
        check(f'{pair} 粗粒度只能待核', gate_of(coarse_report) == 'review',
              str(coarse_report['gate']))
    finally:
        tmp.cleanup()

    fine_results = {}
    for tag, fname, expected in (('A', fine_a, expect_a), ('B', fine_b, expect_b)):
        service, tmp = fresh_service()
        try:
            payload = load_json(fname)
            rev = ingest(service, pair, contract, payload)
            report = assess(service, contract, rev, end)
            fine_results[tag] = report
            print(f'{pair} 细粒度世界{tag} ({fname}) gate={gate_of(report)} '
                  f'reasons={report["gate"]["reasons"]}')
            check(f'{pair} 世界{tag} 准入={expected}', gate_of(report) == expected,
                  f'got {gate_of(report)}')
        finally:
            tmp.cleanup()

    # 两个细粒度世界在粗粒度采样点（coarse 文件出现的 tick）上的累计必须完全相同
    def coarse_totals(fname):
        rows = {(r['tick']): (r['total'], r['bad']) for r in load_json(fname)['samples']}
        return {t: rows[t] for t in sorted(r['tick'] for r in coarse['samples'])}

    same = coarse_totals(fine_a) == coarse_totals(fine_b)
    check(f'{pair} 两个世界在粗粒度采样点的累计观测完全相同', same,
          json.dumps(coarse_totals(fine_a), ensure_ascii=False))
    check(f'{pair} 细粒度后准入相反（{expect_a} vs {expect_b}），加密同步采样可分辨',
          gate_of(fine_results['A']) != gate_of(fine_results['B'])
          and {gate_of(fine_results['A']), gate_of(fine_results['B'])} == {'allow', 'hold'})
    (OUT / f'{pair}.json').write_text(
        json.dumps({'coarse': coarse_report,
                    'fine_A': fine_results['A'], 'fine_B': fine_results['B']},
                   ensure_ascii=False, indent=2, default=list), encoding='utf-8')
    return fine_results


def replay_restart_pair():
    print('\n================ 构造对 R（进程重启跨代） ================')
    contract = load_json('pair-r-contract.json')
    observed = load_json('pair-r-observed.json')
    service, tmp = fresh_service()
    try:
        rev = ingest(service, 'pair-r', contract, observed)
        report = assess(service, contract, rev, 10)
        budget = report['windows']['budget']
        print(f'R 可观测事实 gate={gate_of(report)} reasons={report["gate"]["reasons"]}')
        print('R budget 视图 =', budget_view(report))
        check('R 跨代差量被标记为 epoch 且不计入覆盖',
              [list(span) for span in budget['sources']['srv']['missing']] == [[5, 10]]
              and budget['covered_minutes'] == 5 and budget['required_minutes'] == 10,
              json.dumps(budget['sources']['srv'], ensure_ascii=False))
        check('R 准入保持未知（review），两种真实世界都无法被现有观测排除',
              gate_of(report) == 'review')
        # 反证：即使把同步间隔加密到每分钟（仍各自跨代），引擎结论不变
        dense = {'samples': [
            {'source': 'srv', 'tick': 0, 'epoch': 'boot-1', 'total': 0, 'bad': 0},
            {'source': 'srv', 'tick': 1, 'epoch': 'boot-1', 'total': 100, 'bad': 0},
            {'source': 'srv', 'tick': 2, 'epoch': 'boot-1', 'total': 200, 'bad': 0},
            {'source': 'srv', 'tick': 3, 'epoch': 'boot-1', 'total': 300, 'bad': 0},
            {'source': 'srv', 'tick': 4, 'epoch': 'boot-1', 'total': 400, 'bad': 0},
            {'source': 'srv', 'tick': 5, 'epoch': 'boot-1', 'total': 500, 'bad': 0},
            {'source': 'srv', 'tick': 6, 'epoch': 'boot-2', 'total': 0, 'bad': 0},
            {'source': 'srv', 'tick': 7, 'epoch': 'boot-2', 'total': 100, 'bad': 0},
            {'source': 'srv', 'tick': 8, 'epoch': 'boot-2', 'total': 200, 'bad': 0},
            {'source': 'srv', 'tick': 9, 'epoch': 'boot-2', 'total': 300, 'bad': 0},
            {'source': 'srv', 'tick': 10, 'epoch': 'boot-2', 'total': 400, 'bad': 0},
        ]}
    finally:
        tmp.cleanup()
    service, tmp = fresh_service()
    try:
        rev = ingest(service, 'pair-r', contract, dense)
        dense_report = assess(service, contract, rev, 10)
        dense_missing = [list(span) for span in
                         dense_report['windows']['budget']['sources']['srv']['missing']]
        check('R 每分钟同步后仍 review：加密采样只能把跨代缺口从 [5,10) 缩到 [5,6)，无法消除',
              gate_of(dense_report) == 'review'
              and dense_report['windows']['budget']['status'] == 'missing'
              and dense_missing == [[5, 6]],
              f'missing={dense_missing}')
        (OUT / 'pair-r.json').write_text(
            json.dumps({'observed': report, 'per_minute_sync': dense_report},
                       ensure_ascii=False, indent=2, default=list), encoding='utf-8')
    finally:
        tmp.cleanup()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    replay_stonebridge()
    replay_boundary_pair('pair-m', 'pair-m-contract.json', 'pair-m-coarse.json',
                         'pair-m-fine-m1.json', 'pair-m-fine-m2.json', 10,
                         expect_a='allow', expect_b='hold')
    replay_boundary_pair('pair-w', 'pair-w-contract.json', 'pair-w-coarse.json',
                         'pair-w-fine-w1.json', 'pair-w-fine-w2.json', 13,
                         expect_a='hold', expect_b='allow')
    replay_restart_pair()
    print('\n==================================================')
    if FAILURES:
        print(f'{len(FAILURES)} 项复演断言失败：')
        for item in FAILURES:
            print(' -', item)
        sys.exit(1)
    print('全部复演断言通过。原始引擎输出见 analysis/output/。')


if __name__ == '__main__':
    main()
