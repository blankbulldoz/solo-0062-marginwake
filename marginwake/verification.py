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


def facet(result, identifier):
    return next(item for item in result['facets'] if item['id'] == identifier)


def revision(call):
    ready(call)
    sealed = call(WS + '/evidence', {'change_ref': 'CHG-780', 'end': 60, 'revision': 2}, 201)
    require(sealed['caliber'] == 0, '新凭证应记录签发时的维护口径')
    draft = example('stonebridge')['exemptions'] + [
        {'id': 'east-25-40', 'source': 'east', 'span': [25, 40], 'reason': '维护单更正：补记东岸检修段'}]
    preview = call(WS + '/exemptions/preview', {'end': 60, 'origin': 1, 'target': 2, 'exemptions': draft})
    states = {name: cell['gate']['state'] for name, cell in preview['cells'].items()}
    require(states == {'base': 'review', 'observation': 'allow', 'caliber': 'allow', 'both': 'allow'},
            '预演应显示观测或豁免各自都足以翻转准入')
    require(preview['draft'] and facet(preview, 'gate')['kind'] == 'either', '准入归因应为任一即可')
    note = '维护单更正：补记东岸 [25, 40)'
    first = call(WS + '/exemptions', {'base': 0, 'note': note, 'exemptions': draft}, 201)
    require(first['caliber'] == 1 and first['created'], '首次确认应生成口径 1')
    again = call(WS + '/exemptions', {'base': 0, 'note': note, 'exemptions': draft}, 201)
    require(again['caliber'] == 1 and not again['created'], '重复确认应幂等返回原口径')
    changed = draft + [{'id': 'west-60-65', 'source': 'west', 'span': [60, 65], 'reason': '另一段检修'}]
    call(WS + '/exemptions', {'base': 0, 'note': '过期草案', 'exemptions': changed}, 409)
    cross = call(WS + '/contrast?end=60&origin=1&target=2&origin_caliber=0&target_caliber=1')
    require(facet(cross, 'gate')['kind'] == 'either', '交叉对照应保留任一即可归因')
    require(facet(cross, 'required:east')['kind'] == 'caliber', '参与量变化应归因豁免')
    require(facet(cross, 'covered:east')['kind'] == 'mixed', '被豁免的补齐段应显示复合变化')
    require(any('复算' in item for item in cross['notes']), '对照应说明与已有凭证的关系')
    require(cross['evidence'][0]['caliber'] == 0, '对照中的凭证应保留签发口径')
    require(call(WS + '/verify', sealed)['valid'], '旧凭证应按签发时的口径与水位复算')
    renewed = call(WS + '/evidence', {'change_ref': 'CHG-780', 'end': 60, 'revision': 2}, 201)
    require(renewed['caliber'] == 1 and renewed['id'] != sealed['id'], '同一请求在新口径下应另立凭证')
    require(call(WS + '/verify', renewed)['valid'], '新口径凭证应可复算')
    legacy = call(WS + '/contrast?end=60&origin=1&target=2')
    require(legacy['coverage_changes']['east']['gained'] == [], '现有对照在新口径下不再显示已豁免缺口')
    pair = (call(WS + '/assessment?end=60&revision=2&caliber=0'),
            call(WS + '/assessment?end=60&revision=2&caliber=1'))
    remains = tuple(item['windows']['budget']['remaining_low'] for item in pair)
    require(remains == (35, 29), f'维护口径应改变预算余量：{remains}')
    zero = call(WS + '/exemptions/preview', {'end': 60, 'origin': 1, 'target': 2, 'exemptions': [
        {'id': 'east-all', 'source': 'east', 'span': [0, 60], 'reason': '全段停考'},
        {'id': 'west-all', 'source': 'west', 'span': [0, 60], 'reason': '全段停考'}]})
    require(zero['cells']['caliber']['windows']['budget']['status'] == 'outside', '全部豁免应使预算窗无参与')
    require(any('参与量归零' in item for item in zero['notes']), '对照应解释参与量归零')
    split = call(WS + '/exemptions/preview', {'end': 60, 'origin': 1, 'target': 2, 'exemptions': [
        *example('stonebridge')['exemptions'],
        {'id': 'east-33-44', 'source': 'east', 'span': [33, 44], 'reason': '部分段检修'}]})
    require(any('切开' in item for item in split['notes']), '对照应解释豁免切开差量')


def interact(call):
    call('', example('ferry'), 201)
    require(call('/ferry/samples', example('ferry-base-readings'))['revision'] == 1, '渡口应建立初始水位')
    require(call('/ferry/samples', example('ferry-late-readings'))['revision'] == 2, '渡口应建立补采水位')
    draft = [{'id': 'north-40-55', 'source': 'north', 'span': [40, 55], 'reason': '维护单更正：补记北岸检修段'}]
    preview = call('/ferry/exemptions/preview', {'end': 60, 'origin': 1, 'target': 2, 'exemptions': draft})
    states = {name: cell['gate']['state'] for name, cell in preview['cells'].items()}
    require(states == {'base': 'review', 'observation': 'review', 'caliber': 'review', 'both': 'allow'},
            '仅观测与豁免共同作用才应翻转准入')
    require(facet(preview, 'gate')['kind'] == 'joint', '准入归因应为共同才现')
    require(facet(preview, 'covered:north')['kind'] == 'observation', '覆盖增长应归因观测')
    require(facet(preview, 'required:north')['kind'] == 'caliber', '参与量下降应归因豁免')
    require(facet(preview, 'burn')['kind'] == 'caliber', '燃烧转清除应归因豁免')
    call('/ferry/exemptions', {'base': 0, 'note': '维护单更正：补记北岸 [40, 55)', 'exemptions': draft}, 201)
    cross = call('/ferry/contrast?end=60&origin=1&target=2&origin_caliber=0&target_caliber=1')
    require(facet(cross, 'gate')['kind'] == 'joint', '确认后对照应复演共同才现')
    legacy = call('/ferry/contrast?end=60&origin=1&target=2')
    require(legacy['coverage_changes']['north']['gained'] == [[20, 35]], '现有对照应显示补采覆盖')


CHECKS = {function.__name__: function for function in
          (register, ingest, coverage, budget, burn, compare, preview, seal, trace, verify,
           revision, interact)}


def run(name):
    if name != 'all' and name not in CHECKS:
        raise Problem(f'核验项不存在：{name}')
    selected = list(CHECKS) if name == 'all' else [name]
    for key in selected:
        with endpoint() as call:
            CHECKS[key](call)
        print(f'通过 · {key}')
