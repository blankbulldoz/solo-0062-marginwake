# 裕刻 Marginwake

裕刻是发布值守用的 SLO 误差预算和证据工作台。它以请求累计计数、采集源参与名册和维护豁免为输入，在浏览器显示误差预算范围、长短窗燃烧、观测缺口与发布判断。

## 启动

需要 Python 3.11 或更新版本以及支持 ES 模块的浏览器。后端使用 Python 标准库和随 Python 提供的 SQLite，前端为 HTML、CSS 和原生 JavaScript。

```bash
python3 -m compileall -q marginwake
python3 -m marginwake --demo
```

浏览器访问 `http://127.0.0.1:8736`。服务只监听本机环回。可用 `--port` 改端口，`--db` 指定 SQLite 路径，默认 `.marginwake/marginwake.sqlite`。省略 `--demo` 可从空工作区开始。用 `Ctrl+C` 退出。

## 四步走查

1. 选择「石桥入口」，在结束分钟 **60** 核算。打开水位对照，比较 **1 → 2**。东岸的两条晚到观测补齐 `[25, 40)`，从待核变为放行。
2. 核算结束分钟 **61**，点开东岸和西岸来源证据。观察滚动窗口和参与区间如何切开可信差量，范围含有归属未明的计数。回到分钟 **60** 后可继续下步。
3. 用任意变更编号封存当前水位。下载凭证，再用「凭证复算」读取。如有观测追加，同一凭证仍从原水位复算。导出凭证的散列用于核对内容一致性。
4. 核算结束分钟 **85**，双窗进入活跃并退回。结束分钟 **100** 时西岸的 `[85, 90)` 跨进程代次，在采集源证据里能看到具体缺口。

自定义输入可从 `examples/stonebridge.json`（契约）、`examples/base-readings.json`（初次观测）与 `examples/late-readings.json`（补采批次）开始。JSON 中各时间字段以分钟表示，`slo_ppm` 以百万分比表示成功目标，`burn_milli` 以千分比表示倍数。每批最多 2,048 点，每个工作区最多保留 24,000 点。详细核算边界见 `PROJECT_SPEC.md`。

## HTTP 入口

以下后缀均位于 `/api/margin/v1/workspaces`，`{id}` 为工作区标识。写入使用 `application/json`。

| 方法与后缀 | 含义 |
|---|---|
| `GET` · `POST`（直接请求上述路径） | 列出工作区 · 注册契约 |
| `GET /{id}` · `POST /{id}/samples` | 契约与近期证据 · 追加样本 |
| `GET /{id}/assessment?end=60&revision=2` | 指定分钟和可选水位核算 |
| `GET /{id}/contrast?end=60&origin=1&target=2` | 固定结束分钟比较两个水位 |
| `GET /{id}/trace/east?end=60&revision=2` | 采集源的参与、豁免和差量证据 |
| `POST /{id}/evidence` | 提交 `change_ref`、`end`、`revision` 获得凭证 |
| `GET /{id}/evidence/{摘要}` · `POST /{id}/verify` | 下载存档 · 提交完整凭证复算 |

## 工作流核验

```bash
python3 -m marginwake --check all
```

可用 `register`、`ingest`、`coverage`、`budget`、`burn`、`compare`、`preview`、`seal`、`trace`、`verify` 单独走查。核验会在临时目录和本机临时端口使用真实生产接口，关闭进程时清理。正式自动化测试暂缓，样例不连接外部系统或生产数据。

## 降级值守

主站短时不可达时，用值守入口在两份本地副本前复查已有发布凭证。值守从不把离线材料变成当前放行：凭证按自己的水位在原副本上复算，与原摘要和原报告比对，结论一律标为历史证据。

```bash
# 1. 离线前：主站仍可读时登记（冻结副本、指定凭证、锚点与确认水位）
ops/duty-enrol.sh --plan plan.json --primary http://127.0.0.1:8736

# 2. 断连：只读值守入口，声明主站不可达
ops/duty-down.sh --root .marginwake/duty --mode recompute --port 8737

# 3. 端口恢复：逐工作区核对；若仍因“确认水位过期”暂停，再复核一遍
ops/duty-up.sh --url http://127.0.0.1:8737 --primary http://127.0.0.1:8736
ops/duty-up.sh --url http://127.0.0.1:8737 --primary http://127.0.0.1:8736 --confirm-latest
```

登记计划是逐工作区的 JSON：`instance` 指向本地副本 SQLite，`anchor_end` 是副本水位处用于重联复核的结束分钟，`confirmed_end` 是最近一次已复核的结束分钟，`latest_end` 是主站当前裁决的结束分钟，`vouchers` 列出允许离线读取的已封存凭证摘要。字段含义与样例见 `examples/duty-plan.json`。

值守入口只监听本机环回，后缀位于 `/duty/v1`：

| 方法与后缀 | 含义 |
|---|---|
| `GET /status` | 逐工作区：副本水位、锚点、确认水位、凭证能否离线复算、放行与新封存为何暂停 |
| `GET /workspaces/{id}/evidence/{摘要}` | 下载登记过的凭证原文（响应头标历史材料） |
| `POST /workspaces/{id}/verify` | 以原摘要和原报告核对凭证；内容不符则拒绝 |
| `GET /workspaces/{id}/assessment?end=60[&revision=N]` | 只读副本核算，仅作历史复查 |
| `POST /link/down` · `POST /link/up` | 声明断连 · 探测主站并进入核对 |
| `POST /reconcile` | 逐工作区证明：实例、锚点、确认水位、指定凭证、副本锚点、主站当前裁决 |
| `POST /workspaces/{id}/confirm` | 用主站指定水位复核确认水位 |

两种离线办法：

- `--mode recompute`：指定凭证按副本重算。能发现副本水位号相同、观测内容却不同（摘要不符），也能只读复算历史水位。复算能力更强，但要求副本有该段历史。
- `--mode download`：只开放登记材料的下载与摘要校验，不重算、不核算。读取面最小，但无法发现副本内容被改写，误放行只由“一律标为历史证据、从不放行”挡住。

数字相同不等于当前权限：两份工作区可以落在同一个金额水位（如剩余预算与分钟数完全相同）却来自不同历史或不同观测内容；已封存凭证必须用本工作区原摘要和原报告核对，跨工作区提交会被拒绝。

## 降级演练

```bash
python3 -m marginwake.drill_runner          # 完整演练：登记、断连、两法对比、三种重联过渡
python3 -m marginwake.ops_rehearsal         # 只用 ops/ 脚本走一遍断连与重联
```

演练在临时目录与临时端口启动真实主站，使用合成数据：东岸副本比主站少一版较新证据；北岸与东岸在封存分钟呈现相同数字但历史不同、摘要不同；重联覆盖“确认水位未复核”“复核后恢复”“旧实例或回退水位”。
