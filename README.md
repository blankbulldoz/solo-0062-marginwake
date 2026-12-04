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

## 预算预占

发布组各自持绿色凭证排期、合到一起却共用同一份余量时，可用预占台账把多目标额度一次性占齐：一个变更可对几个已有目标分别申请坏请求额度，同一目标的预占共享同一份可信余量；整笔原子成功或拒绝，阻断回执定位到目标、水位与缺口；变更号幂等可找回，支持整笔撤回或确认消耗。新观测把最紧目标推向待核或额度不足时，已有排期不被自动撤销、已消耗不可撤回、可撤回额度与后续申请按最新水位分别裁决。完整语义、会计口径、并发与水位交错的先后认定见 [`docs/RESERVATION.md`](docs/RESERVATION.md)。

可复演样例（两变更仅共享 `shared-edge` 目标：各申请 18，可信余量 30，单独都能排、合计 36 超额；随后新观测把该目标经 `ambiguous`（−69.03～46.03）推向 `exhausted`（−53））：

```bash
python3 -m marginwake --reservation-story   # 七幕时间线：原子冲突、幂等、结算、水位恶化、10 线程并发、两种交错序
python3 -m marginwake --check=reservation   # 同一剧本的断言式核验
python3 -m marginwake --demo               # 浏览器中选择 duo-margin 查看预置台账与面板
```

样例契约与观测为 `examples/reservation-duo.json`、`examples/reservation-duo-base.json`、`examples/reservation-duo-water.json`，关键水位由真实核算引擎复算。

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
| `GET /{id}/reservations` | 预占台账：目标水位、四类额度、变更与事件全序 |
| `POST /{id}/reservation-targets` | 登记预算目标与首份可信水位（显式余量或评估水位） |
| `POST /{id}/reservation-targets/{目标}/water` | 发布新观测水位（trusted/pending/insufficient） |
| `POST /{id}/reservations/plan` | 多目标申请试算，返回可行性与逐目标阻断（不落账） |
| `POST /{id}/reservations` | 按 `change_ref` + `items[{target,bad_requests}]` 整笔预占；同号同体重放找回首次结果 |
| `GET /{id}/reservations/{变更号}` | 读取变更当前视图与逐行状态 |
| `POST /{id}/reservations/{变更号}/withdraw` · `/confirm` | 整笔撤回释放 · 整笔确认消耗（可带 `note`、`evidence_ref`） |

## 工作流核验

```bash
python3 -m marginwake --check all
```

可用 `register`、`ingest`、`coverage`、`budget`、`burn`、`compare`、`preview`、`seal`、`trace`、`verify`、`reservation` 单独走查。`reservation` 覆盖多目标原子预占、变更号幂等、逐目标阻断诊断、撤回/确认状态机、新水位降级与线程并发线性化；`--reservation-story` 会打印完整可复演时间线。核验会在临时目录和本机临时端口使用真实生产接口，关闭进程时清理。正式自动化测试暂缓，样例不连接外部系统或生产数据。
