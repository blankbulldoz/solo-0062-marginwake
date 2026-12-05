"""Live rehearsal of the operator scripts.

Starts the real primary, runs the real ops scripts (enrol, down, up without
re-confirm, then up with --confirm-latest), and checks the per-workspace
decisions at each step.  This is the proof the scripts are runnable as
delivered; it is a script rather than a test because the project defers
formal automated tests.

Usage: python3 -m marginwake.ops_rehearsal
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from . import drill
from .codec import encode
from .errors import Problem

ROOT = drill.ROOT
OPS = ROOT / 'ops'


def run(command, **kwargs):
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                            env={**os.environ, 'PYTHONPATH': str(ROOT)}, **kwargs)
    if result.returncode != 0:
        raise Problem(f'命令失败：{" ".join(map(str, command))}\n'
                      f'{result.stdout}\n{result.stderr}')
    return result.stdout


def call(url, method='GET', path='/duty/v1/status', body=None):
    raw = None if body is None else encode(body).encode('utf-8')
    with urlopen(Request(url + path, raw, {'Content-Type': 'application/json'},
                         method=method), timeout=10) as reply:
        return json.loads(reply.read())


def main():
    folder = Path(tempfile.mkdtemp(prefix='marginwake-ops-'))
    primary = None
    duty = None
    try:
        primary, plan, _ = drill.prepare(folder / 'site', drill.free_port())
        duty_root = folder / 'duty'
        duty_port = drill.free_port()
        duty_url = f'http://127.0.0.1:{duty_port}'
        print('=== 离线前登记 ===')
        print(run([OPS / 'duty-enrol.sh', '--root', str(duty_root),
                   '--plan', str(plan), '--primary', primary.url()]))

        print('=== 主站继续采集后断连 ===')
        for workspace in drill.WORKSPACES:
            drill.new_history(primary, workspace)
        duty = subprocess.Popen(
            [OPS / 'duty-down.sh', '--root', str(duty_root), '--port', str(duty_port)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, 'PYTHONPATH': str(ROOT)})
        wait_ready(duty_url)
        print('offline status:')
        print(run([sys.executable, '-m', 'marginwake.duty_ops', 'status', '--url', duty_url]))
        status = call(duty_url)
        require(not status['live_release'] and not status['sealing'], '离线不得放行或封存')

        print('=== 端口恢复，未复核确认水位 ===')
        print(run([OPS / 'duty-up.sh', '--url', duty_url, '--primary', primary.url()]))
        status = call(duty_url)
        require(all(not row['live_release']['allowed'] for row in status['workspaces']),
                '未复核确认水位不得放行')

        print('=== 复核确认水位后重联 ===')
        print(run([OPS / 'duty-up.sh', '--url', duty_url,
                   '--primary', primary.url(), '--confirm-latest']))
        status = call(duty_url)
        require(status['link']['state'] == 'live', '复核后链应恢复')
        require(all(row['live_release']['allowed'] for row in status['workspaces']),
                '复核后应按工作区恢复放行')
        print('通过 · 值守脚本演练')
        return 0
    finally:
        if duty is not None:
            duty.terminate()
            duty.wait(timeout=5)
        if primary is not None:
            primary.stop()
        shutil.rmtree(folder, ignore_errors=True)


def wait_ready(url):
    for _ in range(400):
        try:
            urlopen(url + '/duty/v1/status', timeout=1).read()
            return
        except (URLError, OSError):
            time.sleep(0.05)
    raise Problem('值守入口未就绪')


def require(condition, message):
    if not condition:
        raise Problem(message)


if __name__ == '__main__':
    sys.exit(main())
