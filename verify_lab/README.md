# 裕刻独立核对实验室 `verify_lab`

发布值守侧的**独立复验工具**：从累计点、名册和豁免造出小规模但完整的请求世界，
通过**真实 HTTP 接口**（与浏览器同源的生产服务 `marginwake.http` + `Service`）
读取现有接口给出的预算范围与裁决，再用一套**只依据 `PROJECT_SPEC.md` 重新实现的
有理数参照器**逐项对照；并用「同一组点 ↔ 多种事件发生位置」的世界枚举检查
界是否漏掉真实结果、是否异常放宽到把本可放行的窗口一直留在待核。

纯 Python 标准库，Python 3.11+。不修改 `marginwake/` 任何生产代码。

## 一条命令日常复验

```bash
cd /workspace
python3 -m verify_lab daily                 # 推荐：样例 + 53 世界家族 + 精确锚点 + 规模 + 变异自检
# 或 ./verify_lab/oncall.sh daily
```

退出码 0 表示全部硬对照与钉点通过；非 0 表示发现硬差异、钉点失败或变异自检失效。
机器报告落在 `verify_lab/out/`（`scenarios.json`、`campaign.json`、`exact.json`、
`scale.json`、`mutation-selftest.json`、`daily-report.json`、`clues/*.json`）。

其他入口：

| 命令 | 用途 |
|---|---|
| `python3 -m verify_lab scenarios` | 只跑三类必复演样例（38 个钉点断言） |
| `python3 -m verify_lab campaign --worlds 96 --seed 20261204` | 扩大世界家族 differential（种子固定可复现） |
| `python3 -m verify_lab exact` | 小世界归因网格穷举、角点归约验证、枚举增长表与计时 |
| `python3 -m verify_lab scale` | 约 2,000 点规模世界上的快速办法计时对照 |
| `python3 -m verify_lab replay --case s1-split` | 复演命名样例并打印定位轨迹 |
| `python3 -m verify_lab replay --clue verify_lab/out/clues/CLUE-....json` | 按线索文件缩小复现 |

## 三类必须可复演的样例（`worlds.py`）

### S1 `lab-s1-split`：同一段差量被维护豁免切成两块

契约：单源 `s` 名册 `[0,120)`，豁免 `[25,35)`，预算窗 60、`end=60`（窗 `[0,60)`），
`max_gap=40`。累计点 `s@10=(total=0,bad=0)`、`s@50=(1000,40)` 给出唯一大差量
`[10,50)`：Δgood=960、Δbad=40。豁免把它的应参与交集切成

```
eligible 片段 = [10,25)（15 分钟）+ [35,50)（15 分钟），合计 30 < 40
```

因此该段是**一条** `boundary` 差量（trace 中只有一行、`eligible` 为两块、
计数只计一次），不是两段。另有 `[0,10)` 零差量与 `[50,60)` 精确段
（Δgood=600, Δbad=0）。独立参照手算并钉死：

```
counts = exact(good=600, bad=0) + boundary(good=960, bad=40)
r = 1/100
R_low  = r*(600 + (0+40)) - (0+40) = -33.6
R_high = r*((600+960) + 0) - 0      =  15.6
接口返回 remaining_low/high = [-33.6, 15.6]，status=ambiguous，
gate = review ['budget_ambiguous']；短窗 [50,60) 零坏 → burn=clear。
```

同一组累计点构造了 4 个 god's-eye 事件位置世界，例如
`s1-all-in-exempt`：把 960 好 + 40 坏全部放在豁免带分钟 27/28
（事件真实发生、但不属应参与分钟），则预算真实余量 `R = 0.01*600 = +6`、
三窗燃烧可清除 → 该具体世界裁决 **allow**；`s1-best-corner`（好事件放
`[35,50)`、坏事件放豁免带）取到上界 +15.6 也是 allow；
`s1-worst-corner`（好事件进豁免、40 坏进参与块）取到下界 -33.6 → hold。
对照器确认 10 个位置世界全部落在接口包络内（**界没有漏真实结果**），
同时发出 `PRECISION_FALSE_REVIEW` 旗标：接口按契约的稳健口径只能给
待核，而确实存在与同组点相容的放行世界——这正是「范围异常保守导致
本可放行的窗口一直待核」的可定位形态，驱动坐标是
`s@[10,50)` 与下界角点 `(ag=0, ab=40)`。

### S2 `lab-s2-zero-*`：预算刚好落在零附近

20 分钟预算窗、5 分钟刻度全对齐（短窗 5 / 长窗 10 也全部精确归属），
`slo_ppm=990000`（容许坏率 1/100）、`burn_milli=2000`（阈值 2×）：

| 世界 | closing 累计 | 预算精确余量 | 预算状态 | 双窗燃烧 | 裁决 |
|---|---|---|---|---|---|
| `lab-s2-zero` | total=100,bad=1 | `0`（Fraction 精确为 0） | exhausted（上界 ≤0） | 短 4.0 over、长 2.0 **等于阈值** over → active | `hold [budget_exhausted, burn_active]` |
| `lab-s2-plus1` | total=101,bad=1 | `+1/100 = +0.01` | positive | 长窗 `100/51≈1.9608 < 2` under → clear | `allow []` |
| `lab-s2-minus1` | total=99,bad=1 | `-1/100 = -0.01` | exhausted | 双窗 over → active | `hold [budget_exhausted, burn_active]` |
| `lab-s2-round` | `slo_ppm=999999`，total=1,000,001,bad=1 | `+1/1,000,000 = +1e-6` | **positive**（精确比较） | 远低于阈值 → clear | `allow []`，但接口四位显示 `remaining_low=remaining_high=0.0` |

`lab-s2-round` 是舍入陷阱的可复演证据：JSON 显示两个 `0.0`，精确有理数
却严格为正并放行——证明准入必须以 `Fraction` 精确比较为准，显示口径只供人读。

### S3 `stonebridge`：原水位缺口在补采后消失（直接复用 `examples/` 真实样例）

用生产示例契约 `examples/stonebridge.json`，先导入 `base-readings.json`
（水位 1）：东岸在 tick 25→40 之间缺 30/35 两个点，差量 `[25,40)`
跨度 15 > `max_gap=10`，trace 留 `kind=gap`、`missing east=[[25,40]]`，
`end=60&revision=1` 裁决 `review [budget_missing]`。再导入
`late-readings.json`（东岸 tick 30=(3000,18)、tick 35=(3500,21)，水位 2）：
`[25,30)/[30,35)/[35,40)` 三条 5 分钟差量全部可信且完全归属，
`end=60&revision=2` 得到 `covered=required=115`、余量 `[35,35]`、
`gate=allow`；`contrast?end=60&origin=1&target=2` 给出
`coverage_changes.east.gained=[[25,40]]`。补采后再请求 `revision=1`
仍复算为 `review [budget_missing]`——旧水位结论被固定，缺口在新水位消失
而历史可追溯。

## 独立参照器怎么核对

`spec_oracle.py` 不导入 `marginwake` 任何核算模块，按 spec 重新实现：

1. 几何：`名册∩窗 − 豁免并集`（重合豁免先合并），逐源求
   `required/covered/missing/exempt` 分钟与区间；
2. 差量：相邻同代点取好/坏增量，跨代/超间隔记 `epoch/gap`；
   差量与应参与片段求交，`交集分钟==段长` 为 exact，否则整段进 boundary
   且**每段只计一次**；
3. 包络（与契约的独立推导一致）：设精确计数 `G,B`、边界总量
   `BG,BB`、容许率 `r=(1e6-slo_ppm)/1e6`，则

   ```
   R_low  = r*(G + B + BB) - (B + BB)     # 边界好全在区外、坏全在区内
   R_high = r*(G + BG + B) - B            # 边界好全在区内、坏全在区外
   燃烧低 = B / (G + BG + B) / r ；燃烧高 = (B+BB) / (G + B + BB) / r
   ```

   单调性保证极值在归因网格角点；全部用 `Fraction` 比较，显示才
   `round(float,4)` 复刻生产口径；
4. 裁决顺序、等于阈值算超限、`high<=0 exhausted / low>0 positive /
   其余 ambiguous`、双窗 `over+over=active`、任一 `under=clear`，
   与 `gate.verdict` 同构但独立编码。

`diff.py` 对 HTTP 响应逐项比对：三窗跨度/分钟/八个源区间字段、计数、
显示范围、状态、燃烧态、合成 `burn`、`gate`，以及 `trace/{source}` 的
差量行（span/eligible/kind/good/bad）。任何不一致都是 `hard` 发现并使
命令退出码非 0。

## 日常扩大覆盖办法（快速办法）及其可验证边界

完整枚举「每条边界段的归因网格 ∏(Δg+1)(Δb+1)」或逐事件位置枚举，
在计数/段数变大后不可行（`exact` 的增长表实测：k=6 条 c=8 的段网格达
`2.8e11` 节点；`scale` 世界约 2,000 点时网格节点约 `5.3e46`）。
日常运行采用三层快速办法，一次 `daily` 约数秒：

1. **角点代数全量对照（O(段数)，精确）**：对带种子生成的 48 个几何/
   计数家族世界 + 5 个边界世界 + 规模世界，直接用 Fraction 闭式包络与
   真实 HTTP 接口对照。这一层对「契约声明的归属盒模型」是精确的，
   覆盖对齐、窗缘平移、豁免切一块/切两块/覆盖整段、重叠豁免、双源、
   跨代、超间隔、应参与归零、全零、零附近、燃烧等阈值等形态。
2. **分层位置抽样（带种子、可复现）**：每个世界生成 2 个角点位置世界
   （`corner-low/high` 的逐分钟分配）+ 6 个种子随机分区直方图世界；
   命名样例另含手工叙事位置。每个位置世界用 god's-eye 直方图独立算
   三窗真实裁决，并断言其真实余量/燃烧率落在接口包络与四位显示带内
   （容差 5e-5）。本次运行共核对 318+ 个抽样位置世界，0 越界。
3. **小网格穷举锚点（精确，自动限幅）**：仅当某世界网格节点 ≤
   `grid_budget`（默认 200,000；S1 的 39,401、重叠豁免的 20,601 都在
   内）时跑完整归因网格，**实证**网格 min/max 与闭式角点相等
   （本次 53 个可行网格全部 `角点归约OK`）。这一步是快速办法的
   「归约正确性锚」。

**这条快速办法本身证明不了什么（可验证边界）：**

- 它证明的是「在已生成世界族与契约形态内，HTTP 接口与独立参照一致、
  角点归约成立、抽样位置不越界」；**抽样不能证明**任意未生成输入下
  不存在逃逸位置—— tightness 的最终依据是角点单调性这一代数论证 +
  小网格穷举锚，而不是抽样覆盖率本身。
- 它不覆盖生产侧的其他性质：导入事务/冲突整批拒绝、幂等重试、SQLite
  持久化与水位解析、凭证封存/下载/复算、浏览器渲染、并发与服务性能
  （这些由 `python3 -m marginwake --check all` 的 10 个工作流核验负责，
  本实验室不重复）。
- HTTP 只有四位小数显示；零附近/阈值附近的**黑盒数值**不能靠 JSON
  浮点做结论，必须回到 Fraction 精确路径（实验室内部始终保留 Fraction）。
- 位置世界模型假设同一差量的事件可在段内分钟槽间自由放置、每分钟可
  承载任意计数；若未来契约引入每分钟速率上限、好/坏事件相关性或
  代次内更细约束，盒模型与角点结论需要重新论证。

**什么情况下切回精确对照（`exact` / 局部网格 / 线索缩小复现）：**

1. 任何 `hard` 发现或变异自检失败——先用 `replay --clue` 复现，再用
   `shrink` 贪心删点/裁源把世界缩到最小（变异自检中窄界故障从 4 点
   缩到 2 点仍复现）；
2. 决策边界敏感：预算包络跨过 0 或端点精确等于 0、燃烧包络触碰阈值
   （`low>=thr` 或 `high<thr` 之间）、四位显示把非零精确值舍入成 0
   （如 S2d）；
3. 出现新的几何/契约形态（新名册切法、豁免组合、窗口长度关系、
   `required=0`、跨代/超间隔新位置）或改了核算代码之后；
4. 封存发布凭证前、或值守侧对某个具体窗口有争议时，对**该窗口对应的
   边界段做局部精确枚举**（只枚举驱动段，而非全量输入）；
5. 每周/发布前的定期全量：可把 `campaign --worlds` 调大并对所有
   `grid_nodes` 可控的世界跑 `exact`。

## 差错定位线索（本次交付的一条 canonical clue）

```
CLUE-PRECISION-f5cf8a76e7
世界   lab-s1-split（python3 -m verify_lab replay --case s1-split）
坐标   end=60 / budget 窗 [0,60) / source=s / 差量段 [10,50)
       Δgood=960 Δbad=40；豁免 [25,35) → eligible=[10,25)+[35,50)
现象   接口范围 [-33.6, 15.6] 与独立 Fraction 参照完全一致（界无漏）；
       但位置世界 s1-all-in-exempt（事件落在豁免带分钟 27/28）真实
       余量 +6、gate=allow，接口稳健 gate=review [budget_ambiguous]
定位   驱动量是该 boundary 段的坏请求角点 ab=40：下界
       0.01*(600+40)-40=-33.6；把该段的归因不确定性消除（补到段内
       分钟级证据或豁免/窗口几何变化）即可让窗口从待核转为可判定。
线索文件 verify_lab/out/clues/CLUE-PRECISION-f5cf8a76e7.json
```

变异自检另外产出三条「检测器确实能抓错」的缩小线索（`out/clues/`）：
`CLUE-MUTATION-NARROW-DROP-*`（漏算边界 → `WORLD_OUT_OF_ENVELOPE`/
`RANGE_MISMATCH`，缩小到 2 点）、`CLUE-MUTATION-WIDEN-DOUBLE-*`
（重复计数放宽范围）、`CLUE-MUTATION-WIDEN-FLIP-*`（放宽把
`allow` 翻成 `review`，对照器同时报 `RANGE/BUDGET_STATUS/GATE_MISMATCH`，
线索重放复现）。这些是对核对工具自身的变异测试，不是裕刻产品缺陷；
真实 59 个世界（6 命名 + 5 边界 + 48 家族）对生产接口的硬差异为 0。

## 文件清单

```
verify_lab/
  spec_oracle.py   独立有理数参照（几何/差量/包络/裁决/直方图世界）
  worlds.py        三类样例 + 边界世界 + 种子家族 + 规模世界
  api_client.py    真实 HTTP 接口黑盒客户端 + 临时服务生命周期
  enumerate.py     归因网格穷举、角点归约、种子位置抽样、增长表/计时
  diff.py          接口 vs 参照逐项对照与发现分类
  shrink.py        贪心缩小与线索 JSON 读写/重放
  mutations.py     窄界/放宽变异适配器与重放
  runner.py        世界执行、钉点断言、变异自检、报告落盘
  cli.py           scenarios/campaign/exact/scale/daily/replay
  oncall.sh        日常运行包装
  out/             最近一次运行的 JSON 报告与线索（可重新生成）
```
