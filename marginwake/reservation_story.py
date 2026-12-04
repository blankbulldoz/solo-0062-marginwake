"""预算预占的可复演样例剧本。

``play(call, emit)`` 通过与生产相同的 HTTP 接口走完整个故事：
双发布组共享一个目标、各自单独可排而合计超额；重复提交找回结果；
撤回/确认消耗；新观测把最紧目标依次推向待核与额度不足；以及真实线程
并发竞争和「申请 / 新水位」两种提交先后的交错认定。

``verification.reservation`` 以静默方式调用本剧本做断言；
``python3 -m marginwake --reservation-story`` 以打印方式复演并输出时间线。
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from .demo import example
from .errors import Problem

DUO = '/duo-margin'
SHARED = 'shared-edge'
PAY = 'pay-api'
RISK = 'risk-auth'
CAPS = 'caps-gw'


def expect(condition, message):
    if not condition:
        raise Problem('复演断言失败：' + message)


def block_of(response, target):
    blocks = response.get('blocks', [])
    found = [b for b in blocks if b['target_id'] == target]
    expect(len(found) == 1, f'阻断报告应恰有目标 {target}，实际 {blocks}')
    return found[0]


def play(call, emit=lambda *_args: None):
    def line(text=''):
        emit(text)

    def section(title):
        line()
        line('=' * 72)
        line(title)
        line('=' * 72)

    def ledger():
        return call(DUO + '/reservations')

    def target(name):
        led = ledger()
        return next(t for t in led['targets'] if t['target_id'] == name), led

    # ------------------------------------------------------------------
    section('幕 0 · 搭建样例：duo-margin 契约 + 两批合成观测')
    contract = example('reservation-duo')
    call('', contract, 201)
    first = call(DUO + '/samples', example('reservation-duo-base'), 200)
    expect(first == {'revision': 1, 'inserted': 11}, '首批 11 个点应建立观测水位 1')
    line(f'已登记工作区 {contract["id"]}；首批观测导入：{first}')

    shared_reg = call(DUO + '/reservation-targets', {
        'target_id': SHARED, 'label': '共享入口预算',
        'assessment_end': 100, 'assessment_revision': 1,
        'basis': '初始可信水位：end=100 revision=1，引擎复算余量 30'}, 201)
    expect(shared_reg['water']['state'] == 'trusted', '共享目标首水位应为 trusted')
    expect(shared_reg['water']['margin'] == 30, '共享目标可信余量应为 30')
    expect(shared_reg['water']['detail']['budget_status'] == 'positive', '预算状态应为 positive')
    line(f'目标 {SHARED}（共享入口）按真实核算登记：水位序 {shared_reg["water"]["seq"]}，'
         f'end=100 rev=1，可信余量 {shared_reg["water"]["margin"]}（坏请求数）')

    for tid, label, margin in [(PAY, '支付链路目标', 100), (RISK, '风控链路目标', 80),
                               (CAPS, '网关扩容目标', 60)]:
        reg = call(DUO + '/reservation-targets', {
            'target_id': tid, 'label': label, 'revision': 1, 'margin': margin,
            'basis': f'{label}团队发布的可信余量快照'}, 201)
        expect(reg['water']['margin'] == margin and reg['water']['state'] == 'trusted',
               f'{tid} 应登记为 trusted 余量 {margin}')
        line(f'目标 {tid}（{label}）登记：可信余量 {margin}')

    # ------------------------------------------------------------------
    section('幕 1 · 排期前预检：两笔变更各自单独都能排')
    request_a = {'change_ref': 'CHG-RELEASE-A', 'items': [
        {'target': SHARED, 'bad_requests': 18}, {'target': PAY, 'bad_requests': 40}]}
    request_b = {'change_ref': 'CHG-RELEASE-B', 'items': [
        {'target': SHARED, 'bad_requests': 18}, {'target': RISK, 'bad_requests': 30}]}
    plan_a = call(DUO + '/reservations/plan', request_a, 200)
    plan_b = call(DUO + '/reservations/plan', request_b, 200)
    expect(plan_a['feasible'] is True and plan_b['feasible'] is True, '两笔变更单独预检均应可行')
    sa = next(p for p in plan_a['projections'] if p['target_id'] == SHARED)
    sb = next(p for p in plan_b['projections'] if p['target_id'] == SHARED)
    expect((sa['trusted_margin'], sa['requested'], sa['free']) == (30, 18, 30), 'A 预检共享余量口径不符')
    expect((sb['trusted_margin'], sb['requested'], sb['free']) == (30, 18, 30), 'B 预检共享余量口径不符')
    line('预检 CHG-RELEASE-A：共享目标申请 18 / 可信 30；支付目标申请 40 / 可信 100 → 可行')
    line('预检 CHG-RELEASE-B：共享目标申请 18 / 可信 30；风控目标申请 30 / 可信 80 → 可行')
    line('关键：两笔在共享目标上各要 18，单独看都不超过 30；合计 36 > 30。')

    # ------------------------------------------------------------------
    section('幕 2 · 排到一起：A 整笔占齐，B 被共享目标挡住且不留一半')
    receipt_a = call(DUO + '/reservations', request_a, 201)
    expect(receipt_a['status'] == 'held', 'A 应处于 held')
    a_items = {i['target_id']: i for i in receipt_a['items']}
    expect(set(a_items) == {SHARED, PAY}, 'A 应恰有两个目标行')
    expect(a_items[SHARED]['bad_requests'] == 18 and a_items[SHARED]['status'] == 'held', 'A 共享行应为 18 held')
    expect(a_items[SHARED]['margin_at_grant'] == 30, 'A 共享行应钉住授予时余量 30')
    shared_now, _ = target(SHARED)
    expect(shared_now['totals']['held'] == 18 and shared_now['totals']['free'] == 12,
           'A 落账后共享目标 held=18 free=12')
    pay_now, _ = target(PAY)
    expect(pay_now['totals']['held'] == 40 and pay_now['totals']['free'] == 60, '支付目标 held=40 free=60')
    line('CHG-RELEASE-A 占齐：共享 +18（已预占 18/30，尚余 12），支付 +40（尚余 60）。')

    blocked_b = call(DUO + '/reservations', request_b, 409)
    expect(blocked_b['accepted'] is False and blocked_b['blocked_targets'] == [SHARED],
           'B 应因共享目标被整笔拒绝')
    block_b = block_of(blocked_b, SHARED)
    expect(block_b['code'] == 'quota_exceeded', f'阻断码应为 quota_exceeded，实际 {block_b["code"]}')
    expect((block_b['water_seq'], block_b['revision'], block_b['end']) ==
           (shared_reg['water']['seq'], 1, 100), '阻断诊断须定位到挡路水位')
    expect((block_b['trusted_margin'], block_b['held'], block_b['consumed'],
            block_b['requested'], block_b['free'], block_b['shortfall']) == (30, 18, 0, 18, 12, 6),
           'B 的阻断数字应为 30 余量 / 18 已占 / 18 申请 / 余 12 / 缺口 6')
    line('CHG-RELEASE-B 被挡（HTTP 409），值守诊断：')
    line(f'  目标：{block_b["label"]}（{SHARED}）')
    line(f'  水位：台账水位序 {block_b["water_seq"]} · 观测版 revision {block_b["revision"]} · 结束分钟 {block_b["end"]}')
    line(f'  水位：可信余量 {block_b["trusted_margin"]}，已预占 {block_b["held"]}，'
         f'已消耗 {block_b["consumed"]}，本次申请 {block_b["requested"]}，'
         f'尚余 {block_b["free"]}，缺口 {block_b["shortfall"]}')
    line(f'  判定：{block_b["message"]}')

    b_view = call(DUO + f'/reservations/CHG-RELEASE-B')
    expect(b_view['status'] == 'rejected' and b_view['items'] == [], '被拒变更应可查且无预占行')
    risk_now, _ = target(RISK)
    expect(risk_now['totals']['held'] == 0 and risk_now['lines'] == [],
           'B 的私有目标风控不得落下任何预占（不能只落一半）')
    line('原子性核验：CHG-RELEASE-B 状态 rejected 且无预占行；风控目标 held=0、无行——整笔未落一半。')

    # 未知目标也走同一套整笔拒绝
    bad_unknown = call(DUO + '/reservations', {
        'change_ref': 'CHG-UNKNOWN', 'items': [
            {'target': SHARED, 'bad_requests': 1}, {'target': 'ghost-target', 'bad_requests': 5}]}, 409)
    expect(any(b['code'] == 'unknown_target' and b['target_id'] == 'ghost-target'
               for b in bad_unknown['blocks']), '未知目标应出现在阻断报告')
    shared_after_bad, _ = target(SHARED)
    expect(shared_after_bad['totals']['held'] == 18, '未知目标拒绝不得影响既有预占')
    line('跨目标申请含未登记目标时同样整笔拒绝，并逐项指出未知目标。')

    # 幂等：同号同内容找回原结果
    replay_a = call(DUO + '/reservations', request_a, 201)
    expect(replay_a == receipt_a, '重复提交 A 应原样返回首次收据')
    replay_b = call(DUO + '/reservations', request_b, 409)
    expect(replay_b == blocked_b, '重复提交 B 应原样返回首次阻断报告')
    conflict = call(DUO + '/reservations', {
        'change_ref': 'CHG-RELEASE-A', 'items': [{'target': SHARED, 'bad_requests': 1}]}, 409)
    expect(conflict.get('code') == 'change_ref_conflict', '同号不同单应 409 冲突')
    line('幂等核验：重复提交 CHG-RELEASE-A 取回同一收据（201），重复提交 CHG-RELEASE-B 取回同一份阻断（409）；'
         '同号改单返回 change_ref_conflict。')

    # ------------------------------------------------------------------
    section('幕 3 · 确认消耗与撤回边界（建立已消耗/可撤回两个视图）')
    request_c = {'change_ref': 'CHG-RELEASE-C', 'items': [
        {'target': SHARED, 'bad_requests': 4}, {'target': CAPS, 'bad_requests': 20}]}
    receipt_c = call(DUO + '/reservations', request_c, 201)
    expect(receipt_c['status'] == 'held', 'C 应占齐')
    line('CHG-RELEASE-C 申请共享 +4、网关扩容 +20：占齐（共享已占 22/30）。')

    confirmed_c = call(DUO + '/reservations/CHG-RELEASE-C/confirm',
                       {'note': '网关扩容已上线，坏请求按实际发生确认', 'evidence_ref': 'EV-CAPS-2026'}, 200)
    expect(confirmed_c['status'] == 'consumed' and confirmed_c['idempotent'] is False, 'C 应转为 consumed')
    expect(all(i['status'] == 'consumed' for i in confirmed_c['items']), 'C 的全部行应一并消耗')
    replay_confirm_c = call(DUO + '/reservations/CHG-RELEASE-C/confirm', {}, 200)
    expect(replay_confirm_c['status'] == 'consumed' and replay_confirm_c['idempotent'] is True,
           '重复确认应幂等返回 consumed')
    consumed_back = call(DUO + '/reservations/CHG-RELEASE-C/withdraw', {}, 409)
    expect(consumed_back.get('code') == 'already_consumed', '已消耗不得撤回')
    reject_settle = call(DUO + '/reservations/CHG-RELEASE-B/withdraw', {}, 409)
    expect(reject_settle.get('code') == 'change_not_held', '被拒变更无预占可结算')
    missing_settle = call(DUO + '/reservations/CHG-NOPE/confirm', {}, 404)
    expect(missing_settle.get('code') == 'change_not_found', '不存在的变更号应 404')

    shared_mid, _ = target(SHARED)
    caps_mid, _ = target(CAPS)
    expect(shared_mid['totals'] == {'trusted_margin': 30, 'held': 18, 'consumed': 4, 'released': 0,
                                    'withdrawable': 18, 'occupied': 22, 'free': 8,
                                    'over_occupied': 0},
           f'幕 3 末共享目标口径不符：{shared_mid["totals"]}')
    expect(caps_mid['totals']['consumed'] == 20 and caps_mid['totals']['free'] == 40,
           '扩容目标应已消耗 20、尚余 40')
    line('CHG-RELEASE-C 凭变更组确认（附耗用依据 EV-CAPS-2026 与事件序号）从预占视图转入已消耗：')
    line('  共享目标：可信 30 · 预占中(可撤回) 18（CHG-RELEASE-A）· 已消耗 4（CHG-RELEASE-C）· 尚余 8')
    line('  扩容目标：可信 60 · 已消耗 20 · 尚余 40；已消耗行不可撤回。')

    # ------------------------------------------------------------------
    section('幕 4 · 新观测到达：原最紧的共享目标转为「待核」')
    water_batch = example('reservation-duo-water')
    appended = call(DUO + '/samples', water_batch, 200)
    expect(appended == {'revision': 2, 'inserted': 3}, '新观测批次应推进到水位 2')
    line(f'新观测批次到达：{appended}（110/120/130 分钟出现坏请求抬升）。')

    water_pending = call(DUO + f'/reservation-targets/{SHARED}/water', {
        'assessment_end': 105, 'assessment_revision': 2}, 200)
    wp = water_pending['water']
    expect(wp['state'] == 'pending', 'end=105 跨界核算应为待核')
    expect(wp['detail']['budget_status'] == 'ambiguous', '预算状态应为 ambiguous')
    expect(abs(wp['detail']['remaining_low'] - (-69.03)) < 1e-9, '下界应为 -69.03')
    expect(abs(wp['detail']['remaining_high'] - 46.03) < 1e-9, '上界应为 46.03')
    line(f'发布新水位（end=105, revision=2，窗口 [5,105) 切开 [0,10] 与 [100,110] 两条跨界差量）：')
    line(f'  状态：{wp["state"]}（预算 {wp["detail"]["budget_status"]}）；'
         f'余量上下界 {wp["detail"]["remaining_low"]} ～ {wp["detail"]["remaining_high"]}')
    line(f'  保守下界为负 → 无可证明的可信整数余量，台账将该目标标记为待核（水位序 {wp["seq"]}）。')

    shared_pending, led_pending = target(SHARED)
    totals = shared_pending['totals']
    expect(totals['held'] == 18 and totals['consumed'] == 4 and totals['withdrawable'] == 18,
           '待核水位不得改动既有排期与消耗')
    expect(totals['over_occupied'] == 22 and totals['free'] == -22,
           '新快照 margin=0 下应显式暴露账面占用 22 与超占 22')
    a_live = next(c for c in led_pending['changes'] if c['change_ref'] == 'CHG-RELEASE-A')
    a_shared_line = next(i for i in a_live['items'] if i['target_id'] == SHARED)
    expect(a_live['status'] == 'held' and a_shared_line['status'] == 'held',
           '既有排期 A 在水位变化后仍为 held')
    expect(a_shared_line['grant_water_seq'] == shared_reg['water']['seq']
           and a_shared_line['margin_at_grant'] == 30, 'A 的预占仍钉在授予水位 1/余量 30')
    line(f'四类额度在待核水位下的承诺：')
    line(f'  已有排期：CHG-RELEASE-A 仍为 held（共享 18 + 支付 40），授予水位序 '
         f'{a_shared_line["grant_water_seq"]} / 余量 30 被钉住，系统不自动撤销；')
    line(f'  已消耗额度：CHG-RELEASE-C 的共享 4、扩容 20 保持 consumed，历史事实不回滚；')
    line(f'  可撤回额度：共享 {totals["withdrawable"]}（A 的 18）+ 支付 40（A），撤回通道仍开放；')
    line(f'  之后的申请：共享目标在新水位下不得承诺。')

    mix_blocked = call(DUO + '/reservations', {
        'change_ref': 'CHG-D-MIX', 'items': [
            {'target': SHARED, 'bad_requests': 6}, {'target': PAY, 'bad_requests': 10}]}, 409)
    mix_block = block_of(mix_blocked, SHARED)
    expect(mix_block['code'] == 'target_pending', '待核目标的新申请应判 target_pending')
    expect(mix_block['water_seq'] == wp['seq'] and mix_block['budget_status'] == 'ambiguous',
           '阻断必须引用最新待核水位')
    pay_after_mix, _ = target(PAY)
    expect(pay_after_mix['totals']['held'] == 40, '混单被拒时支付目标也不得落账')
    line(f'混单 CHG-D-MIX（共享 6 + 支付 10）被整笔拒绝：{mix_block["message"]}；'
         f'支付目标无新增行（held 仍为 40）。')

    pay_new = call(DUO + '/reservations', {
        'change_ref': 'CHG-D-PAY', 'items': [{'target': PAY, 'bad_requests': 10}]}, 201)
    expect(pay_new['status'] == 'held', '健康的支付目标仍可独立承诺')
    pay_now, _ = target(PAY)
    expect(pay_now['totals']['held'] == 50 and pay_now['totals']['free'] == 50,
           '支付目标 held=50 free=50')
    line('不碰待核目标的 CHG-D-PAY（支付 +10）照常占齐：支付 held 50 / 尚余 50。'
         '降级是逐目标生效的。')

    plan_shared = call(DUO + '/reservations/plan', {
        'change_ref': 'CHG-PLAN-X', 'items': [{'target': SHARED, 'bad_requests': 1}]}, 200)
    expect(plan_shared['feasible'] is False and plan_shared['blocks'][0]['code'] == 'target_pending',
           '预检也必须按最新水位拒绝待核目标')

    # ------------------------------------------------------------------
    section('幕 5 · 水位再恶化：共享目标出现额度不足')
    water_exhausted = call(DUO + f'/reservation-targets/{SHARED}/water', {
        'assessment_end': 110, 'assessment_revision': 2}, 200)
    we = water_exhausted['water']
    expect(we['state'] == 'insufficient', 'end=110 核算应为 insufficient')
    expect(we['detail']['budget_status'] == 'exhausted', '预算状态应为 exhausted')
    expect(we['detail']['remaining_low'] == -53.0 and we['detail']['remaining_high'] == -53.0,
           'end=110 余量应确认为 -53')
    line(f'发布第三档水位（end=110, revision=2，窗口 [10,110) 含坏请求抬升段）：'
         f'state={we["state"]}，预算 {we["detail"]["budget_status"]}，确定余量 {we["detail"]["remaining_low"]}。')

    e_blocked = call(DUO + '/reservations', {
        'change_ref': 'CHG-E-SHARED', 'items': [{'target': SHARED, 'bad_requests': 5}]}, 409)
    e_block = block_of(e_blocked, SHARED)
    expect(e_block['code'] == 'target_exhausted', '耗尽水位应判 target_exhausted')
    expect(e_block['water_seq'] == we['seq'], '阻断应引用耗尽水位序')
    line(f'新申请 CHG-E-SHARED（共享 +5）被挡：{e_block["message"]}')

    withdrawn_a = call(DUO + '/reservations/CHG-RELEASE-A/withdraw',
                       {'note': '共享水位待核，发布组撤回排期'}, 200)
    expect(withdrawn_a['status'] == 'released' and withdrawn_a['idempotent'] is False,
           'A 撤回后应为 released')
    shared_after_wd, led_after_wd = target(SHARED)
    pay_after_wd, _ = target(PAY)
    expect(shared_after_wd['totals']['held'] == 0
           and shared_after_wd['totals']['released'] == 18
           and shared_after_wd['totals']['consumed'] == 4,
           '撤回只释放 A 的共享 18；C 的已消耗 4 保留')
    expect(pay_after_wd['totals']['held'] == 10, 'A 的支付 40 同步释放，仅剩 D-PAY 的 10')
    line('CHG-RELEASE-A 整笔撤回（共享 18 + 支付 40 同时释放）：')
    line('  共享：held/可撤回 18 → 0，累计撤回 18；已消耗 4（CHG-RELEASE-C）不受影响；')
    line('  支付：held 40 → 10（CHG-D-PAY 仍在排期）。')

    replay_wd = call(DUO + '/reservations/CHG-RELEASE-A/withdraw', {}, 200)
    expect(replay_wd['idempotent'] is True and replay_wd['status'] == 'released', '重复撤回应幂等')
    confirm_released = call(DUO + '/reservations/CHG-RELEASE-A/confirm', {}, 409)
    expect(confirm_released.get('code') == 'already_released', '已撤回不能确认消耗')
    retry_shared = call(DUO + '/reservations', {
        'change_ref': 'CHG-E2-SHARED', 'items': [{'target': SHARED, 'bad_requests': 5}]}, 409)
    expect(block_of(retry_shared, SHARED)['code'] == 'target_exhausted',
           '撤回释放台账占用不能修复新水位的额度不足')
    line('重复撤回幂等；已撤回的 A 不能再确认消耗；撤回后再申共享目标仍被 target_exhausted 挡住——'
         '释放的是台账持有，不是观测到的可信余量。')

    pay_full = call(DUO + '/reservations', {
        'change_ref': 'CHG-F-PAY', 'items': [{'target': PAY, 'bad_requests': 90}]}, 201)
    expect(pay_full['status'] == 'held', '支付尚余 90 应可整笔占齐')
    pay_blocked = call(DUO + '/reservations', {
        'change_ref': 'CHG-G-PAY', 'items': [{'target': PAY, 'bad_requests': 1}]}, 409)
    pb = block_of(pay_blocked, PAY)
    expect(pb['code'] == 'quota_exceeded' and pb['shortfall'] == 1, '支付满额后 1 也应被挡且缺口 1')
    line('之后的申请在健康目标上仍按各自水位承诺：CHG-F-PAY 申请支付 90 正好占齐（held=100/100）；'
         'CHG-G-PAY 再要 1 被挡（缺口 1）。')

    # ------------------------------------------------------------------
    section('幕 6 · 真实并发：10 个申请同时抢 100 份余量（每笔 12）')
    race_target = call(DUO + '/reservation-targets', {
        'target_id': 'race-pool', 'label': '并发竞争目标', 'revision': 1, 'margin': 100}, 201)
    barrier = threading.Barrier(10)

    def race_worker(index):
        barrier.wait()
        status, data = call(DUO + '/reservations', {
            'change_ref': f'RACE-{index:02d}',
            'items': [{'target': 'race-pool', 'bad_requests': 12}]}, expected=None)
        return index, status, data

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(race_worker, range(10)))
    successes = [o for o in outcomes if o[1] == 201]
    failures = [o for o in outcomes if o[1] == 409]
    expect(len(successes) == 8, f'10×12 抢 100 应恰有 8 笔成功，实际成功 {len(successes)}')
    expect(len(failures) == 2 and all(o[2]['blocks'][0]['code'] == 'quota_exceeded' for o in failures),
           '其余 2 笔应收到配额不足阻断')
    race_view, _ = target('race-pool')
    expect(race_view['totals']['held'] == 96, '并发后竞争目标 held 必须恰为 96，不得超占')
    line(f'并发结果：{len(successes)} 笔占齐（8×12=96 ≤ 100），{len(failures)} 笔被挡；'
         f'台账 held={race_view["totals"]["held"]}，无超占、无半笔。')
    race_ref = successes[0][2]['change_ref']
    race_replay = call(DUO + '/reservations', {
        'change_ref': race_ref, 'items': [{'target': 'race-pool', 'bad_requests': 12}]}, 201)
    expect(race_replay == successes[0][2], '并发成功单的重放仍返回同一收据')

    # ------------------------------------------------------------------
    section('幕 7 · 并发申请与新水位交错：两种提交先后都可复演')
    call(DUO + '/reservation-targets', {
        'target_id': 'order-apply-first', 'label': '交错序·申请先', 'revision': 1, 'margin': 30}, 201)
    oaf = call(DUO + '/reservations', {
        'change_ref': 'OAF-1', 'items': [{'target': 'order-apply-first', 'bad_requests': 20}]}, 201)
    expect(oaf['status'] == 'held', '申请先提交时应按 trusted 30 占齐 20')
    oaf_water = call(DUO + f'/reservation-targets/order-apply-first/water', {
        'revision': 2, 'margin': 0, 'state': 'pending',
        'basis': '交错演示：申请提交后新观测使目标待核',
        'detail': {'budget_status': 'ambiguous', 'note': 'apply committed before water'}}, 200)
    expect(oaf_water['water']['state'] == 'pending', '随后发布的水位应为 pending')
    oaf_live = call(DUO + '/reservations/OAF-1')
    expect(oaf_live['status'] == 'held', '先成立的排期不被后到水位撤销')
    oaf_block = call(DUO + '/reservations', {
        'change_ref': 'OAF-2', 'items': [{'target': 'order-apply-first', 'bad_requests': 5}]}, 409)
    expect(block_of(oaf_block, 'order-apply-first')['water_seq'] == oaf_water['water']['seq'],
           '后到的新申请必须按新水位阻断')
    line(f'序 A（申请先、水位后）：OAF-1 按授予水位序 {oaf["items"][0]["grant_water_seq"]}'
         f'（trusted 可信余量 30）申请 20 占齐并钉住该快照；水位序 {oaf_water["water"]["seq"]}'
         f' 转待核后 OAF-1 仍是有效排期，OAF-2 按新水位被挡。')

    call(DUO + '/reservation-targets', {
        'target_id': 'order-water-first', 'label': '交错序·水位先', 'revision': 1, 'margin': 30}, 201)
    owf_water = call(DUO + '/reservation-targets/order-water-first/water', {
        'revision': 2, 'margin': 0, 'state': 'pending',
        'basis': '交错演示：新水位先于申请提交',
        'detail': {'budget_status': 'missing', 'note': 'water committed before apply'}}, 200)
    owf_block = call(DUO + '/reservations', {
        'change_ref': 'OWF-1', 'items': [{'target': 'order-water-first', 'bad_requests': 20}]}, 409)
    owf_b = block_of(owf_block, 'order-water-first')
    expect(owf_b['code'] == 'target_pending' and owf_b['water_seq'] == owf_water['water']['seq'],
           '水位先提交时申请必须按待核水位拒绝')
    line(f'序 B（水位先、申请后）：水位序 {owf_water["water"]["seq"]} 先把目标置为待核，'
         f'OWF-1 的 20 申请直接按该水位被挡，不落任何行。')
    line('认定规则：每个申请/结算/水位发布都是一个 BEGIN IMMEDIATE 写事务，SQLite 写锁把它们'
         '排成全序；事件 seq 即提交先后。谁先提交，判定就对谁看到的水位快照负责，两种交错'
         '序由此都有确定结果。')

    # ------------------------------------------------------------------
    section('收尾 · 最终台账快照（四类承诺对照）')
    final = ledger()
    for tid in (SHARED, PAY, RISK, CAPS, 'race-pool', 'order-apply-first', 'order-water-first'):
        t = next(x for x in final['targets'] if x['target_id'] == tid)
        w = t['water']
        z = t['totals']
        line(f'  {tid:18s} 水位={w["state"]:12s} seq={w["seq"]:>3} rev={w["revision"]} '
             f'M={w["margin"]:>4} | held/可撤回={z["held"]:>4} consumed={z["consumed"]:>4} '
             f'released={z["released"]:>4} free={z["free"]:>5}')
    held_changes = [c['change_ref'] for c in final['changes'] if c['status'] == 'held']
    consumed_changes = [c['change_ref'] for c in final['changes'] if c['status'] == 'consumed']
    released_changes = [c['change_ref'] for c in final['changes'] if c['status'] == 'released']
    rejected_changes = [c['change_ref'] for c in final['changes'] if c['status'] == 'rejected']
    line(f'  排期(held)：{held_changes}')
    line(f'  已消耗(consumed)：{consumed_changes}')
    line(f'  已撤回(released)：{released_changes}')
    line(f'  未占齐(rejected，凭变更号可找回)：{rejected_changes}')
    line()
    line('复演完成：原子占齐、幂等找回、撤回/消耗边界、水位交错与并发线性化均符合预期。')
    return {'sequence': final['sequence'], 'targets': len(final['targets']),
            'held_changes': held_changes, 'consumed_changes': consumed_changes,
            'released_changes': released_changes, 'rejected_changes': rejected_changes}


def seed_demo_scenario(service):
    """为 ``--demo`` 的工作台预置幕 1–3 的样例状态（A 持有、B 被拒、C 已消耗）。"""
    contract = example('reservation-duo')
    workspace = contract['id']
    if not any(entry['id'] == workspace for entry in service.list_workspaces()):
        service.register(contract)
        service.append(workspace, example('reservation-duo-base'))
        service.append(workspace, example('reservation-duo-water'))
    ledger = service.reservation_ledger(workspace)
    if any(t['target_id'] == SHARED for t in ledger['targets']):
        return workspace
    service.register_reservation_target(workspace, {
        'target_id': SHARED, 'label': '共享入口预算',
        'assessment_end': 100, 'assessment_revision': 1,
        'basis': '复演样例初始可信水位（end=100 rev=1，余量 30）'})
    service.register_reservation_target(workspace, {
        'target_id': PAY, 'label': '支付链路目标', 'revision': 1, 'margin': 100})
    service.register_reservation_target(workspace, {
        'target_id': RISK, 'label': '风控链路目标', 'revision': 1, 'margin': 80})
    service.register_reservation_target(workspace, {
        'target_id': CAPS, 'label': '网关扩容目标', 'revision': 1, 'margin': 60})
    service.apply_reservation(workspace, request_a_seed())
    try:
        service.apply_reservation(workspace, request_b_seed())
    except Problem:
        pass
    service.apply_reservation(workspace, {
        'change_ref': 'CHG-RELEASE-C', 'items': [
            {'target': SHARED, 'bad_requests': 4}, {'target': CAPS, 'bad_requests': 20}]})
    service.settle_reservation(workspace, 'CHG-RELEASE-C', 'confirm',
                              {'note': '网关扩容已上线', 'evidence_ref': 'EV-CAPS-2026'})
    return workspace


def request_a_seed():
    return {'change_ref': 'CHG-RELEASE-A', 'items': [
        {'target': SHARED, 'bad_requests': 18}, {'target': PAY, 'bad_requests': 40}]}


def request_b_seed():
    return {'change_ref': 'CHG-RELEASE-B', 'items': [
        {'target': SHARED, 'bad_requests': 18}, {'target': RISK, 'bad_requests': 30}]}
