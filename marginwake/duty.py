"""Downgraded duty entry.

The duty entry sits in front of two local replica instances while the primary
collection site is unreachable.  It never turns cached material into current
release authority.  A designated voucher is re-checked against the replica
history at its own revision, compared with the original packet digest and its
embedded report, and is always reported as historical evidence.

Two operating modes are provided:

``recompute``
    Designated packets are recomputed from replica history, so a replica whose
    revision number matches while its observations differ is detected.  Replica
    assessment at a known watermark is also available for review.
``download``
    Only captured, digest-checked material is served.  Offline assessment and
    recomputation are refused.

Reconnection is a per-workspace decision.  Enrolment records the primary
instance identity, an anchor watermark (revision, end, report digest), a
confirmed watermark (last reviewed revision, end, report digest) and the
designated vouchers.  A reconnect releases a workspace only after the duty
entry itself re-reads the primary and proves all of:

* the answering site identity matches the enrolled primary identity;
* the anchor report still reproduces the recorded digest;
* the primary is at or above the confirmed watermark, and a report at that
  watermark reproduces its recorded digest (otherwise the confirmation is
  stale or the history changed);
* the designated vouchers are still listed by the primary;
* the local replica reproduces the anchor digest at the anchor revision;
* the primary is not behind the anchor revision.

Release then additionally needs the primary current gate to allow it.
New sealing resumes once the workspace is reconciled; release resumes only
when the current gate also allows.
"""
import argparse
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from . import evidence, readings
from .codec import checksum, decode, encode
from .errors import Problem
from .report import compute
from .wire import integer, key, object_with

MODES = ('recompute', 'download')
PREFIX = '/duty/v1'
PRIMARY = '/api/margin/v1/workspaces'
MAX_BODY = 1024 * 1024
LOOPBACK = '127.0.0.1'
HOST = re.compile(r'(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?\Z', re.I)


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Ledger:
    """Single-writer JSON ledger with atomic replacement."""

    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / 'ledger.json'
        self.lock = threading.Lock()

    def read(self):
        if not self.path.is_file():
            raise Problem('值守侧尚未登记本地副本，请先执行登记', 404)
        return json.loads(self.path.read_text(encoding='utf-8'))

    def update(self, change):
        with self.lock:
            state = self.read()
            result = change(state)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(encode(state), encoding='utf-8')
            temporary.replace(self.path)
            return result

    def workspace(self, name):
        state = self.read()
        entry = state['workspaces'].get(name)
        if entry is None:
            raise Problem(f'值守副本未登记该工作区：{name}', 404)
        return state, entry


class DutyService:
    def __init__(self, root, mode='recompute'):
        if mode not in MODES:
            raise Problem('值守模式须为 recompute 或 download')
        self.root = Path(root)
        self.mode = mode
        self.ledger = Ledger(self.root)

    # ---- replica access -------------------------------------------------
    def _open(self, workspace):
        _, entry = self.ledger.workspace(workspace)
        path = self.root / entry['instance']
        if not path.is_file():
            raise Problem(f'本地副本缺失：{entry["instance"]}', 404)
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute('SELECT contract, revision FROM workspace WHERE id = ?',
                               (workspace,)).fetchone()
            if row is None:
                raise Problem(f'本地副本不含工作区 {workspace}', 404)
            site = conn.execute('SELECT id FROM site').fetchone()
            return {'conn': conn, 'site': site['id'] if site else None,
                    'contract': json.loads(row['contract']), 'revision': row['revision']}
        except BaseException:
            conn.close()
            raise

    def _report(self, workspace, revision, end):
        replica = self._open(workspace)
        try:
            contract = replica['contract']
            end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
            return compute(contract, readings.read(replica['conn'], workspace, revision),
                           revision, end)
        finally:
            replica['conn'].close()

    # ---- designated material -------------------------------------------
    def voucher(self, workspace, identity):
        _, entry = self.ledger.workspace(workspace)
        for voucher in entry.get('vouchers', []):
            if voucher['id'] == identity:
                path = self.root / voucher['file']
                if not path.is_file():
                    raise Problem('值守侧未保存该凭证原文', 404)
                return voucher, json.loads(path.read_text(encoding='utf-8'))
        raise Problem('该凭证未登记为值守可读材料', 404)

    def download(self, workspace, identity):
        voucher, packet = self.voucher(workspace, identity)
        if packet.get('id') != identity or checksum(packet) != voucher['packet_digest']:
            raise Problem('值守侧保存的凭证原文与其登记摘要不一致', 409)
        return packet

    def verify(self, workspace, packet):
        if self.mode != 'recompute':
            raise Problem('当前值守模式只开放已验证材料下载，不做离线复算', 403)
        if not isinstance(packet, dict) or not isinstance(packet.get('id'), str):
            raise Problem('复算请求须包含完整发布凭证')
        try:
            voucher, _ = self.voucher(workspace, packet['id'])
        except Problem as exc:
            if exc.status == 404:
                return self._refuse(workspace, packet, 'not_designated',
                                    '该凭证未登记为本工作区的值守可读材料；'
                                    '数字相同不能替代本工作区封存的原文')
            raise
        if packet['id'] != voucher['id'] or checksum(packet) != voucher['packet_digest']:
            return self._refuse(workspace, packet, 'not_original',
                                '提交内容不是值守登记的凭证原文，原摘要不匹配')
        replica = self._open(workspace)
        try:
            try:
                evidence.validate(packet, workspace, replica['revision'])
            except Problem as exc:
                return self._refuse(workspace, packet, 'packet_invalid', str(exc))
            if packet['revision'] > replica['revision']:
                return self._refuse(workspace, packet, 'replica_behind',
                                    f'本地副本停在水位 {replica["revision"]}，'
                                    f'凭证水位 {packet["revision"]} 的读取要等待主站')
        finally:
            replica['conn'].close()
        report = self._report(workspace, packet['revision'], packet['end'])
        expected = evidence.build(packet['change_ref'], report)
        if expected['id'] != packet['id']:
            return self._refuse(workspace, packet, 'content_diverged',
                                '本地副本在同一水位号上的观测内容与封存时不同；'
                                '数字相同不能替代原摘要和原报告', recomputed=report)
        return {'valid': True, 'authority': 'historical', 'workspace': workspace,
                'digest': packet['id'], 'original_report_digest': packet['digest'],
                'recomputed_report_digest': checksum(report),
                'revision': packet['revision'], 'end': packet['end'], 'report': report,
                'release': {'allowed': False, 'reasons': ['offline_history_only'],
                            'detail': '离线复算只证明原凭证未被改动，不代表当前放行'}}

    @staticmethod
    def _refuse(workspace, packet, reason, detail, recomputed=None):
        result = {'valid': False, 'reason': reason, 'detail': detail, 'workspace': workspace,
                  'authority': 'none', 'digest': packet.get('id'),
                  'original_report_digest': packet.get('digest'),
                  'release': {'allowed': False, 'reasons': ['offline_unverified'],
                              'detail': '凭证未能在本地副本上按原摘要复算'}}
        if recomputed is not None:
            result['recomputed_report_digest'] = checksum(recomputed)
            result['replica_report'] = recomputed
        return result

    # ---- offline reads --------------------------------------------------
    def assessment(self, workspace, end, revision=None):
        if self.mode != 'recompute':
            raise Problem('当前值守模式只开放已验证材料下载，不做离线核算', 403)
        replica = self._open(workspace)
        try:
            at = replica['revision'] if revision is None else integer(revision, '观测水位', 0, 10_000_000)
            if at > replica['revision']:
                raise Problem(f'本地副本停在水位 {replica["revision"]}，'
                              f'水位 {at} 的读取要等待主站', 409)
            contract = replica['contract']
            end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
            report = compute(contract, readings.read(replica['conn'], workspace, at), at, end)
            site = replica['site']
        finally:
            replica['conn'].close()
        state, _ = self.ledger.workspace(workspace)
        return {'authority': 'historical', 'workspace': workspace,
                'replica': {'site': site, 'revision': at},
                'link_state': state['link']['state'], 'report': report,
                'release': {'allowed': False, 'reasons': ['offline_replay'],
                            'detail': '离线副本的核算只用于复查历史材料，当前放行须待主站确认'}}

    # ---- primary reads --------------------------------------------------
    @staticmethod
    def _site_of(url):
        try:
            with urlopen(Request(url.rstrip('/') + PRIMARY), timeout=3) as reply:
                reply.read()
                return reply.headers.get('X-Marginwake-Site')
        except (URLError, OSError):
            return None

    @staticmethod
    def _primary_get(url, suffix):
        try:
            with urlopen(Request(url.rstrip('/') + PRIMARY + suffix), timeout=5) as reply:
                return json.loads(reply.read())
        except HTTPError as exc:
            raise Problem(f'主站读取失败：{suffix}：HTTP {exc.code}', 503) from exc
        except (URLError, OSError, ValueError) as exc:
            raise Problem(f'主站读取失败：{suffix}：{exc}', 503) from exc

    # ---- link lifecycle -------------------------------------------------
    def link_down(self):
        def change(state):
            state['link']['state'] = 'down'
            state['link']['changed'] = now()
            for entry in state['workspaces'].values():
                entry['reconciled'] = False
                entry['reasons'] = ['link_down']
            return dict(state['link'])
        return self.ledger.update(change)

    def link_up(self, url):
        identity = self._site_of(url)
        if identity is None:
            raise Problem('主站不可达，保持离线', 503)

        def change(state):
            state['link'].update({'state': 'reconciling', 'primary': url.rstrip('/'),
                                  'observed_site': identity, 'changed': now()})
            for entry in state['workspaces'].values():
                entry['reconciled'] = False
                entry['reasons'] = (['reconcile_pending'] if identity == entry['primary']['site']
                                    else ['instance_mismatch'])
            return dict(state['link'])
        return self.ledger.update(change)

    def reconcile(self):
        state = self.ledger.read()
        link = state['link']
        if link['state'] not in ('reconciling', 'live'):
            raise Problem('尚未声明主站可达，请先执行重联探测', 409)
        url = link['primary']
        identity = self._site_of(url)
        if identity is None:
            raise Problem('主站不可达，保持离线', 503)
        rows = [self._reconcile_one(url, identity, name, entry)
                for name, entry in sorted(state['workspaces'].items())]

        def change(document):
            document['link'].update({'observed_site': identity, 'changed': now()})
            for row in rows:
                stored = document['workspaces'][row['workspace']]
                stored['reconciled'] = row['reconciled']
                stored['reasons'] = row['reasons']
                stored['resume_evidence'] = row['resume_evidence']
                for field in ('latest_gate', 'latest_end', 'latest_digest',
                              'confirmed_digest', 'observed_revision'):
                    if row.get(field) is not None:
                        stored['primary'][field] = row[field]
            live = all(row['site_matches'] and row['reconciled'] for row in rows)
            document['link']['state'] = 'live' if live else 'reconciling'
            return {'state': document['link']['state'], 'workspaces': rows,
                    'sealing': [row['workspace'] for row in rows if row['reconciled']],
                    'live_release': [row['workspace'] for row in rows
                                     if row['reconciled'] and row['latest_gate'] == 'allow']}
        return self.ledger.update(change)

    def _reconcile_one(self, url, identity, name, entry):
        recorded = entry['primary']
        reasons, resume = [], []
        site_matches = recorded['site'] == identity
        if not site_matches:
            reasons.append('instance_mismatch')
            resume.append('primary_instance:' + recorded['site'])
        try:
            details = self._primary_get(url, f'/{name}')
            observed_revision = details['revision']
            listed = [row['id'] for row in details['evidence']]
            anchor = self._primary_get(
                url, f'/{name}/assessment?end={recorded["anchor_end"]}&revision={recorded["anchor_revision"]}')
            try:
                confirmed = self._primary_get(
                    url, f'/{name}/assessment?end={recorded["confirmed_end"]}'
                         f'&revision={recorded["confirmed_revision"]}')
            except Problem:
                confirmed = None
            try:
                latest = self._primary_get(
                    url, f'/{name}/assessment?end={recorded["latest_end"]}&revision={observed_revision}')
            except Problem:
                latest = None
        except Problem as exc:
            reasons.append('primary_read_failed')
            resume.append(str(exc))
            return {'workspace': name, 'reconciled': False, 'reasons': reasons,
                    'resume_evidence': resume, 'site_matches': site_matches,
                    'latest_gate': None, 'latest_end': None, 'latest_digest': None,
                    'confirmed_digest': None, 'observed_revision': None}
        confirmed_digest = checksum(confirmed) if confirmed is not None else None
        if checksum(anchor) != recorded['anchor_digest']:
            reasons.append('history_changed')
            resume.append(f'primary_anchor_revision={recorded["anchor_revision"]}')
        if observed_revision > recorded['confirmed_revision']:
            reasons.append('confirmed_watermark_stale')
            resume.append(f'primary_now_at_revision={observed_revision};'
                          f'recheck_end={recorded["confirmed_end"]}')
        elif observed_revision < recorded['confirmed_revision']:
            reasons.append('primary_rewound')
            resume.append(f'primary_revision>={recorded["confirmed_revision"]}')
        elif confirmed_digest is not None and confirmed_digest != recorded['confirmed_digest']:
            reasons.append('confirmed_watermark_changed')
            resume.append(f'primary_confirmed_end={recorded["confirmed_end"]}')
        for voucher in entry.get('vouchers', []):
            if voucher['id'] not in listed:
                reasons.append('evidence_missing')
                resume.append('voucher:' + voucher['id'])
        if observed_revision < recorded['anchor_revision']:
            reasons.append('primary_behind_anchor')
            resume.append(f'primary_revision>={recorded["anchor_revision"]}')
        local = self._replica_anchor(name, recorded)
        if local['state'] != 'aligned':
            reasons.append('replica_' + local['state'])
            resume.append(local['detail'])
        latest_gate = latest['gate']['state'] if latest else None
        reconciled = not reasons
        return {'workspace': name, 'reconciled': reconciled, 'reasons': reasons,
                'resume_evidence': resume, 'site_matches': site_matches,
                'latest_gate': latest_gate, 'latest_end': latest['end'] if latest else None,
                'latest_digest': checksum(latest) if latest else None,
                'confirmed_digest': confirmed_digest,
                'observed_revision': observed_revision}

    def _replica_anchor(self, name, recorded):
        replica = self._open(name)
        try:
            if replica['revision'] < recorded['anchor_revision']:
                return {'state': 'behind',
                        'detail': f'本地副本水位 {replica["revision"]} 低于锚点 '
                                  f'{recorded["anchor_revision"]}，需用主站快照重铺'}
            report = compute(replica['contract'],
                             readings.read(replica['conn'], name, recorded['anchor_revision']),
                             recorded['anchor_revision'], recorded['anchor_end'])
            if checksum(report) != recorded['anchor_digest']:
                return {'state': 'history_divergent',
                        'detail': '本地副本无法复现主站锚点报告，需用主站快照重铺'}
            return {'state': 'aligned', 'detail': '本地副本按锚点水位复现主站报告'}
        finally:
            replica['conn'].close()

    def confirm(self, workspace, body):
        """Re-check the confirmed watermark for one workspace at a named revision.

        The on-call reviewer names a primary revision and end minute; the entry
        reads that report from the primary and records its digest as the new
        confirmed watermark.  It refuses while the primary reports newer
        observations than the named revision, because then the confirmation
        would be stale on arrival.
        """
        object_with(body, 'revision end', '确认水位')
        revision = integer(body['revision'], '确认水位', 1)
        end = integer(body['end'], '确认结束分钟', 1)
        state, entry = self.ledger.workspace(workspace)
        link = state['link']
        if link['state'] not in ('reconciling', 'live'):
            raise Problem('主站尚未恢复，无法核对确认水位', 409)
        details = self._primary_get(link['primary'], f'/{workspace}')
        if revision != details['revision']:
            raise Problem(f'主站当前水位为 {details["revision"]}，与确认水位 {revision} 不符；'
                          '请按当前水位重新核算确认', 409)
        report = self._primary_get(
            link['primary'], f'/{workspace}/assessment?end={end}&revision={revision}')

        def change(document):
            record = document['workspaces'][workspace]['primary']
            record.update({'confirmed_revision': revision, 'confirmed_end': end,
                           'confirmed_digest': checksum(report), 'latest_gate': report['gate']['state'],
                           'latest_end': end})
            document['link']['changed'] = now()
            return {'workspace': workspace, 'confirmed_revision': revision, 'confirmed_end': end,
                    'confirmed_digest': checksum(report), 'gate': report['gate']}
        return self.ledger.update(change)

    # ---- status ---------------------------------------------------------
    def status(self):
        state = self.ledger.read()
        link = state['link']
        rows = [self._workspace_status(name, entry, link)
                for name, entry in sorted(state['workspaces'].items())]
        return {'mode': self.mode, 'link': link,
                'offline': {'recompute': self.mode == 'recompute',
                            'download_only': self.mode == 'download'},
                'workspaces': rows,
                'live_release': [row['workspace'] for row in rows
                                 if row['live_release']['allowed']],
                'sealing': [row['workspace'] for row in rows if row['sealing']['allowed']]}

    def _workspace_status(self, workspace, entry, link):
        try:
            replica = self._open(workspace)
            replica_view = {'site': replica['site'], 'revision': replica['revision']}
            replica['conn'].close()
        except Problem as exc:
            replica_view = {'revision': None, 'error': str(exc)}
        vouchers = [self._voucher_status(workspace, voucher, replica_view)
                    for voucher in entry.get('vouchers', [])]
        state = link['state']
        reasons = []
        if entry.get('reconciled') is not True:
            reasons.extend(entry.get('reasons') or ['not_reconciled'])
        latest_gate = entry['primary'].get('latest_gate')
        if entry.get('reconciled') is True and latest_gate is not None and latest_gate != 'allow':
            reasons.append('primary_' + latest_gate)
        # A reconciled workspace keeps its own decision even when a sibling is
        # still reconciling: the link state only gates before any proof is made.
        release = {'allowed': entry.get('reconciled') is True
                   and latest_gate == 'allow' and not entry.get('reasons'),
                   'paused_reasons': reasons or ([] if state in ('live', 'reconciling')
                                                 else ['link_' + state])}
        sealing_reasons = [reason for reason in reasons if not reason.startswith('primary_')]
        sealing = {'allowed': entry.get('reconciled') is True and not entry.get('reasons'),
                   'paused_reasons': sealing_reasons or ([] if state in ('live', 'reconciling')
                                                        else ['link_' + state])}
        return {'workspace': workspace, 'replica': replica_view,
                'anchor': {'revision': entry['primary']['anchor_revision'],
                           'end': entry['primary']['anchor_end'],
                           'digest': entry['primary']['anchor_digest'],
                           'primary_site': entry['primary']['site']},
                'confirmed': {'revision': entry['primary']['confirmed_revision'],
                              'end': entry['primary']['confirmed_end'],
                              'digest': entry['primary']['confirmed_digest'],
                              'observed_revision': entry['primary'].get('observed_revision'),
                              'latest_end': entry['primary'].get('latest_end'),
                              'latest_gate': latest_gate},
                'vouchers': vouchers,
                'live_release': release, 'sealing': sealing,
                'resume_evidence': entry.get('resume_evidence') or []}

    def _voucher_status(self, workspace, voucher, replica_view):
        base = {'id': voucher['id'], 'change_ref': voucher.get('change_ref'),
                'revision': voucher.get('revision'), 'end': voucher.get('end'),
                'report_digest': voucher.get('report_digest')}
        try:
            self.download(workspace, voucher['id'])
        except Problem as exc:
            return {**base, 'offline_recompute': 'material_missing', 'detail': str(exc)}
        if self.mode != 'recompute':
            return {**base, 'offline_recompute': 'disabled_by_mode',
                    'detail': '下载模式只校验所存文件摘要，不能按副本重算报告'}
        if 'error' in replica_view:
            return {**base, 'offline_recompute': 'replica_unavailable',
                    'detail': replica_view['error']}
        if voucher.get('revision') is not None and voucher['revision'] > replica_view['revision']:
            return {**base, 'offline_recompute': 'await_primary',
                    'detail': f'本地副本停在水位 {replica_view["revision"]}，'
                              f'凭证水位 {voucher["revision"]} 的读取要等待主站'}
        outcome = self.verify(workspace, self.download(workspace, voucher['id']))
        return {**base, 'offline_recompute': 'valid' if outcome['valid'] else outcome['reason'],
                'detail': outcome.get('detail'), 'authority': outcome.get('authority')}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def do_GET(self):
        self.respond('GET')

    def do_POST(self):
        self.respond('POST')

    def respond(self, method):
        try:
            if not HOST.fullmatch(self.headers.get('Host', '')):
                raise Problem('请通过本机环回地址访问值守入口', 403)
            target = urlsplit(self.path)
            if target.netloc or target.scheme:
                raise Problem('请求地址无效')
            body = self.read_body() if method == 'POST' else None
            result, status, attachment, headers = route(self.server.service, method,
                                                        target.path, target.query, body)
            self.reply(status, result, attachment, headers)
        except Problem as exc:
            self.reply(exc.status, {'error': str(exc)})
        except (ValueError, TimeoutError):
            self.reply(400, {'error': '请求格式错误或读取超时'})
        except (BrokenPipeError, ConnectionResetError):
            return

    def read_body(self):
        if self.headers.get_content_type() != 'application/json':
            raise Problem('请使用 application/json 提交', 415)
        try:
            count = int(self.headers.get('Content-Length') or 0)
        except ValueError as exc:
            raise Problem('请求需要唯一的内容长度', 411) from exc
        if not 0 < count <= MAX_BODY:
            raise Problem('请求体为空或超过 1 MiB', 413)
        return decode(self.rfile.read(count))

    def reply(self, status, outcome, attachment=None, headers=None):
        payload = encode(outcome).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if attachment:
            self.send_header('Content-Disposition', f'attachment; filename="{attachment}"')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def route(service, method, path, query, body):
    if path == PREFIX + '/status' and method == 'GET':
        return service.status(), 200, None, None
    if path == PREFIX + '/link/down' and method == 'POST':
        return {'link': service.link_down()}, 200, None, None
    if path == PREFIX + '/link/up' and method == 'POST':
        object_with(body, 'primary', '重联请求')
        url = body['primary']
        if not isinstance(url, str) or not url.startswith('http://127.0.0.1:'):
            raise Problem('主站地址须为本机环回 HTTP 地址')
        return {'link': service.link_up(url)}, 200, None, None
    if path == PREFIX + '/reconcile' and method == 'POST':
        return service.reconcile(), 200, None, None
    prefix = PREFIX + '/workspaces/'
    if not path.startswith(prefix):
        raise Problem('入口不存在', 404)
    parts = path[len(prefix):].split('/')
    workspace, action = parts[0], '/'.join(parts[1:])
    key(workspace, '工作区标识')
    if action.startswith('evidence/') and method == 'GET':
        identity = action[len('evidence/'):]
        packet = service.download(workspace, identity)
        return packet, 200, f'marginwake-{identity}.json', {
            'X-Marginwake-Authority': 'historical_designated_material'}
    if len(parts) == 2 and parts[1] == 'confirm' and method == 'POST':
        return service.confirm(workspace, body), 200, None, None
    if len(parts) == 2 and parts[1] == 'assessment' and method == 'GET':
        values = parse_qs(query, keep_blank_values=True, max_num_fields=8)
        if 'end' not in values or not set(values) <= {'end', 'revision'}:
            raise Problem('查询字段缺失或无法识别')
        end = int(values['end'][0])
        revision = int(values['revision'][0]) if 'revision' in values else None
        return service.assessment(workspace, end, revision), 200, None, None
    if len(parts) == 2 and parts[1] == 'verify' and method == 'POST':
        return service.verify(workspace, body), 200, None, None
    raise Problem('入口不存在', 404)


def listen(service, port):
    server = ThreadingHTTPServer((LOOPBACK, port), Handler)
    server.service = service
    return server


def main():
    parser = argparse.ArgumentParser(description='裕刻降级值守入口')
    parser.add_argument('--root', type=Path, required=True, help='值守登记与本地副本目录')
    parser.add_argument('--mode', choices=MODES, default='recompute', help='值守模式')
    parser.add_argument('--port', type=int, default=8737)
    parser.add_argument('--offline', action='store_true',
                        help='启动时直接声明主站不可达（断连脚本使用）')
    args = parser.parse_args()
    service = DutyService(args.root, args.mode)
    if args.offline:
        service.link_down()
    with listen(service, args.port) as server:
        print(f'裕刻值守 · http://127.0.0.1:{server.server_port} · 模式 {args.mode}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
