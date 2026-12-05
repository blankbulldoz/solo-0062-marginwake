"""Drill scenario for the downgraded duty entry.

Two local replicas are exercised in front of one primary collection site:

``eastreach``
    Its replica is one revision behind the primary (revision 2 of 4) and only
    received the two earliest batches.  The designated voucher is sealed at
    revision 2, which the replica can recompute.  The confirmed watermark, however,
    is taken at the primary's latest revision (4), which the replica cannot
    reach; while offline that read is reported as waiting for the primary.
``northgate``
    A different workspace history that lands on the same sealed numbers: at
    minute 60 the remaining budget and covered minutes are identical to
    ``eastreach`` (36.0 / 36.0 / 120), but the observation content differs
    (the east tick-60 counters differ, later batches continue differently).
    The full report digest differs even though the headline numbers match.  A
    sealed voucher copied from one workspace must therefore not be accepted
    by the other.

The primary keeps collecting while the duty team is offline.  After the port
returns it can be in one of three transitional states:

``recovered_confirmed``
    Same instance identity, anchor and confirmed reports reproduce their
    recorded digests, designated vouchers still listed.  This is the release
    drill: live release resumes per workspace whose current gate allows it.
``unconfirmed``
    Same instance and anchor, but newer observations arrived after the captured
    confirmed watermark, so the confirmed watermark must be re-checked before
    live release resumes even though the anchor still matches.
``old_instance``
    The port answers from a restored older copy whose site identity differs
    and whose anchor report cannot be reproduced.  Nothing resumes.

Everything is built from real HTTP calls against a temporary primary; no
production data or external system is used.
"""
import json
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .codec import encode
from .errors import Problem

BASE = '/api/margin/v1/workspaces'
ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'examples'

# Anchor revision = replica revision at enrolment; confirmed revision = primary
# revision the on-call reviewer last confirmed.
WORKSPACES = {
    'eastreach': {'title': '东岸入口', 'exemptions': [],
                  'anchor_end': 60, 'confirmed_end': 64, 'latest_end': 64},
    'northgate': {'title': '北岸入口', 'exemptions': [],
                  'anchor_end': 60, 'confirmed_end': 64, 'latest_end': 64},
}


def example(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def contract(workspace):
    spec = WORKSPACES[workspace]
    return {'id': workspace, 'title': spec['title'], 'policy': example('stonebridge')['policy'],
            'sources': example('stonebridge')['sources'], 'exemptions': spec['exemptions']}


def baseline(workspace):
    """The first two batches (base + late): shared revision 1 and 2 history."""
    base = example('base-readings')['samples']
    late = example('late-readings')['samples']
    if workspace == 'eastreach':
        return [{'samples': base}, {'samples': late}]
    adjusted = []
    for row in base + late:
        row = dict(row)
        if row['source'] == 'east' and row['tick'] == 60:
            row['total'], row['bad'] = 6100, 37
        adjusted.append(row)
    return [{'samples': adjusted}]


def continuation(workspace):
    """Batches 3 and 4: collected on the primary after the replica copy."""
    if workspace == 'eastreach':
        newer = [
            {'source': 'east', 'tick': 61, 'epoch': 'boot-a', 'total': 6150, 'bad': 38},
            {'source': 'west', 'tick': 61, 'epoch': 'boot-a', 'total': 3610, 'bad': 25},
            {'source': 'east', 'tick': 62, 'epoch': 'boot-a', 'total': 6200, 'bad': 40},
            {'source': 'west', 'tick': 62, 'epoch': 'boot-a', 'total': 3620, 'bad': 26},
            {'source': 'east', 'tick': 63, 'epoch': 'boot-a', 'total': 6250, 'bad': 42},
            {'source': 'west', 'tick': 63, 'epoch': 'boot-a', 'total': 3630, 'bad': 27},
            {'source': 'east', 'tick': 64, 'epoch': 'boot-a', 'total': 6300, 'bad': 44},
            {'source': 'west', 'tick': 64, 'epoch': 'boot-a', 'total': 3640, 'bad': 28},
        ]
        return [{'samples': newer}]
    newer = [
        {'source': 'east', 'tick': 61, 'epoch': 'boot-a', 'total': 6150, 'bad': 39},
        {'source': 'west', 'tick': 61, 'epoch': 'boot-a', 'total': 3610, 'bad': 26},
        {'source': 'east', 'tick': 62, 'epoch': 'boot-a', 'total': 6200, 'bad': 41},
        {'source': 'west', 'tick': 62, 'epoch': 'boot-a', 'total': 3620, 'bad': 27},
        {'source': 'east', 'tick': 63, 'epoch': 'boot-a', 'total': 6250, 'bad': 43},
        {'source': 'west', 'tick': 63, 'epoch': 'boot-a', 'total': 3630, 'bad': 28},
        {'source': 'east', 'tick': 64, 'epoch': 'boot-a', 'total': 6300, 'bad': 45},
        {'source': 'west', 'tick': 64, 'epoch': 'boot-a', 'total': 3640, 'bad': 29},
    ]
    return [{'samples': newer}]


def batches(workspace):
    return baseline(workspace) + continuation(workspace)


def replica_revision(workspace):
    """Revision the offline replica was last able to copy (end of baseline)."""
    return len(baseline(workspace))


def seal_requests(workspace):
    """The designated voucher is sealed at the replica revision."""
    return [{'change_ref': 'CHG-782' if workspace == 'eastreach' else 'CHG-441',
             'end': 60, 'revision': replica_revision(workspace)}]


class Primary:
    def __init__(self, folder, port):
        self.folder = Path(folder)
        self.port = port
        self.process = None

    def start(self):
        self.folder.parent.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'marginwake', '--port', str(self.port),
             '--db', str(self.folder / 'primary.sqlite')],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={'PYTHONPATH': str(ROOT), 'PATH': '/usr/bin:/bin'})
        for _ in range(400):
            try:
                urlopen(Request(self.url(BASE)), timeout=1).read()
                return self
            except (URLError, OSError):
                time.sleep(0.05)
        raise Problem('主站未能启动', 503)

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

    def call(self, suffix, body=None, expected=200):
        raw = None if body is None else encode(body).encode('utf-8')
        request = Request(self.url(BASE + suffix), raw, {'Content-Type': 'application/json'})
        try:
            reply = urlopen(request, timeout=8)
        except HTTPError as exc:
            reply = exc
        with reply:
            payload = reply.read()
            if reply.status != expected:
                raise Problem(f'主站 {suffix} 期望 {expected}，实际 {reply.status}：{payload[:200]!r}')
            return (json.loads(payload) if reply.headers.get_content_type() == 'application/json'
                    else payload)


def build(primary):
    """Register workspaces, replay history and seal at the replica revision.

    Sealing requires the confirmed revision to equal the current revision upper
    bound, so the voucher is sealed before the continuation batches move the
    primary on.  This mirrors a real site that sealed while the revision was
    current.
    """
    for workspace in WORKSPACES:
        primary.call('', contract(workspace), 201)
    sealed = {}
    for workspace in WORKSPACES:
        for batch in baseline(workspace):
            primary.call(f'/{workspace}/samples', batch)
        for request in seal_requests(workspace):
            packet = primary.call(f'/{workspace}/evidence', request, 201)
            sealed[(workspace, request['change_ref'])] = packet['id']
        for batch in continuation(workspace):
            primary.call(f'/{workspace}/samples', batch)
    return sealed


def copy_replica(primary, workspace, target, revision):
    """Consistent copy of the primary database rewound to the replica revision.

    The replica copy is rewound by revision so it reflects exactly what a local
    instance had received before the primary collected the continuation.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    origin = sqlite3.connect(f'file:{primary.folder / "primary.sqlite"}?mode=ro', uri=True)
    destination = sqlite3.connect(target)
    try:
        origin.backup(destination)
    finally:
        destination.close()
        origin.close()
    conn = sqlite3.connect(target, isolation_level=None)
    try:
        conn.execute('DELETE FROM reading WHERE revision > ? AND workspace = ?', (revision, workspace))
        conn.execute('UPDATE workspace SET revision = ? WHERE id = ?', (revision, workspace))
    finally:
        conn.close()


def write_plan(folder, sealed, replicas):
    plan = {'version': 1, 'workspaces': []}
    for workspace, spec in WORKSPACES.items():
        plan['workspaces'].append({
            'id': workspace,
            'instance': str(replicas[workspace]),
            'anchor_end': spec['anchor_end'],
            'confirmed_end': spec['confirmed_end'],
            'latest_end': spec['latest_end'],
            'vouchers': [sealed[(workspace, request['change_ref'])]
                         for request in seal_requests(workspace)],
        })
    path = Path(folder) / 'plan.json'
    path.write_text(encode(plan), encoding='utf-8')
    return path


def prepare(folder, port):
    """Build primary, seal designated vouchers, copy replicas, write plan."""
    folder = Path(folder)
    primary = Primary(folder / 'primary', port).start()
    try:
        sealed = build(primary)
        replicas = {}
        for workspace in WORKSPACES:
            target = folder / 'replicas' / f'{workspace}.sqlite'
            copy_replica(primary, workspace, target, replica_revision(workspace))
            replicas[workspace] = target
        plan = write_plan(folder, sealed, replicas)
        return primary, plan, sealed
    except BaseException:
        primary.stop()
        raise


def advance(primary, workspace, rows):
    return primary.call(f'/{workspace}/samples', {'samples': rows})


def new_history(primary, workspace):
    """Append observations after the captured confirmed watermark post-reconnect."""
    # The shared history already holds east 65 at 6500/81 and 70 at 7000/126;
    # the new observation must sit between them to stay monotone in the same
    # epoch.  It lands outside the confirmed end minute, so it moves the
    # primary revision without rewriting the confirmed report.
    if workspace == 'eastreach':
        advance(primary, workspace, [
            {'source': 'east', 'tick': 66, 'epoch': 'boot-a', 'total': 6600, 'bad': 88},
        ])
    else:
        advance(primary, workspace, [
            {'source': 'east', 'tick': 66, 'epoch': 'boot-a', 'total': 6600, 'bad': 92},
        ])


def restored_old_instance(folder, revision, folder_name='restored', keep_site=False):
    """A copy restored from an old backup, optionally keeping the site identity."""
    source = Path(folder) / 'primary' / 'primary.sqlite'
    target = Path(folder) / folder_name / 'primary.sqlite'
    target.parent.mkdir(parents=True, exist_ok=True)
    origin = sqlite3.connect(f'file:{source}?mode=ro', uri=True)
    destination = sqlite3.connect(target)
    try:
        origin.backup(destination)
    finally:
        destination.close()
        origin.close()
    conn = sqlite3.connect(target, isolation_level=None)
    try:
        conn.execute('DELETE FROM reading WHERE revision > ?', (revision,))
        conn.execute('UPDATE workspace SET revision = ?', (revision,))
        if not keep_site:
            conn.execute("UPDATE site SET id = 'restored-legacy-copy'")
    finally:
        conn.close()
    return target


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]
