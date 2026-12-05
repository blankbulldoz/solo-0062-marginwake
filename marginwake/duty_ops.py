"""Operator commands for the downgraded duty entry.

These commands are what the on-call scripts call.  They do not compute
anything themselves: they read and write through the running duty entry so the
ledger stays the single record of what the duty team saw and when.

Commands:

``enrol``      freeze replicas, designated vouchers and watermarks (primary up)
``down``       declare the primary unreachable
``up``         probe the returning primary and start reconciliation
``reconcile``  prove per workspace, print the release/sealing decision
``confirm``    re-check a workspace confirmed watermark at a named revision
``status``     print the current per-workspace duty view
"""
import argparse
import json
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import enrol
from .codec import encode
from .errors import Problem


class Client:
    def __init__(self, base):
        self.base = base.rstrip('/')

    def call(self, method, path, body=None):
        raw = None if body is None else encode(body).encode('utf-8')
        request = Request(self.base + path, raw, {'Content-Type': 'application/json'},
                          method=method)
        try:
            with urlopen(request, timeout=10) as reply:
                return json.loads(reply.read())
        except HTTPError as exc:
            detail = exc.read().decode('utf-8', 'replace')
            raise Problem(f'{path} 返回 HTTP {exc.code}：{detail}') from exc
        except URLError as exc:
            raise Problem(f'值守入口不可达：{exc}') from exc


def describe(row):
    lines = [f"{row['workspace']} · 副本水位 {row['replica'].get('revision')} "
             f"锚点 {row['anchor']['revision']}@{row['anchor']['end']} "
             f"确认水位 {row['confirmed']['revision']}@{row['confirmed']['end']}"]
    for voucher in row['vouchers']:
        lines.append(f"  凭证 {voucher['change_ref']} {voucher['id'][:12]} "
                     f"水位 {voucher['revision']} 分钟 {voucher['end']} · "
                     f"离线复查 {voucher['offline_recompute']}")
    release = row['live_release']
    lines.append(f"  实时放行 {'允许' if release['allowed'] else '暂停'}"
                 + (f" · 原因 {', '.join(release['paused_reasons'])}"
                    if release['paused_reasons'] else ''))
    sealing = row['sealing']
    lines.append(f"  新封存 {'允许' if sealing['allowed'] else '暂停'}"
                 + (f" · 原因 {', '.join(sealing['paused_reasons'])}"
                    if sealing['paused_reasons'] else ''))
    if row.get('resume_evidence'):
        lines.append(f"  逐工作区恢复所需证据 · {'; '.join(row['resume_evidence'])}")
    return '\n'.join(lines)


def print_status(status):
    print(f"链状态 {status['link']['state']} · 模式 {status['mode']} "
          f"· 主站 {status['link'].get('primary')}")
    for row in status['workspaces']:
        print(describe(row))


def command_enrol(args):
    result = enrol.enrol(args.root, args.plan, args.primary, mode=args.mode)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def command_down(args):
    client = Client(args.url)
    client.call('POST', '/duty/v1/link/down', {})
    print_status(client.call('GET', '/duty/v1/status'))
    return 0


def command_up(args):
    client = Client(args.url)
    link = client.call('POST', '/duty/v1/link/up', {'primary': args.primary})
    print(f"探测到主站，实例标识 {link['link']['observed_site']}，进入核对。")
    result = client.call('POST', '/duty/v1/reconcile', {})
    print_reconcile(result)
    return 0


def command_reconcile(args):
    client = Client(args.url)
    print_reconcile(client.call('POST', '/duty/v1/reconcile', {}))
    return 0


def print_reconcile(result):
    print(f"链状态 {result['state']} · 可新封存 {result['sealing']} "
          f"· 可实时放行 {result['live_release']}")
    for row in result['workspaces']:
        state = '已核对' if row['reconciled'] else '未核对'
        print(f"  {row['workspace']} · {state} · 主站水位 {row['observed_revision']} "
              f"· 主站当前裁决 {row['latest_gate']}")
        if row['reasons']:
            print(f"    暂停原因 · {', '.join(row['reasons'])}")
        if row['resume_evidence']:
            print(f"    恢复所需证据 · {'; '.join(row['resume_evidence'])}")


def command_confirm(args):
    client = Client(args.url)
    result = client.call('POST', f"/duty/v1/workspaces/{args.workspace}/confirm",
                         {'revision': args.revision, 'end': args.end})
    print(f"{result['workspace']} 已确认水位 {result['confirmed_revision']} @ "
          f"{result['confirmed_end']} · 裁决 {result['gate']['state']} · "
          f"摘要 {result['confirmed_digest'][:12]}")
    return 0


def command_recover(args):
    """Re-check stale confirmed watermarks, then reconcile again.

    Only workspaces paused specifically because the confirmed watermark is
    stale are re-confirmed.  A workspace paused for instance mismatch, rewind
    or missing evidence is never silently cleared.
    """
    client = Client(args.url)
    status = client.call('GET', '/duty/v1/status')
    stale = [row for row in status['workspaces']
             if 'confirmed_watermark_stale' in row['live_release']['paused_reasons']]
    if not stale:
        print('没有因确认水位过期而暂停的工作区；直接重跑核对。')
    for row in stale:
        revision = row['confirmed']['observed_revision']
        if revision is None:
            print(f"{row['workspace']} 尚无观测水位，跳过确认。")
            continue
        result = client.call('POST', f"/duty/v1/workspaces/{row['workspace']}/confirm",
                             {'revision': revision, 'end': args.end or row['confirmed']['latest_end']})
        print(f"{result['workspace']} 已确认水位 {result['confirmed_revision']} @ "
              f"{result['confirmed_end']} · 裁决 {result['gate']['state']} · "
              f"摘要 {result['confirmed_digest'][:12]}")
    print()
    print_reconcile(client.call('POST', '/duty/v1/reconcile', {}))
    return 0


def command_status(args):
    print_status(Client(args.url).call('GET', '/duty/v1/status'))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='裕刻降级值守操作')
    sub = parser.add_subparsers(dest='command', required=True)

    enrol_parser = sub.add_parser('enrol', help='离线前登记')
    enrol_parser.add_argument('--root', type=Path, required=True)
    enrol_parser.add_argument('--plan', type=Path, required=True)
    enrol_parser.add_argument('--primary', required=True)
    enrol_parser.add_argument('--mode', default='recompute', choices=('recompute', 'download'))
    enrol_parser.set_defaults(run=command_enrol)

    down_parser = sub.add_parser('down', help='声明主站不可达')
    down_parser.add_argument('--url', required=True)
    down_parser.set_defaults(run=command_down)

    up_parser = sub.add_parser('up', help='主站端口恢复，开始核对')
    up_parser.add_argument('--url', required=True)
    up_parser.add_argument('--primary', required=True)
    up_parser.set_defaults(run=command_up)

    reconcile_parser = sub.add_parser('reconcile', help='重跑逐工作区核对')
    reconcile_parser.add_argument('--url', required=True)
    reconcile_parser.set_defaults(run=command_reconcile)

    confirm_parser = sub.add_parser('confirm', help='核对确认水位')
    confirm_parser.add_argument('--url', required=True)
    confirm_parser.add_argument('--workspace', required=True)
    confirm_parser.add_argument('--revision', type=int, required=True)
    confirm_parser.add_argument('--end', type=int, required=True)
    confirm_parser.set_defaults(run=command_confirm)

    status_parser = sub.add_parser('status', help='查看值守视图')
    status_parser.add_argument('--url', required=True)
    status_parser.set_defaults(run=command_status)

    recover_parser = sub.add_parser('recover', help='复核过期确认水位后重跑核对')
    recover_parser.add_argument('--url', required=True)
    recover_parser.add_argument('--end', type=int, default=None)
    recover_parser.set_defaults(run=command_recover)

    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except Problem as exc:
        print(f'错误：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
