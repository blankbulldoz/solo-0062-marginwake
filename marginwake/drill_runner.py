"""Run the downgraded duty drill end to end.

Phases:

1. Enrol while the primary is still readable: frozen replicas, sealed vouchers,
   anchor and confirmed watermarks.
2. Take the primary down.  Exercise the offline entry: per-voucher recompute
   eligibility, cross-workspace digest mismatch, and the paused-release view.
2b. Compare the two offline methods on a deliberately diverged replica:
   recompute detects the same revision number carrying different observations;
   download-only serves the captured material without that detection.
3. Bring the primary back.  Exercise three reconnect states:
   * unconfirmed: same instance, newer observations above the confirmed
     watermark, so workspaces stay paused;
   * recovered_confirmed: re-check the confirmed watermark, then per-workspace
     live release;
   * old_instance: the port answers from a restored older copy.

The runner is a plain Python script rather than framework tests because the
project defers formal automated tests; it drives the real HTTP service.

Usage: python3 -m marginwake.drill_runner [--keep] [--folder DIR]
"""
import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import drill, duty, enrol
from .codec import encode
from .errors import Problem


class DutyProcess:
    def __init__(self, root, port, mode='recompute'):
        self.root = Path(root)
        self.port = port
        self.mode = mode
        self.process = None

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'marginwake.duty', '--root', str(self.root),
             '--mode', self.mode, '--port', str(self.port)],
            cwd=drill.ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={'PYTHONPATH': str(drill.ROOT), 'PATH': '/usr/bin:/bin'})
        for _ in range(400):
            try:
                urlopen(Request(self.url('/duty/v1/status')), timeout=1).read()
                return self
            except (URLError, OSError):
                time.sleep(0.05)
        raise Problem('值守入口未能启动', 503)

    def stop(self):
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None

    def url(self, suffix=''):
        return f'http://127.0.0.1:{self.port}' + suffix

    def call(self, method, path, body=None, expected=200):
        raw = None if body is None else encode(body).encode('utf-8')
        request = Request(self.url(path), raw, {'Content-Type': 'application/json'}, method=method)
        try:
            reply = urlopen(request, timeout=10)
        except HTTPError as exc:
            reply = exc
        with reply:
            payload = reply.read()
            if reply.status != expected:
                raise Problem(f'值守 {path} 期望 {expected}，实际 {reply.status}：{payload[:200]!r}')
            return json.loads(payload) if reply.headers.get_content_type() == 'application/json' else payload


def require(condition, message):
    if not condition:
        raise Problem(message)


def section(title):
    print(f'\n== {title} ==')


def summary(status):
    for row in status['workspaces']:
        vouchers = {v['id'][:8]: v['offline_recompute'] for v in row['vouchers']}
        print(f"  {row['workspace']}: replica rev {row['replica'].get('revision')} "
              f"anchor {row['anchor']['revision']} confirmed {row['confirmed']['revision']} "
              f"vouchers {vouchers} release={row['live_release']['allowed']} "
              f"sealing={row['sealing']['allowed']}")
        if row['live_release']['paused_reasons']:
            print(f"    paused: {row['live_release']['paused_reasons']}")


def phase_offline(folder, duty_proc, sealed):
    section('阶段 2 · 离线值守：按工作区复查指定凭证')
    status = duty_proc.call('GET', '/duty/v1/status')
    print('  链状态:', status['link']['state'], '模式:', status['mode'])
    summary(status)
    rows = {row['workspace']: row for row in status['workspaces']}
    require(rows['eastreach']['live_release']['allowed'] is False, '离线时不应放行')
    require(rows['eastreach']['sealing']['allowed'] is False, '离线时不应新封存')
    for workspace in ('eastreach', 'northgate'):
        for voucher in rows[workspace]['vouchers']:
            require(voucher['offline_recompute'] == 'valid',
                    f'{workspace} 的凭证应可在离线副本上复算')

    section('离线复算 · 同一封存凭证必须用原摘要和原报告核对')
    voucher = rows['eastreach']['vouchers'][0]
    packet = duty_proc.call('GET', f"/duty/v1/workspaces/eastreach/evidence/{voucher['id']}")
    require(packet['id'] == voucher['id'], '下载内容须与登记标识一致')
    result = duty_proc.call('POST', '/duty/v1/workspaces/eastreach/verify', packet)
    require(result['valid'] is True and result['authority'] == 'historical', '原凭证应复算通过')
    require(result['release']['allowed'] is False, '离线复算不得放行')
    tampered = json.loads(json.dumps(packet))
    tampered['report']['gate']['state'] = 'hold'
    refused = duty_proc.call('POST', '/duty/v1/workspaces/eastreach/verify', tampered)
    require(refused['valid'] is False and refused['reason'] == 'not_original', '篡改内容不应复算通过')

    section('同数字、不同工作区历史：跨工作区凭证不得冒充')
    cross = duty_proc.call('POST', '/duty/v1/workspaces/northgate/verify', packet, expected=200)
    require(cross['valid'] is False, '跨工作区提交原凭证不应通过')
    north_packet = duty_proc.call(
        'GET', f"/duty/v1/workspaces/northgate/evidence/{rows['northgate']['vouchers'][0]['id']}")
    for name, document in (('eastreach', packet), ('northgate', north_packet)):
        budget = document['report']['windows']['budget']
        print(f"  {name} 封存分钟 60 · 剩余预算 {budget['remaining_low']} · "
              f"覆盖 {budget['covered_minutes']}/{budget['required_minutes']} · "
              f"报告摘要 {document['digest'][:12]}")
    require(packet['report']['windows']['budget']['remaining_low']
            == north_packet['report']['windows']['budget']['remaining_low']
            and packet['digest'] != north_packet['digest'],
            '两工作区应同为 36.0 但原摘要不同')
    swapped = duty_proc.call('POST', '/duty/v1/workspaces/northgate/verify', packet, expected=200)
    require(swapped['valid'] is False and swapped['reason'] == 'not_designated',
            '东岸凭证不得在北岸冒充')

    section('离线核算：只作历史复查，不放行')
    replay = duty_proc.call('GET', '/duty/v1/workspaces/eastreach/assessment?end=60')
    require(replay['report']['gate']['state'] == 'allow', '副本在 60 分钟应为放行口径')
    require(replay['release']['allowed'] is False and replay['authority'] == 'historical',
            '离线核算不得成为当前放行')
    waiting = duty_proc.call('GET', '/duty/v1/workspaces/northgate/assessment?end=64&revision=2',
                             expected=409)
    print('  等待主站:', waiting['error'])


def phase_modes(folder, duty_root):
    """Compare the two offline modes on a deliberately diverged replica."""
    diverged = folder / 'diverged'
    shutil.copytree(duty_root, diverged)
    conn = sqlite3.connect(diverged / 'replicas' / 'eastreach.sqlite', isolation_level=None)
    try:
        conn.execute('UPDATE reading SET bad = bad + 120 '
                     'WHERE workspace = ? AND source = ? AND tick = ?', ('eastreach', 'west', 60))
    finally:
        conn.close()
    results = {}
    for mode in ('recompute', 'download'):
        probe = DutyProcess(diverged, drill.free_port(), mode).start()
        try:
            status = probe.call('GET', '/duty/v1/status')
            row = next(item for item in status['workspaces']
                       if item['workspace'] == 'eastreach')
            voucher = row['vouchers'][0]
            try:
                packet = probe.call('GET', f"/duty/v1/workspaces/eastreach/evidence/{voucher['id']}")
                verifies = probe.call('POST', '/duty/v1/workspaces/eastreach/verify', packet)
            except Problem as exc:
                verifies = {'valid': None, 'reason': 'endpoint_refused', 'detail': str(exc)}
            offline = probe.call('GET', '/duty/v1/workspaces/eastreach/assessment?end=60',
                                 expected=403) if mode == 'download' else None
            results[mode] = {
                'voucher_recompute': voucher['offline_recompute'],
                'can_download': True,
                'verify': verifies,
                'offline_assessment': offline,
                'release': row['live_release'],
            }
        finally:
            probe.stop()
    for mode, view in results.items():
        print(f"  [{mode}] 凭证状态 {view['voucher_recompute']} "
              f"复算 {view['verify'].get('valid')} 原因 {view['verify'].get('reason')}")
        print(f"          离线核算 {'拒绝' if view['offline_assessment'] else '可用'} "
              f"放行 {view['release']['allowed']}")
    require(results['recompute']['voucher_recompute'] == 'content_diverged',
            'recompute 模式应发现同水位号内容被改写')
    require(results['download']['voucher_recompute'] == 'disabled_by_mode',
            'download 模式不重算，只校验所存摘要')
    require(results['recompute']['verify'].get('valid') is False,
            'recompute 模式应拒绝内容不符的副本')
    require(results['download']['offline_assessment'] is not None,
            'download 模式应拒绝离线核算')
    for view in results.values():
        require(view['release']['allowed'] is False, '两种模式都不得放行')


def phase_unconfirmed(folder, plane, duty_proc):
    section('阶段 3a · 端口恢复：哪些证据已过、为何仍暂停')
    status = duty_proc.call('GET', '/duty/v1/status')
    require(status['link']['state'] == 'reconciling', '未核对前应为核对中')
    summary(status)
    for row in status['workspaces']:
        reasons = row['live_release']['paused_reasons']
        require(row['live_release']['allowed'] is False, '未核对确认水位不得放行')
        require('confirmed_watermark_stale' in reasons, '应指出确认水位过期')
        require('instance_mismatch' not in reasons and 'history_changed' not in reasons,
                '实例与锚点应已通过，只剩确认水位一项')
        for voucher in row['vouchers']:
            require(voucher['offline_recompute'] == 'valid', '指定凭证仍应可离线复查')
        print(f"  {row['workspace']} 已通过 · 实例一致、锚点复现、凭证在列、副本锚点对齐 "
              f"· 仍待复核 · 确认水位 {row['confirmed']['revision']} 已落后于主站 "
              f"{row['confirmed']['observed_revision']}")


def phase_recovered(folder, duty_proc, sealed):
    section('阶段 3b · 同一实例、锚点与确认水位复现：逐工作区恢复')
    status = duty_proc.call('GET', '/duty/v1/status')
    summary(status)
    lives = [row['workspace'] for row in status['workspaces'] if row['live_release']['allowed']]
    print('  恢复放行的工作区:', lives)
    require(lives, '至少一个工作区应恢复实时放行')


def phase_old_instance(folder, duty_proc):
    status = duty_proc.call('GET', '/duty/v1/status')
    summary(status)
    for row in status['workspaces']:
        require(row['live_release']['allowed'] is False, '旧实例不得放行')
        require(row['live_release']['paused_reasons'], '旧实例应说明暂停原因')


def main(argv=None):
    parser = argparse.ArgumentParser(description='裕刻降级值守演练')
    parser.add_argument('--folder', type=Path, help='演练使用的工作目录（默认临时目录）')
    parser.add_argument('--keep', action='store_true', help='演练后保留工作目录')
    args = parser.parse_args(argv)
    folder = Path(args.folder or tempfile.mkdtemp(prefix='marginwake-drill-'))
    if args.folder:
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
    primary_port = drill.free_port()
    duty_port = drill.free_port()
    primary = None
    duty_process = None
    try:
        section('阶段 1 · 离线前登记：本地副本、指定凭证、锚点水位')
        primary, plan_path, sealed = drill.prepare(folder, primary_port)
        duty_root = folder / 'duty'
        enrolment = enrol.enrol(duty_root, plan_path, primary.url())
        print('  主站实例:', enrolment['primary_site'][:12], '工作区:', enrolment['workspaces'])
        summary(duty.DutyService(duty_root, 'recompute').status())

        section('阶段 1b · 主站继续采集（离线期间新增观测）')
        for workspace in drill.WORKSPACES:
            drill.new_history(primary, workspace)
        primary.stop()
        primary = None

        duty_process = DutyProcess(duty_root, duty_port).start()
        duty_process.call('POST', '/duty/v1/link/down', {})
        phase_offline(folder, duty_process, sealed)

        section('阶段 2b · 两种离线办法对比：recompute / download')
        phase_modes(folder, duty_root)

        section('阶段 3 · 主站端口恢复')
        primary = drill.Primary(folder / 'primary', primary_port).start()
        link = duty_process.call('POST', '/duty/v1/link/up', {'primary': primary.url()})
        print('  探测结果:', link['link']['state'], '实例:', link['link']['observed_site'][:12])

        section('阶段 3a · 核对（最近确认水位尚未复核）')
        result = duty_process.call('POST', '/duty/v1/reconcile', {})
        print('  核对后链状态:', result['state'], '可封存:', result['sealing'], '可放行:', result['live_release'])
        phase_unconfirmed(folder, plan_path, duty_process)

        section('阶段 3b · 只复核一个工作区：恢复逐工作区生效')
        rows = {row['workspace']: row for row in status_rows(primary)}
        confirmed = duty_process.call(
            'POST', '/duty/v1/workspaces/northgate/confirm',
            {'revision': rows['northgate']['revision'],
             'end': rows['northgate']['confirmed_end']})
        print(f"  northgate 确认水位 {confirmed['confirmed_revision']} "
              f"@ {confirmed['confirmed_end']} gate={confirmed['gate']['state']}")
        result = duty_process.call('POST', '/duty/v1/reconcile', {})
        print('  核对后链状态:', result['state'], '可放行:', result['live_release'])
        status = duty_process.call('GET', '/duty/v1/status')
        for row in status['workspaces']:
            print(f"  {row['workspace']}: 放行={row['live_release']['allowed']} "
                  f"暂停={row['live_release']['paused_reasons']}")
        allowed = {row['workspace']: row['live_release']['allowed']
                   for row in status['workspaces']}
        require(allowed['northgate'] is True and allowed['eastreach'] is False,
                '只复核一个工作区时，只应恢复该工作区')

        section('阶段 3c · 复核其余工作区后全部恢复')
        confirmed = duty_process.call(
            'POST', '/duty/v1/workspaces/eastreach/confirm',
            {'revision': rows['eastreach']['revision'],
             'end': rows['eastreach']['confirmed_end']})
        print(f"  eastreach 确认水位 {confirmed['confirmed_revision']} "
              f"@ {confirmed['confirmed_end']} gate={confirmed['gate']['state']}")
        result = duty_process.call('POST', '/duty/v1/reconcile', {})
        print('  核对后链状态:', result['state'], '可放行:', result['live_release'])
        phase_recovered(folder, duty_process, sealed)

        section('阶段 3d · 端口恢复但仍是旧实例')
        duty_process.call('POST', '/duty/v1/link/down', {})
        primary.stop()
        for label, keep_site in (('实例标识不同', False), ('实例标识相同、备份落后', True)):
            revision = drill.replica_revision('eastreach') if not keep_site else 2
            restored = drill.restored_old_instance(
                folder, revision, folder_name='restored-a' if not keep_site else 'restored-b',
                keep_site=keep_site)
            old = drill.Primary(restored.parent, primary_port).start()
            try:
                duty_process.call('POST', '/duty/v1/link/up', {'primary': old.url()})
                result = duty_process.call('POST', '/duty/v1/reconcile', {})
                print(f'  {label}: 链={result["state"]} 可放行={result["live_release"]}')
                for row in result['workspaces']:
                    print(f"    {row['workspace']}: reasons={row['reasons']} "
                          f"observed={row['observed_revision']} "
                          f"confirmed={row['confirmed_digest'] and row['confirmed_digest'][:8]}")
                phase_old_instance(folder, duty_process)
            finally:
                old.stop()

        section('演练完成')
        print('  工作目录:', folder if args.keep else '(临时，已清理)')
        if args.keep:
            print('  保留目录:', folder)
        return 0
    finally:
        if duty_process is not None:
            duty_process.stop()
        if primary is not None:
            primary.stop()
        if not args.keep and not args.folder:
            shutil.rmtree(folder, ignore_errors=True)


def status_rows(primary):
    """Per-workspace current revision and the end minute to confirm."""
    rows = []
    for workspace, spec in drill.WORKSPACES.items():
        details = primary.call(f'/{workspace}')
        rows.append({'workspace': workspace, 'revision': details['revision'],
                     'confirmed_end': spec['latest_end']})
    return rows


if __name__ == '__main__':
    sys.exit(main())
