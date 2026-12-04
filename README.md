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

## 旅程 SLO 核算

旅程核算把各位置手里的局部坏请求累计和额外登记的旅程约束联立，推导端到端失败旅程数的可行上下界。`--demo` 会额外建立 `lantern-overlap`（允许失败重合）与 `lantern-exclusive`（互斥分支把失败分开）两个工作区，配套文件为 `examples/lantern-contract.json`、`examples/lantern-readings.json`、`examples/lantern-overlap-notes.json` 与 `examples/lantern-exclusive-notes.json`。

旅程约束每批最多 256 条，每个工作区最多保留 2,000 条，类型分四种：`entry`（窗口入口请求数或范围）、`bypass`（合法绕行人数或范围）、`shared`（经过一组位置的共同请求数或范围）、`exclusive`（互斥分支的位置组）。约束带自己的时间窗和登记水位，核算时只取与旅程窗和选定水位匹配的条目。

两个对照样例的三个位置局部失败数完全相同：允许重合时端到端失败旅程是一个较宽区间、预算归属未决；登记互斥分支后失败集合不相交、下界被抬到各位置之和并可证超限。登录位置在分钟 55→65 的可信增量跨过 `[0,60)` 窗口边界，此时局部失败只能给区间，但由确定下界支持的超限结论仍然成立；把结束分钟移到 65、差量完全归属后上界收窄。结果页列出每条界由哪条共享约束或旁路条件收紧，以及应去哪里补观测。

## HTTP 入口

以下后缀均位于 `/api/margin/v1/workspaces`，`{id}` 为工作区标识。写入使用 `application/json`。

| 方法与后缀 | 含义 |
|---|---|
| `GET` · `POST`（直接请求上述路径） | 列出工作区 · 注册契约 |
| `GET /{id}` · `POST /{id}/samples` | 契约与近期证据 · 追加样本 |
| `POST /{id}/journey-notes` · `GET /{id}/journey?end=60&revision=2` | 登记旅程约束 · 旅程 SLO 核算 |
| `GET /{id}/assessment?end=60&revision=2` | 指定分钟和可选水位核算（含旅程结果） |
| `GET /{id}/contrast?end=60&origin=1&target=2` | 固定结束分钟比较两个水位 |
| `GET /{id}/trace/east?end=60&revision=2` | 采集源的参与、豁免和差量证据 |
| `POST /{id}/evidence` | 提交 `change_ref`、`end`、`revision` 获得凭证 |
| `GET /{id}/evidence/{摘要}` · `POST /{id}/verify` | 下载存档 · 提交完整凭证复算 |

## 工作流核验

```bash
python3 -m marginwake --check all
```

可用 `register`、`ingest`、`coverage`、`budget`、`burn`、`compare`、`preview`、`seal`、`trace`、`verify`、`journey_overlap`、`journey_exclusive`、`journey_boundary`、`journey_conflict` 单独走查。核验会在临时目录和本机临时端口使用真实生产接口，关闭进程时清理。正式自动化测试暂缓，样例不连接外部系统或生产数据。
