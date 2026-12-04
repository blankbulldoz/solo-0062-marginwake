# 裕刻计数归属与误差预算准入 · 独立核对报告

- 任务：为发布值守交付一套可独立核对「裕刻计数归属 + 误差预算准入」的可运行验证
- 交付物：`verify_lab/`（独立参照器 + 真实 HTTP 接口对照 + 世界枚举 + 日常扩大覆盖办法 + 线索缩小复现）
- 复现命令：`cd /workspace && python3 -m verify_lab daily`（或 `./verify_lab/oncall.sh daily`）
- 最近一次干净运行：退出码 **0**；生产自带核验 `python3 -m marginwake --check all` 十项全部「通过」，未改动 `marginwake/` 生产代码。

## 1. 核对了什么

从累计点、名册、豁免构造**小规模但完整**的请求世界（契约 JSON 经真实
`POST /api/margin/v1/workspaces` 注册、样本经 `POST /{id}/samples` 导入，
核算走真实 `GET /{id}/assessment` 与 `/trace/{source}`、`/contrast`），
对照器 `verify_lab/diff.py` 把接口响应与 `verify_lab/spec_oracle.py`
（仅依据 `PROJECT_SPEC.md` 重新实现、全程 `fractions.Fraction`）逐项比对：

- 三窗（budget/short/long）跨度、应参与/覆盖分钟、八类源区间
  （roster/eligible/covered/missing/exempt 及分钟数）；
- 计数归属（exact/boundary 好、坏与总量）、预算余量四位显示与精确状态、
  燃烧率上下界与单窗状态、双窗合成 `burn`、最终 `gate`；
- `trace` 的差量行：span、eligible 切分、kind（exact/boundary/epoch/gap）、
  good/bad；`contrast` 的覆盖增减。

同时把**同一组累计点**展开为多种具体事件发生位置世界（逐分钟好/坏事件
直方图：手工叙事位置 + 角点位置 + 固定种子随机分区），逐世界计算 god's-eye
真实预算/燃烧/裁决，检查真实结果是否全部落在接口包络内，以及是否存在
「接口稳健裁决待核、但相容位置世界本可放行」的精度旗标。

## 2. 三类必复演样例（每次 `daily` 都钉死，38/38 钉点通过）

| 样例 | 世界 | 关键可复演事实 | 结果 |
|---|---|---|---|
| 同一段差量被豁免切成两块 | `lab-s1-split` | `[10,50)` 差量（Δgood=960,Δbad=40）被豁免 `[25,35)` 切成 eligible `[10,25)+[35,50)`；trace 仅一行 boundary、计数一次；手算范围 `[-33.6, 15.6]` | 接口与参照完全一致；状态 `ambiguous`、gate `review [budget_ambiguous]`；10 个位置世界 0 越界；其中 `s1-all-in-exempt`（事件落在豁免带）真实余量 **+6 → allow**，被 `PRECISION_FALSE_REVIEW` 定位 |
| 预算刚好落在零附近 | `lab-s2-zero` / `plus1` / `minus1` / `round` | 同一 20 分钟对齐脚手架，closing 计数 100/101/99（bad=1）对应精确余量 `0` / `+1/100` / `-1/100`；另以 `slo_ppm=999999` 构造 `+1e-6` | 零 → `exhausted`+燃烧等于阈值 active → hold；+1 → `positive`、长窗 `100/51<2` under 清除 → **allow**；-1 → hold；`+1e-6` 四位显示 `0.0/0.0` 但精确 `positive` → allow（`ROUNDING_TRAP` 旗标） |
| 原水位缺口补采后消失 | `stonebridge`（真实 `examples/`） | 水位 1：东岸 `[25,40)` 跨 `max_gap` → `gap`、missing `[[25,40]]`、gate `review [budget_missing]`；导入 `late-readings`（tick 30/35）到水位 2 后三条 5 分钟差量补齐 | rev2 `covered=required=115`、余量 `[35,35]`、gate **allow**；contrast gained `[[25,40]]`；补采后 `revision=1` 仍复算为 review（旧水位固定） |

## 3. 扩大覆盖与「界有没有漏 / 放宽误待核」的实证

- **世界家族**：48 个种子生成世界（seed `20261204`，10 类几何模板轮换：
  对齐、窗缘平移、豁免切分、覆盖整段、重叠豁免、双源、零附近、跨代、
  超间隔、应参与归零）+ 5 个边界世界 + 6 个命名样例 + 1 个约 2,004 点规模世界。
- **对照结果（最近运行）**：campaign 53/53 世界通过、硬差异 **0**、
  10/10 边界钉点通过；scenarios 6/6、38/38 钉点；合计 **59 个真实 HTTP
  世界**对生产接口未发现任何漏界或裁决不一致。
- **位置枚举**：campaign 318 个 + scenarios 40 个 + scale 4 个具体位置世界，
  真实指标全部落在接口包络/显示带内，`WORLD_OUT_OF_ENVELOPE`（界漏真实结果）
  = **0**。
- **角点归约锚**：53 个可行归因网格（含 S1 的 39,401 节点、重叠豁免的
  20,601 节点）全部穷举验证网格 min/max == Fraction 闭式角点，
  `corner_reduction_failures=0`。
- **异常放宽识别能力**：家族中 3 个不确定性驱动世界发出
  `PRECISION_FALSE_REVIEW`（`lab-s1-split`、`lab-edge-overlap`、
  `labg004` 预算跨零；`labg037` 为燃烧包络跨阈值、仅 `burn_unknown`），
  每个都给出可放行的相容位置世界与驱动段坐标。
- **核对器自身的变异测试**（证明检测器不是「永远通过」）：对接口报告注入
  三类故障——`narrow-drop`（漏算最大边界段，界偏窄）、`widen-double`
  （边界重复计数，范围放宽）、`widen-flip`（专用世界中双倍计数把正确
  `allow`（下界 5.06>0）翻成 `ambiguous`（下界 -0.88）→ `review`）。
  三者均被对照器捕获（`RANGE_MISMATCH`，翻转例另含
  `BUDGET_STATUS_MISMATCH`/`GATE_MISMATCH`），线索全部可重放；
  贪心缩小把窄界/放宽例从 4 个样本点缩到 **2 点**仍复现。

## 4. 日常扩大覆盖办法与其可验证边界

**办法（`python3 -m verify_lab daily`，约数秒，退出码即准入信号）**：

1. **角点代数全量对照**：预算/燃烧包络是归因变量的单调分式，极值在网格
   角点，Fraction 闭式 O(段数)；对种子家族全量跑真实 HTTP 对照——这是
   日常覆盖的主力，随点数线性增长。
2. **分层位置抽样**：每世界 2 个角点位置 + 固定种子随机分区位置 +
   手工叙事世界，验证「同组点的多种事件位置」不越界并标记误待核。
3. **小网格穷举锚**：仅对网格节点 ≤ 200,000 的世界跑完整归因网格，
   实证角点归约；规模世界网格节点约 `5.3e46` 时自动跳过穷举、只走代数。

**增长与耗时证据（`verify_lab/out/exact.json`、`scale.json`）**：

- 网格节点 `∏(Δg+1)(Δb+1)`：k=6 条 `Δg=Δb=8` 段达 `2.82e11`；
  k=8 条大计数段达 `1.55e49` 量级，穷举不可行；
- 可跑网格实测：4 段 c=1（256 节点）网格 0.00027s vs 代数 ~0.00007s；
  6 段 c=1（4,096）网格 0.0074s；而大计数世界角点代数始终 ≤0.0002s；
- 规模世界（4 源 × 501 点 = 2,004 点、两批导入、三窗核算、4 个 trace、
  4 个位置世界）端到端 **0.15s**。

**快速办法本身证明不了的性质（边界）**：

- 抽样不能证明未生成输入下无逃逸位置；包络 tightness 靠角点单调性的
  代数论证 + 小网格穷举锚，而非抽样覆盖率；
- 只覆盖核算/裁决/覆盖/trace/对照的只读路径，不证明导入事务、幂等、
  SQLite 水位、凭证封存复算、浏览器 UI 与并发性能（这些归
  `marginwake --check all`）；
- HTTP 仅四位小数显示，零/阈值附近的黑盒判断必须回到 Fraction；
- 位置模型允许事件在段内分钟槽自由放置、分钟计数无上限；若契约增加
  每分钟速率上限或好坏事件相关性，盒模型需重新论证。

**切回精确对照的条件**：① 任何 hard 发现或变异自检失败；② 决策边界
敏感（预算包络跨 0/端点为 0、燃烧包络触碰阈值、显示把非零精确值舍入
为 0）；③ 出现新几何/契约形态或核算代码变更；④ 封存凭证前或争议窗口；
⑤ 定期大种子回归。大输入下的「精确」指 Fraction 闭式 + 对**驱动边界段**
的局部网格/位置枚举，并用 `replay --clue` + 缩小器定位到最小世界。

## 5. 一条可缩小、可复现的差错定位线索

```
CLUE-PRECISION-f5cf8a76e7        （文件 verify_lab/out/clues/CLUE-PRECISION-f5cf8a76e7.json）
复现：python3 -m verify_lab replay --case s1-split
坐标：workspace=lab-s1-split  end=60  window=budget [0,60)
      source=s  segment=[10,50)  Δgood=960 Δbad=40
      exemption=[25,35) → eligible_parts=[[10,25],[35,50]]
证据：接口范围 [-33.6, 15.6] == 独立 Fraction 参照 [-168/5, 78/5]（界无漏）；
      下界角点 (ag=0, ab=40)：R_low = 0.01*(600+40)-40 = -33.6；
      位置世界 s1-all-in-exempt 把该段事件置于豁免分钟 27/28，
      真实 R = 0.01*600 = +6，三窗燃烧 clear → god's-eye gate=allow，
      而接口稳健 gate=review ['budget_ambiguous']。
缩小方向：该窗口的待核完全由这一条被豁免切开的边界段的归属不确定性驱动；
      对该段补分钟级证据或调整豁免/窗几何后重算，即可判定放行或退回。
```

核对器自身的差错流水线另有三条已验证可重放的缩小线索
（`out/clues/CLUE-MUTATION-*.json`，`python3 -m verify_lab replay --clue <文件>`），
其中窄界漏算与放宽重复计数两例均被贪心缩小到 `s@10=(0,0)`、
`s@50=(1000,40)` 两个点的最小世界。

## 6. 产物与运行入口

```
verify_lab/
  spec_oracle.py  独立有理数参照（无 marginwake 核算导入）
  worlds.py       S1/S2/S3 + 边界世界 + 种子家族 + 规模世界
  api_client.py   真实 HTTP 接口客户端（临时目录 SQLite + 随机端口）
  enumerate.py    归因网格 / 角点归约 / 种子位置抽样 / 规模计时
  diff.py         接口 vs 参照对照与发现分类
  shrink.py       贪心缩小与线索读写
  mutations.py    窄界/放宽变异适配器与重放
  runner.py       执行、钉点、变异自检、报告
  cli.py          scenarios|campaign|exact|scale|daily|replay
  README.md       完整方法与边界说明
  out/            最近运行 JSON 报告与 clues/（可随时删除后重跑再生）
```

本次结论：**现有接口在全部构造世界上的预算范围与裁决均与独立精确参照一致，
未发现漏界；核对实验室具备发现漏界与异常放宽误待核的能力（变异自检证明），
并以可复演样例、种子家族和快速/精确两级办法支撑值守日常复验。**
