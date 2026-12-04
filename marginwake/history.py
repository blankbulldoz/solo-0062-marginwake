"""燃烧履历：把逐分钟双窗状态整理成可追查的连续触发/恢复履历。

每个可核算分钟先复用既有双窗口径得到三态结论：
- active：长窗、短窗在同一水位都证明超限
- clear：至少一个可信窗证明低于阈值
- unknown：证据未决（缺测、跨界或请求量不足），不能当作超限或清除

履历状态机在三态分钟序列上运行：
- 连续 ``trigger_limit`` 个 active 分钟才确认一次触发（首次满足触发条件）
- 履历打开后，连续 ``recover_limit`` 个 clear 分钟才确认恢复（满足恢复条件）
- unknown 分钟把超限累计和清除累计同时清零，两类累计都必须等证据回来后
  重新积累；但已经确认过的履历保持打开，状态记为 pending（正在发生但证据不足）
"""
from . import burn
from .intervals import union
from .report import compute

IDLE = 'idle'
ARMING = 'arming'
ACTIVE = 'active'
PENDING = 'pending'
CLEARING = 'clearing'

TRIGGERED = 'triggered'
RECOVERED = 'recovered'


def rules(trigger_limit, recover_limit):
    return [
        f'连续 {trigger_limit} 个长窗、短窗均超限的分钟才确认触发；未决分钟会中断超限累计并清零。',
        f'履历打开后，连续 {recover_limit} 个可证清除的分钟才确认恢复；未决分钟使清除累计从零重新开始。',
        '证据未决分钟既不计入超限也不计入清除；未确认的触发须重新积累，已经确认的履历不会被缺口关闭。',
    ]


def window_missing(view):
    spans = []
    for row in view['sources'].values():
        spans.extend(tuple(span) for span in row['missing'])
    return [list(span) for span in union(spans)]


def minute_views(contract, readings, revision, end):
    """逐分钟复用正式核算，返回最早可核算分钟到 end 的双窗视图。"""
    first = max(contract['policy']['long_window'], contract['policy']['budget_window'])
    views = {}
    for tick in range(first, end + 1):
        report = compute(contract, readings, revision, tick)
        short, long = report['windows']['short'], report['windows']['long']
        missing = [list(span) for span in union(
            tuple(span) for span in window_missing(short) + window_missing(long))]
        sources = sorted({name for view in (short, long) for name, row in view['sources'].items()
                          if row['missing']})
        views[tick] = {
            'tick': tick, 'state': burn.agreement(short, long),
            'short': {'state': short['state'], 'low': short['low'], 'high': short['high'],
                      'span': short['span'], 'missing': window_missing(short)},
            'long': {'state': long['state'], 'low': long['low'], 'high': long['high'],
                     'span': long['span'], 'missing': window_missing(long)},
            'missing': missing, 'missing_sources': sources,
        }
    return first, views


def _merge_spans(ticks):
    spans = []
    for tick in sorted(ticks):
        if spans and tick == spans[-1][1]:
            spans[-1][1] = tick + 1
        else:
            spans.append([tick, tick + 1])
    return spans


def run_state_machine(views, first, trigger_limit, recover_limit):
    over_streak = clear_streak = 0
    episode = None
    episodes = []
    minutes = []
    for tick in range(first, max(views) + 1):
        view = views[tick]
        state = view['state']
        event = None
        if state == 'active':
            over_streak += 1
            clear_streak = 0
            if episode is None:
                if over_streak >= trigger_limit:
                    episode = {'index': len(episodes) + 1, 'onset': tick - trigger_limit + 1,
                               'triggered': tick, 'trigger_basis': [],
                               'clear_from': None, 'recovered': None, 'recovery_basis': [],
                               'status': 'open'}
                    episodes.append(episode)
                    event = TRIGGERED
                    phase = ACTIVE
                else:
                    phase = ARMING
            else:
                phase = ACTIVE
        elif state == 'clear':
            clear_streak += 1
            over_streak = 0
            if episode is None:
                phase = IDLE
            elif clear_streak >= recover_limit:
                episode['clear_from'] = tick - recover_limit + 1
                episode['recovered'] = tick
                episode['status'] = 'closed'
                event = RECOVERED
                episode = None
                phase = IDLE
            else:
                phase = CLEARING
        else:
            over_streak = clear_streak = 0
            phase = PENDING if episode is not None else IDLE
        if episode is not None:
            view['episode'] = episode['index']
            if event == TRIGGERED:
                episode['trigger_basis'] = list(range(episode['onset'], tick + 1))
        else:
            view['episode'] = None
        view.update({'phase': phase, 'event': event,
                     'over_streak': over_streak, 'clear_streak': clear_streak})
        minutes.append(view)
    for entry in episodes:
        owned = [row for row in minutes if row['episode'] == entry['index']]
        entry['active_spans'] = _merge_spans(row['tick'] for row in owned if row['phase'] == ACTIVE)
        entry['pending_spans'] = _merge_spans(row['tick'] for row in owned if row['phase'] == PENDING)
        entry['clearing_spans'] = _merge_spans(row['tick'] for row in owned if row['phase'] == CLEARING)
        if entry['status'] == 'open':
            entry['recovery_basis'] = []
        else:
            entry['recovery_basis'] = list(range(entry['clear_from'], entry['recovered'] + 1))
    return minutes, episodes


def _carry_in(minutes, episodes, start):
    before = [row for row in minutes if row['tick'] < start]
    if not before:
        return None
    last = before[-1]
    open_episode = next((entry for entry in episodes if entry['status'] == 'open'
                         and entry['onset'] < start), None)
    if open_episode is not None:
        active_before = [row['tick'] for row in before
                         if row['episode'] == open_episode['index'] and row['state'] == 'active']
        unknown_before = [row['tick'] for row in before
                          if row['episode'] == open_episode['index'] and row['state'] == 'unknown']
        if last['phase'] == PENDING:
            basis = (f"履历 {open_episode['index']} 在分钟 {open_episode['triggered']} 已确认触发；"
                     f"起点前最后可证状态出现在分钟 {active_before[-1]}，随后 "
                     f"{unknown_before[0]}..{start - 1} 证据未决。未决只清零连续累计，"
                     '不会关闭已确认履历，因此片段内仍按进行中处理。')
        else:
            basis = (f"履历 {open_episode['index']} 在分钟 {open_episode['triggered']} 已确认触发，"
                     f"起点前已有 {len(active_before)} 个双窗超限分钟；证据缺口只清零连续累计，"
                     '不会关闭已确认履历。')
        return {
            'status': last['phase'], 'episode': open_episode['index'], 'basis': basis,
            'triggered': open_episode['triggered'], 'onset': open_episode['onset'],
            'observed_active_minutes': active_before,
            'unknown_minutes': unknown_before,
        }
    if last['over_streak']:
        return {
            'status': ARMING, 'episode': None,
            'basis': f"起点前已连续 {last['over_streak']} 个双窗超限分钟，尚未达到触发阈值，"
                     '超限累计在片段内继续计数。',
            'over_streak': last['over_streak'],
        }
    return None


def build(contract, readings, revision, start, end, trigger_limit, recover_limit):
    first, views = minute_views(contract, readings, revision, end)
    minutes, episodes = run_state_machine(views, first, trigger_limit, recover_limit)
    sliced = [row for row in minutes if start <= row['tick'] <= end]
    visible = []
    for entry in episodes:
        tail = entry['recovered'] if entry['status'] == 'closed' else end + 1
        if entry['onset'] <= end and tail >= start:
            visible.append({**entry,
                            'clipped_head': entry['onset'] < start,
                            'clipped_tail': entry['status'] == 'open' or entry['recovered'] > end})
    return {
        'workspace': contract['id'], 'revision': revision,
        'span': [start, end], 'first_computable': first,
        'trigger_limit': trigger_limit, 'recover_limit': recover_limit,
        'rules': rules(trigger_limit, recover_limit),
        'carry_in': _carry_in(minutes, episodes, start),
        'minutes': sliced, 'episodes': visible,
    }
