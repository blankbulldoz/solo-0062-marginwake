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


CORRECTION_WS = '/watchkeeper'


def correction_contract():
    return {
        'id': 'watchkeeper', 'title': '值守纠正 · 相邻同代点',
        'policy': {'slo_ppm': 990000, 'budget_window': 20, 'short_window': 10,
                   'long_window': 20, 'min_requests': 1, 'burn_milli': 2000, 'max_gap': 10},
        'sources': [{'id': 'east', 'label': '东岸网关', 'roster': [[0, 240]]}],
        'exemptions': [],
    }


def correction_base():
    # 四个相邻同代点；单独修 tick 10 会令好请求倒走，单独修 tick 20 会令坏请求倒走，
    # 只有两点成组替换后，整条同代序列的好、坏累计才都保持非负增长。
    return {'samples': [
        {'source': 'east', 'tick': 0, 'epoch': 'boot-a', 'total': 0, 'bad': 0},
        {'source': 'east', 'tick': 10, 'epoch': 'boot-a', 'total': 100, 'bad': 1},
        {'source': 'east', 'tick': 20, 'epoch': 'boot-a', 'total': 102, 'bad': 3},
        {'source': 'east', 'tick': 30, 'epoch': 'boot-a', 'total': 200, 'bad': 3},
    ]}


def correction_request(revision, *, request_id=None, points=None):
    body = {
        'revision': revision, 'reason': '值守把累计坏请求登记反了，按原始凭证成组纠正',
        'operator': 'duty-chen', 'end': 20,
        'corrections': points if points is not None else [
            {'source': 'east', 'tick': 10, 'epoch': 'boot-a', 'total': 100, 'bad': 0},
            {'source': 'east', 'tick': 20, 'epoch': 'boot-a', 'total': 102, 'bad': 0},
        ],
    }
    if request_id is not None:
        body['request_id'] = request_id
    return body


def correction(call):
    call('', correction_contract(), 201)
    require(call(CORRECTION_WS + '/samples', correction_base())['revision'] == 1, '纠正前应建立初始水位')

    # 封存纠正前的发布依据，验证旧水位与凭证在纠正后仍可复查。
    sealed = call(CORRECTION_WS + '/evidence',
                  {'change_ref': 'CHG-551', 'end': 20, 'revision': 1}, 201)
    require(sealed['report']['gate']['state'] == 'hold', '纠正前的准入应为退回')

    preview = call(CORRECTION_WS + '/corrections/preview', correction_request(1))
    require(preview['base_revision'] == 1 and preview['revision'] == 2, '预览应给出新水位而不写入')
    require(call(CORRECTION_WS)['revision'] == 1, '预览不能推进观测水位')
    require([row['span'] for row in preview['affected_spans']] == [[0, 10], [10, 20], [20, 30]],
            '受影响区间须越过被修分钟，覆盖两侧相邻差量')
    require(all(row['changed'] for row in preview['affected_spans']), '受影响差量均应重算')
    changed_span = next(row for row in preview['affected_spans'] if row['span'] == [10, 20])
    require((changed_span['before']['good'], changed_span['before']['bad']) == (0, 2),
            '预览须保留旧水位看到的差量')
    require((changed_span['after']['good'], changed_span['after']['bad']) == (2, 0),
            '预览须给出新水位差量')
    require(preview['points'][0]['before'] == {'total': 100, 'bad': 1}
            and preview['points'][0]['after'] == {'total': 100, 'bad': 0}, '预览须列出每个点的原值与新值')
    require(preview['gate_before']['state'] == 'hold' and preview['gate_after']['state'] == 'allow',
            '预览须同时给出纠正前后的准入')
    require('burn_active' in preview['gate_before']['reasons']
            and preview['gate_after']['reasons'] == [], '准入理由变化须可在预览确认')

    # 相邻同代点：单独修任意一个都会让好请求或坏请求倒走，只有成组提交序列才成立。
    only_first = correction_request(1, points=[
        {'source': 'east', 'tick': 10, 'epoch': 'boot-a', 'total': 100, 'bad': 0}])
    call(CORRECTION_WS + '/corrections/preview', only_first, 409)
    only_second = correction_request(1, points=[
        {'source': 'east', 'tick': 20, 'epoch': 'boot-a', 'total': 102, 'bad': 0}])
    call(CORRECTION_WS + '/corrections/preview', only_second, 409)
    require(call(CORRECTION_WS)['revision'] == 1, '被拒纠正不能改变水位')

    # 确认期间有观测推进时指出冲突。
    call(CORRECTION_WS + '/samples', {'samples': [
        {'source': 'east', 'tick': 40, 'epoch': 'boot-a', 'total': 300, 'bad': 4}]})
    call(CORRECTION_WS + '/corrections/preview', correction_request(1), 409)
    call(CORRECTION_WS + '/corrections', correction_request(1, request_id='COR-STALE'), 409)

    # 整批含坏点时失败后不能留下一部分替换。
    tainted = correction_request(2, request_id='COR-BAD', points=[
        {'source': 'east', 'tick': 10, 'epoch': 'boot-a', 'total': 100, 'bad': 0},
        {'source': 'east', 'tick': 20, 'epoch': 'boot-a', 'total': 102, 'bad': 102}])
    call(CORRECTION_WS + '/corrections', tainted, 409)
    require(call(CORRECTION_WS)['revision'] == 2, '整批失败时不得留下部分替换')

    # 纠正点仍沿用原采集身份，改代次必须拒绝。
    changed_epoch = correction_request(2, request_id='COR-EPOCH', points=[
        {'source': 'east', 'tick': 10, 'epoch': 'boot-b', 'total': 100, 'bad': 0},
        {'source': 'east', 'tick': 20, 'epoch': 'boot-a', 'total': 102, 'bad': 0}])
    call(CORRECTION_WS + '/corrections', changed_epoch, 409)

    outcome = call(CORRECTION_WS + '/corrections', correction_request(2, request_id='COR-0001'), 201)
    require(outcome == {'request_id': 'COR-0001', 'revision': 3, 'base_revision': 2,
                        'replaced': 2, 'reason': correction_request(2)['reason'],
                        'operator': 'duty-chen'}, '成组纠正应一次推进到新水位')
    duplicate_id = correction_request(3, request_id='COR-0001', points=[
        {'source': 'east', 'tick': 20, 'epoch': 'boot-a', 'total': 102, 'bad': 1}])
    call(CORRECTION_WS + '/corrections', duplicate_id, 409)

    # 修订后从新水位核算，旧水位仍能复查当时看到的内容。
    old_report = call(CORRECTION_WS + '/assessment?end=20&revision=2')
    new_report = call(CORRECTION_WS + '/assessment?end=20&revision=3')
    require(old_report['windows']['budget']['counts']['exact_bad'] == 3, '旧水位须保留纠正前的坏请求')
    require(new_report['windows']['budget']['counts']['exact_bad'] == 0, '新水位须按纠正后的事实核算')
    require(old_report['burn'] == 'active' and new_report['burn'] == 'clear', '同一结束分钟的燃烧结论须按水位区分')

    # 同一条晚到观测在修订前后两个水位下的比较。
    contrast = call(CORRECTION_WS + '/contrast?end=20&origin=2&target=3')
    require(contrast['before']['revision'] == 2 and contrast['after']['revision'] == 3, '水位对照须固定结束分钟')
    require(contrast['before']['gate']['state'] == 'hold'
            and 'burn_active' in contrast['before']['gate']['reasons'], '对照须保留旧水位退回结论')
    require('burn_active' not in contrast['after']['gate']['reasons'], '对照须呈现纠正后的准入变化')
    old_trace = call(CORRECTION_WS + '/trace/east?end=20&revision=2')
    new_trace = call(CORRECTION_WS + '/trace/east?end=20&revision=3')
    require([row for row in old_trace['segments'] if row['span'] == [10, 20]][0]['bad'] == 2,
            '旧水位追查须显示原值差量')
    require([row for row in new_trace['segments'] if row['span'] == [10, 20]][0]['bad'] == 0,
            '新水位追查须显示纠正后差量')
    # 已封存凭证按原水位复算，纠正不破坏历史凭证。
    downloaded = call(CORRECTION_WS + '/evidence/' + sealed['id'])
    require(downloaded == sealed, '纠正后仍须能下载原凭证')
    require(call(CORRECTION_WS + '/verify', downloaded)['valid'] is True, '封存凭证须在纠正后按原水位复算通过')

    # 值守记录：是谁在哪个水位确认了哪几处更正，且分钟沿用原采集身份。
    history = call(CORRECTION_WS + '/corrections')['corrections']
    require(len(history) == 1 and history[0]['request_id'] == 'COR-0001', '纠正历史应登记成组请求')
    entry = history[0]
    require(entry['base_revision'] == 2 and entry['revision'] == 3
            and entry['operator'] == 'duty-chen' and entry['reason'], '值守记录须保留确认人和理由')
    require([(point['source'], point['tick'], point['epoch']) for point in entry['points']]
            == [('east', 10, 'boot-a'), ('east', 20, 'boot-a')], '更正分钟须沿用原采集身份规则')


CHECKS = {function.__name__: function for function in
          (register, ingest, coverage, budget, burn, compare, preview, seal, trace, verify, correction)}


def run(name):
    if name != 'all' and name not in CHECKS:
        raise Problem(f'核验项不存在：{name}')
    selected = list(CHECKS) if name == 'all' else [name]
    for key in selected:
        with endpoint() as call:
            CHECKS[key](call)
        print(f'通过 · {key}')
