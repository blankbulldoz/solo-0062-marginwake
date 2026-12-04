# 预算预占台账（Budget Reservation Ledger）

> 适用版本：裕刻 Marginwake · 任务 `solo-0062-marginwake`
> 实现入口：`marginwake/reservations.py`（领域）、`marginwake/reservation_story.py`（可复演剧本）、
> `marginwake/routes.py`（HTTP）、`web/reservations.js`（工作台面板）。
> 一键复演：`python3 -m marginwake --reservation-story`
> 核验：`python3 -m marginwake --check=reservation`（已包含在 `--check all`）

## 1. 要解决的问题

几个发布组各自手里都有一张「绿色凭证」，单独排期时每个目标都显示有余量；
排到同一张排期表上才发现，多个变更在同一个 SLO 目标上用的是**同一份可信误差预算余量**。
本功能在裕刻里增加一本**预算预占台账**：

- 一次变更可以对**几个已有目标**分别申请「坏请求额度」；
- 同一个目标上的所有预占，按**同一份可信余量快照**共享，不再各看各的绿色；
- 一笔多目标申请是**一个原子事务**：全部目标占齐才落账，任一目标被挡则整笔拒绝，
  不会出现跨目标只落一半；
- 阻断回执必须能让值守看到**具体是哪个目标、在哪一个水位、余量/已占/申请/缺口各是多少**；
- 变更组可以**撤回**（释放持有）或**确认消耗**（把预占转成已消耗）；
- 同一个变更号重复提交，能**找回第一次的结果**（成功收据或阻断报告），不会产生第二笔；
- 新观测推进水位后，目标可能从「可信」转为**待核**或**额度不足**；文档第 6 节给出此时
  已有排期、已消耗额度、可撤回额度、之后申请各自能承诺什么。

## 2. 领域模型

台账挂在工作区下（`/api/margin/v1/workspaces/{id}/reservations`），包含五类事实：

| 对象 | 表 | 含义 |
|---|---|---|
| 预算目标 `target` | `reservation_target` | 一个已有 SLO 目标的额度池，带当前可信水位快照 |
| 水位发布 `water` | `reservation_water` | 目标每一次水位发布的历史（序号、观测版、结束分钟、状态、整数余量、明细） |
| 变更 `change` | `reservation_change` | 一个变更号的申请单与首次结果（幂等键） |
| 预占行 `line` | `reservation_line` | 变更在每个目标上的一行额度，带授予时水位与余量 |
| 事件 `event` | `reservation_event` | 台账全序事件流（登记/发水位/申请/拒绝/撤回/确认），`seq` 即提交顺序 |

**目标水位状态**三态：

- `trusted`：证据足够且保守下界严格为正，`margin = floor(预算下界)`，可以受理新申请；
- `pending`（待核）：覆盖不足、归属未决（`ambiguous`）、请求量不足、无请求或无参与时段；
  不给出可承诺整数余量（快照 `margin=0`），新申请一律 `target_pending` 拒绝；
- `insufficient`（额度不足）：预算上界 `high ≤ 0`（`exhausted`），新申请一律
  `target_exhausted` 拒绝。

水位有两种发布方式：

1. **评估水位**：`{assessment_end, assessment_revision}`，服务端直接复用既有核算边界
   （`windows.describe` + `budget.remaining` 的精确 `Fraction` 上下界）求状态与整数余量，
   页面/剧本里的关键数字全部由真实核算引擎算出，不是手写常量；
2. **显式快照**：`{revision, margin, state, basis, detail}`，供外部可信系统（或人工值守）
   发布一份已确认的整数余量。

每次发布都分配一个工作区全局递增的事件序号 `water_seq`，并在 `reservation_water`
留痕。预占行在落账时**钉住**当时的 `water_seq / revision / margin_at_grant`。

### 会计口径

对目标 `T` 的当前快照 `M`（当前水位的可信整数余量）：

- `held(T)`：所有 `status=held` 行的金额合计 —— 即**预占中、可撤回**的额度；
- `consumed(T)`：所有 `status=consumed` 行合计 —— 已确认耗用，永久扣减；
- `released(T)`：所有 `status=released` 行合计 —— 累计撤回、已回池；
- `occupied(T) = held + consumed`；
- **可新申请额 `free(T) = M − held − consumed`**；
- `over_occupied(T) = max(0, held + consumed − M)`：新水位把 `M` 压到低于账面占用时显式报警。

准入判定（`reservations.evaluate`，试算与正式申请共用同一函数）：

1. 目标未登记 → 阻断码 `unknown_target`；
2. 当前水位不是 `trusted` → `target_pending` / `target_exhausted`，诊断引用最新水位与核算明细；
3. `requested > free` → `quota_exceeded`，给出 `shortfall = requested − free`；
4. 一次申请里同一目标出现多行时先合并金额；一次申请最多 32 个目标、单笔额度上限 10¹²。

> 口径说明：`M` 是「当前可信水位下还可被台账承诺的坏请求数」。已确认消耗是变更组对
> 「这批坏请求已经发生」的确认，因此与 held 一样占用池容，不能在确认后又被新申请重复承诺。
> 撤回行不占用（金额已回到 `free`）。当新水位发布替换 `M` 时，历史行不被改写，
> `free/over_occupied` 按新快照重算——这正是第 6 节交错语义的基础。

## 3. 状态机

变更单状态：`held`（已占齐）→ `consumed`（整笔确认消耗）或 `released`（整笔撤回）；
申请失败的变更单为 `rejected`（仅用于幂等找回，没有任何预占行）。

```
                 POST /reservations（多目标 items）
        ┌──────────────────────────────────────────────┐
        │  事务内逐目标判定：全部满足？                  │
        │  是 → 写 change(held) + 每目标 line(held)     │
        │  否 → 写 change(rejected) + 阻断报告，无 line  │
        └──────────────┬───────────────────────────────┘
                       │
        POST .../{ref}/confirm   POST .../{ref}/withdraw
        held ──────────────────▶ consumed（全部行，不可逆）
        held ──────────────────▶ released（全部行，额度回池）

        consumed --withdraw--> 409 already_consumed
        released --confirm---> 409 already_released
        rejected --settle----> 409 change_not_held
        对已处于目标态的重复结算：200 + idempotent=true（幂等返回当前视图）
```

结算以**整笔变更**为单位、在同一事务内迁移全部行（`UPDATE ... WHERE status='held'`
并校验行数等于行数），所以跨目标结算也不会只落一半。

## 4. HTTP 接口

前缀仍是 `/api/margin/v1/workspaces`，`{id}` 为工作区标识；写入 `application/json`。
所有错误返回 `{"error": "...", ...结构化字段}`，阻断时 HTTP 409 且带 `blocks` 数组。

| 方法与路径 | 作用 |
|---|---|
| `GET /{id}/reservations` | 台账全貌：目标（当前水位+四类合计+行）、最近 100 个变更、最近 100 条事件 |
| `POST /{id}/reservation-targets` | 登记目标与首份 trusted 水位。体：`target_id,label` + 显式 `revision,margin[,basis]` 或评估 `assessment_end,assessment_revision[,basis]` |
| `POST /{id}/reservation-targets/{target}/water` | 发布新水位（同两种水位体；显式可带 `state,detail`） |
| `POST /{id}/reservations/plan` | 只试算不落账：`{change_ref, items:[{target,bad_requests}]}` → `{feasible, blocks, projections}` |
| `POST /{id}/reservations` | 申请预占：`{change_ref, items}`；成功 201 返回变更视图；阻断 409 返回阻断报告；同号同体重放返回首次结果 |
| `GET /{id}/reservations/{change_ref}` | 读取变更当前视图（含每行状态与授予水位） |
| `POST /{id}/reservations/{change_ref}/withdraw` | 整笔撤回，体可空或 `{note}` |
| `POST /{id}/reservations/{change_ref}/confirm` | 整笔确认消耗，体 `{note?, evidence_ref?}`（`evidence_ref` 为耗用依据编号，如封存凭证号） |

### 阻断回执示例（幕 2 的真实响应）

```json
{
  "error": "变更 CHG-RELEASE-B 未能占齐：1 个目标在当前水位挡住排期，整笔未落账",
  "change_ref": "CHG-RELEASE-B",
  "accepted": false,
  "blocked_targets": ["shared-edge"],
  "blocks": [{
    "target_id": "shared-edge", "label": "共享入口预算",
    "code": "quota_exceeded",
    "water_seq": 1, "revision": 1, "end": 100, "state": "trusted",
    "trusted_margin": 30, "held": 18, "consumed": 0,
    "requested": 18, "free": 12, "shortfall": 6,
    "message": "目标 共享入口预算（shared-edge）在水位 1（观测版 1）可信余量 30，已预占 18、已消耗 0，尚余 12；本次申请 18，缺口 6"
  }]
}
```

## 5. 可复演样例：两个变更只共享一个目标，各自能排、一起超额

样例数据全部为合成数据，位于 `examples/`：

- `reservation-duo.json`：工作区 `duo-margin`，单采集源 `edge`，
  `slo_ppm=990000`（容许坏请求比例 `1%`）、预算窗 100 分钟、`max_gap=10`；
- `reservation-duo-base.json`：水位 1 的 11 个点（t=0…100 每 10 分钟），
  每段增量 `+1000` 请求、`+7` 坏请求。窗口 `[0,100)` 内合计 **10000 请求 / 70 坏请求**，
  精确余量 = `0.01 × 10000 − 70 = 30`（整数有理数精确比较，引擎输出 `30/1`）；
- `reservation-duo-water.json`：水位 2 追加 t=110/120/130 的坏请求抬升段。

台账目标与额度：

| 目标 | 来源 | 可信余量 M | 被谁使用 |
|---|---|---:|---|
| `shared-edge` 共享入口 | 评估 `end=100 rev=1`（引擎复算） | **30** | A、B 共享 |
| `pay-api` 支付链路 | 显式快照 rev=1 | 100 | A 申请 40 |
| `risk-auth` 风控链路 | 显式快照 rev=1 | 80 | B 申请 30 |
| `caps-gw` 网关扩容 | 显式快照 rev=1 | 60 | C 申请 20 |

剧本 `python3 -m marginwake --reservation-story` 的幕 1–2 给出可复演的核心冲突：

1. 先对 A、B 各做一次 `plan` 试算：两笔都 `feasible=true`——
   A 在共享目标要 18 ≤ 30；B 在共享目标也要 18 ≤ 30（**各自单独都能排**）；
2. 正式提交 **CHG-RELEASE-A**（共享 18 + 支付 40）→ 201 占齐；
   共享目标 `held=18, free=12`；
3. 再提交 **CHG-RELEASE-B**（共享 18 + 风控 30）→ **409**，唯一阻断点是
   `shared-edge @ 水位序 1 / rev 1 / end 100`：`M=30, held=18, requested=18, free=12,
   shortfall=6`（合计需求 36 > 30）；
4. 原子性核验：B 单为 `rejected`、无预占行；它的私有目标 `risk-auth` `held=0`、无行
   ——**没有落一半**；
5. 幂等：原样重放 A 返回同一收据（201），原样重放 B 返回同一份阻断（409）；
   用同一 `CHG-RELEASE-A` 改额度重提 → 409 `change_ref_conflict`；
6. 含未登记目标 `ghost-target` 的混单同样整笔拒绝，阻断数组逐项列出未知目标。

核验命令 `python3 -m marginwake --check=reservation` 对上述每一步都有断言，
并额外跑幕 3–7（消耗/撤回边界、水位恶化、10 线程并发抢 100 份、两种交错序）。

## 6. 第二幕：新观测让最紧目标转待核 / 额度不足后，四类额度还能承诺什么

剧本在幕 3 先建立两类事实：**CHG-RELEASE-C**（共享 4 + 扩容 20）占齐后由变更组
`confirm`（附 `evidence_ref=EV-CAPS-2026`）转入 `consumed`；**CHG-RELEASE-A**
（共享 18 + 支付 40）保持 `held`。此时共享目标账面为
`M=30, held=18(A), consumed=4(C), free=8`。

随后导入 `reservation-duo-water.json`（水位 2），服务端用真实引擎发布两档新水位：

| 新水位 | 窗口 | 核算结果（精确） | 台账状态 | 快照 M |
|---|---|---|---|---:|
| `end=105, rev=2` | `[5,105)`，两条差量跨界（`[0,10]`、`[100,110]` 各只部分落在参与分钟） | `ambiguous`：下界 −69.03、上界 +46.03 | `pending` 待核 | 0 |
| `end=110, rev=2` | `[10,110)`，含坏请求抬升段 | `exhausted`：上下界均 −53 | `insufficient` 额度不足 | 0 |

> 这正是基线核算边界的同一套机制：跨界差量只能取上下界，保守下界为负就不能证明有余量；
> 新观测不是「改数字」，而是把目标从可证明的可信池移入不可承诺状态。

在待核/不足水位下，四类额度的承诺边界（剧本均有断言与输出）：

| 视图 | 事实 | 水位变化后的待遇 |
|---|---|---|
| **已有排期**（held） | CHG-RELEASE-A：共享 18 + 支付 40，行上钉着授予水位序 1 / `margin_at_grant=30` | **不自动撤销、不改写**，仍是有效 `held`：变更组仍可撤回或确认；台账与界面同时显示「授予水位 vs 当前水位」的偏离，提示值守复核 |
| **已消耗额度**（consumed） | CHG-RELEASE-C：共享 4、扩容 20（凭 confirm + `EV-CAPS-2026` 转出） | 历史事实，**不回滚、不可撤回**；继续永久占用池容；即便新水位判耗尽也保留审计链 |
| **可撤回额度**（withdrawable = held） | 共享 18（A）、支付 40（A）；另有 CHG-D-PAY 支付 10 | 撤回通道始终开放；整笔撤回在同一事务把全部 held 行置 `released`，金额回到 `free`，写 `withdraw` 事件 |
| **之后的申请** | 新变更 | 一律按**最新水位**判定：碰 `shared-edge` 的申请（含混单）被 `target_pending`/`target_exhausted` 整笔拒绝并引用新水位；**不碰**降级目标的申请（如 CHG-D-PAY 支付 +10、CHG-F-PAY +90）在各自健康目标上照常占齐——降级逐目标生效，不连坐其他目标 |

剧本幕 5 还演示了两个关键边界：

- 撤回 A 后，共享 `held 18→0、released=18`，但再申请共享仍被 `target_exhausted` 挡回
  ——**撤回释放的是台账里的持有，不能修复新观测算出的可信余量**；
- 健康目标支付在 A 撤回后 `held=10`（D-PAY），CHG-F-PAY 再申请 90 正好占满 100，
  CHG-G-PAY 申请 1 即 `quota_exceeded shortfall=1`。

最终台账快照（剧本收尾输出）同时保留七个目标与全部变更状态：
`held`（A 已撤回后剩余 D-PAY、F-PAY、8 个 RACE、OAF-1）、`consumed`（C）、
`released`（A）、`rejected`（B 及各被挡单，均可凭变更号找回）。

## 7. 交付问题的明确回答

### 7.1 持有额度何时释放？

只有两种离开 `held` 的路径，且都以**整笔变更**为单位、在一个事务内完成：

1. **变更组主动撤回** `POST .../{ref}/withdraw`：全部预占行 `held → released`，
   对应金额立即从 `held/withdrawable` 移出并回到目标 `free` 口径；事件流写 `withdraw`。
   重复撤回幂等返回 `idempotent=true`；对已 `consumed` 的单撤回返回 409 `already_consumed`
   （耗用不可逆）；对 `rejected` 单结算返回 409 `change_not_held`。
2. **确认消耗** `POST .../{ref}/confirm`：全部行 `held → consumed`，额度离开「可撤回」
   视图、进入「已消耗」永久扣减（见 7.2）。

系统**没有**超时自动释放或水位变化自动撤销：水位恶化只改变「能否受理新申请」和
台账的风险标记，已成立的排期是对发布组的承诺，是否撤回/确认由变更组决定，
值守在面板上看到授予水位与当前水位的偏离后处置。被拒申请从未产生持有，无需释放。

### 7.2 耗用凭什么可以从预占视图转出？

预占只是「为未来坏请求预留的额度」，不是耗用本身。转出的依据与机制是：

- **动作依据**：变更组对该变更调用一次 `confirm`，表明该变更对应的发布已经发生、
  预占的坏请求额度按实际耗用成立；请求体可带 `note` 与 `evidence_ref`
  （例如第 3 步封存的发布凭证摘要/凭证号 `EV-CAPS-2026`），作为耗用凭据记录在
  `reservation_event.detail` 与结算事件序号上；
- **状态守卫**：事务内仅允许 `held → consumed`，`UPDATE ... WHERE status='held'`
  并校验迁移行数等于该单行数，杜绝重复确认、部分确认或对已撤回单确认；
  重复确认幂等返回当前 `consumed` 视图；
- **视图转换**：转换后行状态为 `consumed`，在台账中从 `totals.held/withdrawable`
  转入 `totals.consumed`，仍计入 `occupied` 与 `free = M − held − consumed`，
  因此同一池容不会被二次承诺；`consumed` 行不再出现在可撤回额度中，也不能再撤回；
- **审计链**：每行保留 `decided_at / settled_at / settle_action` 与授予时
  `water_seq/revision/margin_at_grant`，事件流保留 `apply → confirm`（含证据引用）
  的完整序号链，可与既有发布凭证（`release_evidence`）和观测水位互相印证。

### 7.3 并发申请与新水位交错时，先后如何认定？

**统一线性化规则**：台账所有写操作（申请、撤回、确认、目标登记、水位发布）都在
SQLite 单个写事务中完成「读取当前快照与全部持有 → 判定 → 写入」，连接以
`BEGIN IMMEDIATE` 开启并持有写锁；SQLite 同一时刻只允许一个写事务，因此这些操作
被排成一个**全序**，顺序以事务提交先后为准，`reservation_event.seq` 就是这个全序
的单调序号。HTTP 层是 `ThreadingHTTPServer`，每个请求独立连接、独立事务，
因此浏览器并发、多个发布组同时提交都走同一规则。

由此得到两条交错规则（剧本幕 6–7 做了真实复演）：

- **申请 vs 申请**：后提交者的事务能看到先提交者已提交的 held 行。幕 6 用 10 个线程
  带栅栏同时对 `race-pool`（M=100）各申请 12：恰有 8 笔成功（96 ≤ 100）、2 笔收到
  `quota_exceeded`，最终 `held=96`，任何调度顺序下成功数都是 `floor(100/12)=8`，
  不超占、无半笔；每个成功单重放返回同一收据。
- **申请 vs 新水位发布**：判定只对其事务内读到的最新已提交水位快照负责——
  - 若**水位发布先提交**（序 B）：申请读到 `pending/insufficient` 新快照，按新水位
    拒绝，阻断诊断引用新 `water_seq`（剧本 `order-water-first`：OWF-1 被 `target_pending`）；
  - 若**申请先提交**（序 A）：申请按当时 `trusted` 快照占齐，行上钉住旧
    `water_seq/margin`；后到的水位不撤销该排期，只更新目标当前水位并在视图中暴露
    偏离与超占；之后的新申请按新水位判定（剧本 `order-apply-first`：OAF-1 仍 held，
    OAF-2 被新待核水位挡住）。
- **同一变更号的并发/重试**：`change_ref` 是主键幂等键。事务内先查已存变更：
  相同规范化申请体直接返回首次存储的结果（成功 201 收据或 409 阻断报告，连 HTTP
  状态都原样保留），不参与额度竞争、不产生第二行；同号不同体返回 409
  `change_ref_conflict`。因此客户端超时重试、用户双击、发布组重复提交都安全。
- 若写锁等待超过 SQLite `timeout=5s`，HTTP 层返回 503「工作区正在写入，请稍后重试」，
  客户端用同一变更号重试即可幂等找回；本功能的事务都很短，核验与剧本中未出现锁失败。

## 8. 浏览器工作台

`python3 -m marginwake --demo` 后访问 `http://127.0.0.1:8736`，选择
`duo-margin`（复演样例，已预置幕 1–3 状态：A 持有、B 被拒、C 已消耗）或
`stonebridge`（原四步走查，台账为空可自行登记目标）。页面底部新增
**「预算预占台账」**面板：

- 目标表：当前水位状态 chip、水位序/观测版/结束分钟、可信余量、预占中（可撤回）、
  已消耗、已撤回、尚余（超占红色），待核/耗尽目标附带预算状态与上下界；
- 变更卡片：每单状态 chip、逐目标行金额与行状态、授予水位；`held` 单提供
  「撤回释放」「确认消耗」按钮，操作后整册刷新；
- 申请表单：变更号 + 动态目标行（下拉来自已登记目标 + 额度），提交后成功显示占齐
  明细；409 时在面板内渲染**逐目标阻断卡片**（目标、水位序/版/结束、五项数字、缺口、
  原因），与 HTTP 阻断报告同构；
- 目标登记表单与新水位发布表单（显式 trusted/pending/insufficient 快照）；
- 事件序列按 `seq` 展示提交全序。

前端为原生 ES 模块（`web/reservations.js`），无新依赖，受既有 CSP
（`script-src 'self'`）约束。

## 9. 复演与核验

```bash
python3 -m compileall -q marginwake
python3 -m marginwake --check=reservation     # 仅预占核验（断言式，静默剧本）
python3 -m marginwake --check all             # 原 10 项 + reservation 全部通过
python3 -m marginwake --reservation-story     # 打印七幕完整时间线（临时库+随机端口+真实HTTP+线程并发）
python3 -m marginwake --demo                  # 浏览器交互式查看预置样例
```

`--reservation-story` 与 `--check=reservation` 共用
`marginwake/reservation_story.py:play`，保证文档中的每个数字都被生产接口断言。
样例不连接外部系统或生产数据；所有时间字段为整数分钟，额度为整数坏请求数，
预算比较沿用基线的整数有理数（`Fraction`）精确口径，显示才四舍五入。

## 10. 改动清单

- 新增：`marginwake/reservations.py`（台账领域与 SQL）、
  `marginwake/reservation_story.py`（剧本与 demo 种子）、
  `examples/reservation-duo.json`、`examples/reservation-duo-base.json`、
  `examples/reservation-duo-water.json`、`web/reservations.js`、`docs/RESERVATION.md`；
- 修改：`marginwake/database.py`（5 张台账表）、`marginwake/errors.py`（结构化 details）、
  `marginwake/http.py`（错误体合并 details）、`marginwake/routes.py`（预占路由）、
  `marginwake/service.py`（6 个用例入口）、`marginwake/verification.py`（`reservation` 核验、
  `call` 支持状态码收集）、`marginwake/__main__.py`（`--reservation-story`）、
  `marginwake/demo.py`（预置复演台账）、`web/index.html`、`web/main.js`、
  `web/client.js`、`web/elements.js`、`web/operations.css`、`README.md`、`PROJECT_SPEC.md`、
  `.project-manifest.json`、`.project-runtime.json`。
