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
| `POST /{id}/corrections/preview` | 预览成组观测纠正的受影响区间与准入变化（不写入） |
| `POST /{id}/corrections` · `GET /{id}/corrections` | 提交有理由的成组纠正 · 查看纠正值守记录 |
| `GET /{id}/assessment?end=60&revision=2` | 指定分钟和可选水位核算 |
| `GET /{id}/contrast?end=60&origin=1&target=2` | 固定结束分钟比较两个水位 |
| `GET /{id}/trace/east?end=60&revision=2` | 采集源的参与、豁免和差量证据 |
| `POST /{id}/evidence` | 提交 `change_ref`、`end`、`revision` 获得凭证 |
| `GET /{id}/evidence/{摘要}` · `POST /{id}/verify` | 下载存档 · 提交完整凭证复算 |

观测纠正把同一条原始采集身份（采集源、分钟、进程代次）的累计事实成组替换为新值，并推进到新的观测水位。纠正请求带确认水位、理由、值守人和请求标识；写入期间若有新观测推进则整批按冲突退回，不留下部分替换。纠正点必须沿用原进程代次，且替换后整条同代序列的好、坏累计仍须非负增长，因此相邻同代点通常需要一次成组提交。旧读数不删除而标记封存，任何历史水位、水位对照和已封存凭证仍按当时看到的事实复算。纠正文本区每行一个点：`采集源 分钟 代次 累计请求 累计坏请求`。

## 工作流核验

```bash
python3 -m marginwake --check all
```

可用 `register`、`ingest`、`coverage`、`budget`、`burn`、`compare`、`preview`、`seal`、`trace`、`verify`、`correction` 单独走查。核验会在临时目录和本机临时端口使用真实生产接口，关闭进程时清理。正式自动化测试暂缓，样例不连接外部系统或生产数据。
