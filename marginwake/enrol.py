"""Enrolment for the offline duty entry.

Enrolment is the moment the duty team can still read the primary.  It copies
each local replica into the duty root with a consistent SQLite backup,
captures one primary snapshot per workspace (the anchor watermark report and
the latest report), records the primary instance identity, and designates the
sealed vouchers the duty team may read offline.

The anchor is the reconciliation witness: a report at a fixed (revision, end)
whose digest the primary must reproduce after reconnection.  The latest report
shows what the primary currently decides; it is written as observed material,
never as offline release authority.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from .codec import checksum, encode
from .errors import Problem

BASE = '/api/margin/v1/workspaces'


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _json(url, suffix):
    try:
        with urlopen(Request(url.rstrip('/') + BASE + suffix), timeout=5) as reply:
            return json.loads(reply.read())
    except Exception as exc:
        raise Problem(f'主站读取失败：{suffix}：{exc}', 503) from exc


def _site(url):
    try:
        with urlopen(Request(url.rstrip('/') + BASE), timeout=5) as reply:
            reply.read()
            identity = reply.headers.get('X-Marginwake-Site')
    except Exception as exc:
        raise Problem(f'主站读取失败：{exc}', 503) from exc
    if not identity:
        raise Problem('主站未返回实例标识，无法登记可核对的主站身份', 409)
    return identity


def _copy(source, target):
    origin = sqlite3.connect(f'file:{source}?mode=ro', uri=True)
    destination = sqlite3.connect(target)
    try:
        origin.backup(destination)
    finally:
        destination.close()
        origin.close()


def enrol(root, plan_path, primary, mode='recompute'):
    root = Path(root)
    plan = json.loads(Path(plan_path).read_text(encoding='utf-8'))
    identity = _site(primary)
    records = {}
    (root / 'replicas').mkdir(parents=True, exist_ok=True)
    (root / 'vouchers').mkdir(parents=True, exist_ok=True)
    for workspace in plan['workspaces']:
        name = workspace['id']
        source = Path(workspace['instance'])
        if not source.is_file():
            raise Problem(f'本地副本不存在：{source}', 404)
        local = sqlite3.connect(f'file:{source}?mode=ro', uri=True)
        local.row_factory = sqlite3.Row
        try:
            contract = json.loads(local.execute('SELECT contract FROM workspace WHERE id = ?',
                                                (name,)).fetchone()['contract'])
            revision = local.execute('SELECT revision FROM workspace WHERE id = ?',
                                     (name,)).fetchone()['revision']
            local_site = local.execute('SELECT id FROM site').fetchone()['id']
            del contract
        except (TypeError, AttributeError, sqlite3.Error) as exc:
            raise Problem(f'本地副本不含工作区 {name}：{exc}', 409) from exc
        finally:
            local.close()
        target = root / 'replicas' / f'{name}.sqlite'
        _copy(source, target)
        remote = _json(primary, f'/{name}')
        if remote['revision'] < revision:
            raise Problem(f'{name} 的本地副本水位 {revision} 高于主站 {remote["revision"]}；'
                          '主站已回退，登记已中止', 409)
        if not revision:
            raise Problem(f'{name} 的本地副本没有可比对的历史水位', 409)
        anchor = _json(primary, f'/{name}/assessment?end={workspace["anchor_end"]}&revision={revision}')
        confirmed_end = workspace['confirmed_end']
        confirmed = _json(primary, f'/{name}/assessment?end={confirmed_end}&revision={remote["revision"]}')
        latest = _json(primary, f'/{name}/assessment?end={workspace["latest_end"]}&revision={remote["revision"]}')
        vouchers = []
        for ref in workspace['vouchers']:
            packet = _json(primary, f'/{name}/evidence/{ref}')
            if packet.get('workspace') != name or packet.get('id') != ref:
                raise Problem(f'{name} 的凭证 {ref} 与主站返回不符', 409)
            if packet['revision'] > revision:
                raise Problem(f'{name} 的凭证 {ref} 水位 {packet["revision"]} 高于副本 {revision}', 409)
            if checksum({field: value for field, value in packet.items() if field != 'id'}) != ref:
                raise Problem(f'{name} 的凭证 {ref} 摘要不自洽', 409)
            if checksum(packet['report']) != packet['digest']:
                raise Problem(f'{name} 的凭证 {ref} 报告摘要不自洽', 409)
            path = root / 'vouchers' / f'{name}-{ref}.json'
            path.write_text(encode(packet), encoding='utf-8')
            vouchers.append({'id': ref, 'file': str(path.relative_to(root)),
                             'packet_digest': checksum(packet), 'change_ref': packet['change_ref'],
                             'revision': packet['revision'], 'end': packet['end'],
                             'report_digest': packet['digest']})
        records[name] = {
            'instance': str(target.relative_to(root)),
            'local_site': local_site,
            'primary': {'site': identity, 'anchor_revision': revision,
                        'anchor_end': workspace['anchor_end'],
                        'anchor_digest': checksum(anchor),
                        'confirmed_revision': remote['revision'],
                        'confirmed_end': confirmed_end,
                        'confirmed_digest': checksum(confirmed),
                        'latest_end': workspace['latest_end'],
                        'latest_gate': latest['gate']['state'],
                        'observed_revision': revision},
            'vouchers': vouchers,
            'alignment': 'aligned' if remote['revision'] == revision
            else f'replica_lags:{revision}/{remote["revision"]}',
            'reconciled': False,
            'reasons': ['not_reconciled'],
            'resume_evidence': [],
        }
    ledger = {'version': 1, 'enrolled': now(), 'mode': mode,
              'link': {'state': 'sealed_reference', 'primary': primary.rstrip('/'),
                       'observed_site': identity, 'changed': now()},
              'workspaces': records}
    root.mkdir(parents=True, exist_ok=True)
    (root / 'ledger.json').write_text(encode(ledger), encoding='utf-8')
    return {'enrolled': ledger['enrolled'], 'primary_site': identity,
            'workspaces': sorted(records), 'mode': mode}
