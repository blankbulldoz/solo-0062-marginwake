"""Bounded operations checks using the same HTTP service as the workbench."""
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .demo import example
from .errors import Problem
from .http import listen
from .routes import WORKSPACES
from .service import Service

WS = '/stonebridge'


@contextmanager
def endpoint():
    with TemporaryDirectory(prefix='marginwake-') as folder:
        with listen(Service(Path(folder) / 'workspace.sqlite'), 0) as server:
            serving = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
            serving.start()
            base = f'http://127.0.0.1:{server.server_port}'

            def call(path, body=None, expected=200, *, absolute=False):
                path = path if absolute else WORKSPACES + path
                raw = None if body is None else json.dumps(body).encode('utf-8')
                request = Request(base + path, raw, {'Content-Type': 'application/json'})
                try:
                    reply = urlopen(request, timeout=5)
                except HTTPError as exc:
                    reply = exc
                with reply:
                    result = reply.read()
                    require(reply.status == expected, f'期望 HTTP {expected}，实际 {reply.status}：{result[:160]!r}')
                    return json.loads(result) if reply.headers.get_content_type() == 'application/json' else result

            try:
                yield call
            finally:
                server.shutdown()
                serving.join()


def require(condition, message):
    if not condition:
        raise Problem(message)


def ready(call, late=True):
    call('', example('stonebridge'), 201)
    require(call(WS + '/samples', example('base-readings'))['revision'] == 1, '未建立初始观测水位')
    if late:
        require(call(WS + '/samples', example('late-readings'))['revision'] == 2, '未建立补采水位')


def at(call, end, revision=2):
    return call(WS + f'/assessment?end={end}&revision={revision}')


def register(call):
    contract = example('stonebridge')
    wrong = example('stonebridge')
    wrong['sources'][0]['roster'].append([10, 30])
    call('', wrong, 400)
    require(call('') == [], '被拒的契约不应出现')
    call('', contract, 201)
    call('', contract, 409)
    require(call(WS)['revision'] == 0 and len(call('')) == 1, '首次登记应建立零版')
    require('裕刻'.encode() in call('/', absolute=True), '首页缺少工作台标识')


def ingest(call):
    ready(call, late=False)
    require(call(WS + '/samples', example('base-readings')) == {'revision': 1, 'inserted': 0}, '重试不应推进水位')
    invalid = example('late-readings')
    invalid['samples'][0]['bad'] = 50
    call(WS + '/samples', invalid, 409)
    conflict = example('late-readings')
    conflict['samples'].append({'source': 'east', 'tick': 40, 'epoch': 'boot-b', 'total': 65, 'bad': 14})
    call(WS + '/samples', conflict, 409)
    require(at(call, 60, 1)['windows']['budget']['status'] == 'missing', '冲突导入不应留下部分观测')
    require(call(WS + '/samples', example('late-readings')) == {'revision': 2, 'inserted': 2}, '乱序补采应一次推进')


def coverage(call):
    ready(call)
    first = at(call, 60, 1)['windows']['budget']
    require(first['sources']['east']['missing'] == [[25, 40]], '遗漏的东岸观测应留下缺口')
    require(first['sources']['west']['exempt'] == [[20, 25]], '西岸豁免必须保持范围')
    second = at(call, 60)['windows']['budget']
    require((second['covered_minutes'], second['required_minutes']) == (115, 115), '核算须排除豁免并吸收晚到资料')


def budget(call):
    ready(call)
    exact = at(call, 60)['windows']['budget']
    edge = at(call, 61)['windows']['budget']
    require((exact['remaining_low'], exact['remaining_high']) == (35, 35), '对齐边界应取得确定余量')
    require((edge['status'], edge['remaining_low'], edge['remaining_high']) == ('ambiguous', -42.25, 47.25), '跨界不能平均分配')
    require(at(call, 100)['windows']['budget']['status'] == 'missing', '跨代缺口不能用负的已观测余量直接耗尽')


def burn(call):
    ready(call)
    for end, state in [(60, 'clear'), (61, 'unknown'), (85, 'active'), (100, 'unknown')]:
        require(at(call, end)['burn'] == state, f'分钟 {end} 的双窗状态不符')
    active = at(call, 85)['windows']
    require(active['short']['state'] == active['long']['state'] == 'over', '双窗需各自达到阈值')


def compare(call):
    ready(call)
    result = call(WS + '/contrast?end=60&origin=1&target=2')
    require(result['coverage_changes']['east']['gained'] == [[25, 40]], '对照应只反映新增覆盖')
    require(result['before']['gate']['state'] == 'review' and result['after']['gate']['state'] == 'allow', '对照应保留两个真实结论')
    call(WS + '/contrast?end=60&origin=2&target=1', expected=400)


def preview(call):
    ready(call)
    require(at(call, 60, 1)['gate'] == {'state': 'review', 'reasons': ['budget_missing']}, '覆盖不足必须待核')
    require(at(call, 60)['gate'] == {'state': 'allow', 'reasons': []}, '可用余量和燃烧清除应放行')
    require(at(call, 85)['gate'] == {'state': 'hold', 'reasons': ['budget_exhausted', 'burn_active']}, '两条退回证据均须保留')
    call(WS + '/assessment?end=59', expected=400)


def seal(call):
    ready(call, late=False)
    request = {'change_ref': 'CHG-782', 'end': 60, 'revision': 1}
    first = call(WS + '/evidence', request, 201)
    call(WS + '/samples', example('late-readings'))
    require(call(WS + '/evidence', request, 201) == first, '确认重试应复用原水位产物')
    call(WS + '/evidence', {**request, 'change_ref': 'CHG-903'}, 409)
    require(len(call(WS)['evidence']) == 1, '不应签发陈旧请求')


def trace(call):
    ready(call)
    west = call(WS + '/trace/west?end=100&revision=2')
    require(any(row['kind'] == 'epoch' and row['span'] == [85, 90] for row in west['segments']), '追查应保留进程代次断点')
    east = call(WS + '/trace/east?end=61&revision=2')
    require(any(row['kind'] == 'boundary' and row['span'] == [60, 65] for row in east['segments']), '追查应定位越过窗口结束的差量')
    call(WS + '/trace/unknown?end=60', expected=404)


def verify(call):
    ready(call, late=False)
    packet = call(WS + '/evidence', {'change_ref': 'CHG-782', 'end': 60, 'revision': 1}, 201)
    call(WS + '/samples', example('late-readings'))
    downloaded = call(WS + '/evidence/' + packet['id'])
    require(downloaded == packet, '下载须保留固定凭证')
    require(call(WS + '/verify', downloaded) == {'valid': True, 'packet': packet}, '原水位凭证须可复算')
    downloaded['report']['gate']['state'] = 'allow'
    call(WS + '/verify', downloaded, 409)


def _journey_workspace(call, suffix, notes):
    contract = example('lantern-contract')
    contract['id'] = f'lantern-{suffix}'
    call('', contract, 201)
    require(call(f'/lantern-{suffix}/samples', example('lantern-readings'))['revision'] == 1,
            '旅程工作区未建立读数水位')
    outcome = call(f'/lantern-{suffix}/journey-notes', notes)
    require(outcome['inserted'] == len(notes['notes']), '旅程约束应一次登记')
    return f'/lantern-{suffix}'


def journey_overlap(call):
    path = _journey_workspace(call, 'overlap', example('lantern-overlap-notes'))
    report = call(path + '/journey?end=60&revision=1')
    failed = report['failed_journeys']
    # 三个位置局部失败数完全相同：鉴权与主链路各为 10，登录位置因跨界差量也是 [10, 16]。
    # 没有互斥分支时，这些失败可以是同一批入口请求，端到端失败可以低至个位数并集。
    require(tuple(report['positions'][name]['fail_low'] for name in ('login', 'auth', 'main'))
            == (10, 10, 10), '各位置局部失败下界应完全相同')
    require((failed['low'], failed['high']) == (14, 33), '允许重合时端到端界应为 14 ～ 33')
    require(report['budget']['status'] == 'undecided', '允许重合时预算结论应为归属未决')
    shared = [row for row in report['bound_evidence'] if row['kind'] == 'shared']
    require(shared and shared[0]['note'] == 'shared-login-auth', '结果须标明收紧下界的共享请求约束')
    venn = [row for row in report['bound_evidence'] if row['kind'] == 'venn']
    require(venn and venn[0]['high'] == 33, 'Venn 联立须可见地收紧失败并集上界')
    capped = [row for row in report['bound_evidence'] if row['kind'] == 'entry_bypass']
    require(capped and capped[0]['high'] == 180, '旁路条件须参与上界收紧并可见')

def journey_exclusive(call):
    path = _journey_workspace(call, 'exclusive', example('lantern-exclusive-notes'))
    report = call(path + '/journey?end=60&revision=1')
    failed = report['failed_journeys']
    # 同样的局部失败数，但互斥分支把三个位置分到不相交集合，失败旅程直接相加。
    require((failed['low'], failed['high']) == (30, 36), '互斥分支应把失败下界固定为各位置之和')
    require(report['budget']['status'] == 'breach', '互斥分支下端到端预算应可证超限')
    block = report['blocks'][0]
    require(block['note'] == 'exclusive-branches' and block['low'] == 30,
            '结果须标明收紧界的互斥分支约束')
    # 重复投递保持幂等，不推进读数水位。
    require(call(path + '/journey-notes', example('lantern-exclusive-notes'))['inserted'] == 0,
            '重复旅程约束应幂等')


def journey_boundary(call):
    path = _journey_workspace(call, 'exclusive-b', example('lantern-exclusive-notes'))
    at_sixty = call(path + '/journey?end=60&revision=1')
    login = at_sixty['positions']['login']
    require((login['fail_low'], login['fail_high']) == (10, 16) and login['crossed_window_boundary'],
            '登录位置的可信增量跨越窗口边界时只能给出局部区间')
    require(at_sixty['failed_journeys']['low'] == 30 and at_sixty['budget']['status'] == 'breach',
            '跨界归属未定时，由确定下界支持的超限结论仍应成立')
    watch = [row for row in at_sixty['watch'] if row['kind'] == 'boundary']
    require(watch and watch[0]['position'] == 'login' and watch[0]['spans'] == [[55, 65]],
            '值守须能从结果看到去哪里补观测')
    at_sixty_five = call(path + '/journey?end=65&revision=1')
    login_exact = at_sixty_five['positions']['login']
    require((login_exact['fail_low'], login_exact['fail_high']) == (12, 12),
            '补到窗口结束分钟后跨界差量应完全归属')
    require(at_sixty_five['budget']['status'] == 'breach', '补观测后超限结论应保持')
    require(at_sixty_five['failed_journeys']['high'] < at_sixty['failed_journeys']['high'],
            '固定归属后上界应收窄')


def journey_conflict(call):
    contradictory = example('lantern-exclusive-notes')
    contradictory['notes'].append({
        'id': 'clash', 'kind': 'shared', 'span': [0, 60], 'revision': 1,
        'positions': ['login', 'auth'], 'low': 1, 'high': 2,
    })
    clash_workspace = _journey_workspace(call, 'clash', contradictory)
    report = call(clash_workspace + '/journey?end=60&revision=1')
    require(report['failed_journeys']['contradictory']
            and report['conflicts'][0]['code'] == 'shared_inside_exclusive',
            '互斥分支与共同请求约束冲突须显式标出')
    require(report['budget']['status'] == 'contradictory', '矛盾输入不得给出正常预算结论')
    base = _journey_workspace(call, 'badrange', example('lantern-exclusive-notes'))
    bad = {'notes': [{'id': 'bad-range', 'kind': 'entry', 'span': [0, 60],
                      'revision': 1, 'low': 30, 'high': 10}]}
    call(base + '/journey-notes', bad, 400)
    unknown = {'notes': [{'id': 'unknown-position', 'kind': 'exclusive', 'span': [0, 60],
                          'revision': 1, 'positions': ['login', 'ghost']}]}
    call(base + '/journey-notes', unknown, 400)


CHECKS = {function.__name__: function for function in
          (register, ingest, coverage, budget, burn, compare, preview, seal, trace, verify,
           journey_overlap, journey_exclusive, journey_boundary, journey_conflict)}


def run(name):
    if name != 'all' and name not in CHECKS:
        raise Problem(f'核验项不存在：{name}')
    selected = list(CHECKS) if name == 'all' else [name]
    for key in selected:
        with endpoint() as call:
            CHECKS[key](call)
        print(f'通过 · {key}')
