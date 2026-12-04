"""临时探查脚本：用生产核算引擎打印石桥样例在关键结束分钟的原始结果。"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from marginwake.demo import example
from marginwake.report import compute
from marginwake.samples import Reading
from marginwake.service import Service
from marginwake.series import by_source
from marginwake.coverage import source_evidence


def load(service):
    contract = example('stonebridge')
    service.register(contract)
    rev1 = service.append('stonebridge', example('base-readings'))['revision']
    rev2 = service.append('stonebridge', example('late-readings'))['revision']
    return contract, rev1, rev2


def readings_at(service, contract, revision):
    with service.db.session() as conn:
        rows = conn.execute(
            'SELECT source, tick, epoch, total, bad FROM reading '
            'WHERE workspace = ? AND revision <= ? ORDER BY source, tick',
            (contract['id'], revision)).fetchall()
    return [Reading(*row) for row in rows]


def main():
    with tempfile.TemporaryDirectory() as folder:
        service = Service(Path(folder) / 'ws.sqlite')
        contract, rev1, rev2 = load(service)
        for revision in (rev1, rev2):
            points = readings_at(service, contract, revision)
            for end in (60, 61, 85, 100):
                report = compute(contract, points, revision, end)
                print(f'===== revision={revision} end={end} gate={report["gate"]} burn={report["burn"]} =====')
                for name in ('budget', 'long', 'short'):
                    win = report['windows'][name]
                    print(f'-- {name} span={win["span"]} required={win["required_minutes"]} '
                          f'covered={win["covered_minutes"]} counts={win["counts"]} '
                          f'status/state={win.get("status", win.get("state"))} '
                          f'low={win.get("remaining_low", win.get("low"))} '
                          f'high={win.get("remaining_high", win.get("high"))}')
                    for src, summary in win['sources'].items():
                        print(f'     {src}: missing={summary["missing"]} exempt={summary["exempt"]} '
                              f'covered={summary["covered"]}')
            print()
        # 逐源差量证据
        points = readings_at(service, contract, rev2)
        grouped = by_source(points)
        for end in (61, 100):
            window = (end - contract['policy']['budget_window'], end)
            for src in contract['sources']:
                ev = source_evidence(contract, src, grouped.get(src['id'], []), window)
                print(f'----- trace end={end} source={src["id"]} window={window} -----')
                for row in ev.contributions:
                    print('   ', row)
                print('    missing=', ev.missing, ' exempt=', ev.exempt, ' covered=', ev.covered)


if __name__ == '__main__':
    main()
