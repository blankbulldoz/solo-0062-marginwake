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

## 独立核对实验室（发布值守复验）

`verify_lab/` 是面向值守侧的独立核对工具：用自带的有理数参照器（不导入核算模块）对照真实 HTTP 接口的预算范围与裁决，并以「同一组累计点对应多种事件发生位置」的世界枚举检查界的完备性与范围精度。

```bash
python3 -m verify_lab daily          # 三类必复演样例 + 53 世界家族 + 精确网格锚点 + 规模计时 + 变异自检
python3 -m verify_lab scenarios       # 仅跑 S1 豁免切两块 / S2 零附近 / S3 补采消缺口
python3 -m verify_lab replay --case s1-split
```

三类钉死样例：一段差量被维护豁免切成两块（`lab-s1-split`，范围 `[-33.6, 15.6]` 与手算一致且存在可放行位置世界）、预算余量精确落在零附近（`lab-s2-zero/plus1/minus1/round`，含 1e-6 被四位显示成 `0.0` 但精确放行的陷阱）、石桥原水位 `[25,40)` 缺口补采后消失（`stonebridge` 水位 1→2，待核→放行，对照 gained `[[25,40]]`）。日常快速办法为「角点代数全量对照 + 种子位置抽样 + 小网格穷举锚」，其证明边界与切回精确对照的条件、可缩小复现的差错线索见 `verify_lab/README.md` 与 `VERIFICATION_REPORT.md`。
