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


NW = '/nightwatch'


def nightwatch(call, revision):
    call(NW + '/samples', example('nightwatch-base'))
    if revision == 2:
        outcome = call(NW + '/samples', example('nightwatch-backfill'))
        require(outcome == {'revision': 2, 'inserted': 2}, '较早观测应作为新水位补采')
    return call(NW + f'/burn-history?start=30&end=90&revision={revision}')


def history(call):
    call('', example('nightwatch'), 201)
    before = nightwatch(call, 1)
    require(before['trigger_limit'] == 3 and before['recover_limit'] == 3, '连续阈值应可配置并回显')
    require(before['carry_in'] is None, '完整片段不需要片段前说明')
    before_minutes = {row['tick']: row for row in before['minutes']}
    # 事前水位：较早观测缺失，第一段超限无法确认，触发被推迟到证据连续的第二段
    require(before_minutes[36]['state'] == 'unknown' and before_minutes[36]['phase'] == 'idle',
            '证据空缺时超限累计必须等待重新积累，不能事后追认触发')
    first_before = before['episodes'][0]
    require((first_before['triggered'], first_before['status']) == (70, 'open'),
            '事前水位的首段触发应推迟且在查询终点仍未关闭')
    # 未决分钟把两条连续累计同时清零
    unknown_tick = next(row for row in before['minutes'] if row['state'] == 'unknown')
    require(unknown_tick['over_streak'] == 0 and unknown_tick['clear_streak'] == 0,
            '证据未决分钟不得计入超限或清除累计')

    after = nightwatch(call, 2)
    after_minutes = {row['tick']: row for row in after['minutes']}
    episodes = after['episodes']
    require(len(episodes) == 2, '补采回算后应整理出两段燃烧履历')
    first, second = episodes
    # 复演四要素：短暂未决、持续未决、明确清除、再次超限
    require(first['triggered'] == 38, '补采后首次满足触发条件的时点应回算到分钟 38')
    require(first['pending_spans'] == [[46, 63]], '履历须保留短暂与持续合并的未决区间')
    short_gap = [row['tick'] for row in after['minutes']
                 if row['episode'] == 1 and row['phase'] == 'pending'
                 and row['short']['state'] == 'unknown']
    require(short_gap == list(range(46, 53)),
            '短暂证据空缺应使短窗在分钟 46..52 未决')
    sustained = [row['tick'] for row in after['minutes']
                 if row['episode'] == 1 and row['phase'] == 'pending'
                 and row['short']['state'] != 'unknown']
    require(sustained and sustained[0] == 53 and sustained[-1] == 62,
            '短窗恢复后长窗仍记得缺口，须继续保持未决')
    require(after_minutes[53]['short']['state'] == 'over'
            and after_minutes[53]['long']['state'] == 'unknown'
            and after_minutes[53]['missing_sources'],
            '持续未决期间短窗已恢复超限、长窗仍被旧缺口卡住，源缺口入口须保留')
    require((first['clear_from'], first['recovered'], first['status']) == (63, 65, 'closed'),
            '满足恢复条件的时点应可追查并关闭履历')
    require(second['triggered'] == 70 and second['status'] == 'open'
            and second['pending_spans'] == [[78, 91]], '再次超限与第二段空缺应形成新履历')

    # 同一片段的两个水位可直接对看：补采影响多个滚动分钟
    changed = [tick for tick in after_minutes
               if (before_minutes[tick]['state'], before_minutes[tick]['phase'])
               != (after_minutes[tick]['state'], after_minutes[tick]['phase'])]
    require(changed[:3] == [33, 34, 35] and 46 in changed,
            '一条较早观测应改变不止一个滚动分钟的履历')

    # 查询片段从事件中间开始：凭 carry_in 说明为什么知道它已在进行
    pending_view = call(NW + '/burn-history?start=50&end=62&revision=2')
    require(pending_view['carry_in']['episode'] == 1
            and pending_view['carry_in']['status'] == 'pending'
            and pending_view['carry_in']['unknown_minutes'] == list(range(46, 50)),
            '从未决中段开始的片段须带触发依据和已累计的未决分钟')
    active_view = call(NW + '/burn-history?start=85&end=90&revision=2')
    require(active_view['carry_in']['episode'] == 2
            and active_view['carry_in']['observed_active_minutes'] == list(range(70, 78)),
            '从缺口后开始的片段须说明履历此前已确认触发')
    require(active_view['episodes'][0]['clipped_head'] is True, '跨片段履历须标明被截断')

    # 每个未决分钟都能回到长窗、短窗和源缺口
    gap_minute = after_minutes[46]
    require(gap_minute['short']['missing'] == [[45, 46]]
            and gap_minute['long']['missing'] == [[45, 46]]
            and gap_minute['missing_sources'] == ['north', 'south'],
            '履历分钟须保留长窗、短窗和源缺口的追查入口')

    # 阈值可配置：更严格的连续分钟数整体推迟触发与恢复
    strict = call(NW + '/burn-history?start=30&end=90&trigger=5&recover=4&revision=2')
    require([(row['triggered'], row['recovered']) for row in strict['episodes']]
            == [(40, 66), (72, None)], '连续超限、连续清除分钟数须可配置')
    call(NW + '/burn-history?start=29&end=90&revision=2', expected=400)
    call(NW + '/burn-history?start=50&end=49&revision=2', expected=400)
    call(NW + '/burn-history?start=50&end=60&trigger=0&revision=2', expected=400)


CHECKS = {function.__name__: function for function in
          (register, ingest, coverage, budget, burn, compare, preview, seal, trace, verify, history)}


def run(name):
    if name != 'all' and name not in CHECKS:
        raise Problem(f'核验项不存在：{name}')
    selected = list(CHECKS) if name == 'all' else [name]
    for key in selected:
        with endpoint() as call:
            CHECKS[key](call)
        print(f'通过 · {key}')
