"""夜守燃烧履历复演：在临时库上走一遍完整值守叙事并打印可追查时点。

用法：python3 -I tools/nightwatch_walkthrough.py

复演内容与 web 页面、HTTP 接口共用同一套生产代码（marginwake.service）：
1. 导入契约与初始观测（缺 tick 33，含两段证据空缺），整理事前水位履历；
2. 补入较早观测 tick 33，在同一区间回算补采后的履历并逐分钟对照；
3. 演示从事件中间开始的片段如何凭 carry-in 说明“已在进行”；
4. 演示连续超限、连续清除阈值可配置；
5. 给出回到长窗、短窗和源缺口页面的核对入口。
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from marginwake.service import Service  # noqa: E402

EXAMPLES = ROOT / 'examples'
WS = 'nightwatch'
TRIGGER = RECOVER = 3
SPAN = (30, 90)
PHASE_LABEL = {
    'idle': '无进行中履历', 'arming': '超限累计中', 'active': '燃烧进行中',
    'pending': '证据不足保持中', 'clearing': '恢复累计中',
}
STATE_LABEL = {'active': '双窗超限', 'clear': '可证清除', 'unknown': '证据未决'}


def load(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def line(title):
    print('\n' + '=' * 72 + f'\n{title}\n' + '=' * 72)


def print_episodes(history):
    for episode in history['episodes']:
        head = f"履历 {episode['index']}（{ '进行中' if episode['status'] == 'open' else '已关闭' }）"
        print(f'  {head}')
        print(f"    首次满足触发：分钟 {episode['triggered']}，超限起点 {episode['onset']}，"
              f"依据分钟 {episode['trigger_basis']}")
        print(f"    燃烧进行区间：{episode['active_spans'] or '无'}")
        print(f"    证据未决区间：{episode['pending_spans'] or '无'}（未决只清零连续累计，不关闭履历）")
        if episode['status'] == 'closed':
            print(f"    首个清除分钟：{episode['clear_from']}，满足恢复：分钟 {episode['recovered']}，"
                  f"依据分钟 {episode['recovery_basis']}")
        else:
            print('    恢复条件尚未满足，履历保持打开。')


def main():
    with tempfile.TemporaryDirectory(prefix='nightwatch-') as folder:
        service = Service(Path(folder) / 'nightwatch.sqlite')
        service.register(load('nightwatch'))
        service.append(WS, load('nightwatch-base'))

        line('1. 事前水位（revision=1）：tick 33 与两段空缺都缺证据')
        before = service.burn_history(WS, *SPAN, TRIGGER, RECOVER, revision=1)
        print_episodes(before)
        blocked = [m['tick'] for m in before['minutes']
                   if m['state'] == 'unknown' and m['tick'] < 46]
        print(f'  滚动分钟 {blocked[0]}..{blocked[-1]} 全部证据未决，超限累计无法成立，'
              '第一段燃烧没有被确认——这正是“把空缺误记成已清除”的反面。')

        line('2. 补采较早观测 tick 33（revision=2）后，同一区间回算履历')
        service.append(WS, load('nightwatch-backfill'))
        after = service.burn_history(WS, *SPAN, TRIGGER, RECOVER, revision=2)
        print_episodes(after)
        before_map = {m['tick']: m for m in before['minutes']}
        changed = [m['tick'] for m in after['minutes']
                   if (before_map[m['tick']]['state'], before_map[m['tick']]['phase'])
                   != (m['state'], m['phase'])]
        print(f'  一条较早观测改变了 {len(changed)} 个滚动分钟的履历：'
              f'{changed[0]}..{changed[-1]}（不止一个滚动分钟）。')

        line('3. 复演四要素逐分钟定位（补采后水位）')
        wanted = {38: '首次满足触发', 46: '短暂未决开始（短窗 46..52 未决）',
                  53: '持续未决开始（短窗恢复超限、长窗仍记缺口，至 62）',
                  65: '满足恢复条件、履历关闭', 70: '再次超限触发',
                  78: '第二段空缺，履历再次保持未决'}
        for minute in after['minutes']:
            if minute['tick'] in wanted:
                extra = f"缺口源 {minute['missing_sources']}" if minute['missing_sources'] else '证据完整'
                print(f"  分钟 {minute['tick']:>2}：{STATE_LABEL[minute['state']]} / "
                      f"{PHASE_LABEL[minute['phase']]} · {wanted[minute['tick']]} · {extra}")

        line('4. 查询片段从事件中间开始：carry-in 凭什么说它已在进行')
        for start, end in ((50, 62), (85, 90)):
            view = service.burn_history(WS, start, end, TRIGGER, RECOVER, revision=2)
            print(f'  片段 [{start}, {end}] 的承接说明：{view["carry_in"]["basis"]}')

        line('5. 连续阈值可配置（触发 5 分钟、恢复 4 分钟）')
        strict = service.burn_history(WS, *SPAN, 5, 4, revision=2)
        for episode in strict['episodes']:
            print(f"  履历 {episode['index']}：触发 {episode['triggered']}，"
                  f"恢复 {episode['recovered'] if episode['recovered'] is not None else '未满足'}")

        line('6. 回到原页面核对的入口')
        sample = next(m for m in after['minutes'] if m['tick'] == 46)
        print('  长窗/短窗状态：GET /assessment?end=<分钟>，windows.short 与 windows.long')
        print(f"  分钟 46 长窗跨度 {sample['long']['span']}、短窗跨度 {sample['short']['span']}，"
              f'两窗缺口 {sample["missing"]}')
        print('  源缺口证据：GET /trace/north?end=<分钟> 与 /trace/south?end=<分钟>，'
              f'缺口源 {sample["missing_sources"]}')
        print('\n复演结束：所有结论均由同一观测水位确定性回算，可在浏览器同一页面复现。')


if __name__ == '__main__':
    main()
