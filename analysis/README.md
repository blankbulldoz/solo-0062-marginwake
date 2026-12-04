# 采集改造决策复演包

配合 `DECISION.md`（技术决策记录）使用。所有输入均为合成数据，脚本只调用本仓库的
生产核算引擎（`marginwake.report.compute` 等），在临时 SQLite 上运行，不访问外部系统。

## 运行

```bash
# 生产工作流核验（基线，应 10 项全过）
python3 -m marginwake --check all

# 决策复演（应输出 19 个 PASS，退出码 0）
python3 -I analysis/replay.py
```

`-I` 以隔离模式运行，避免从当前目录拾取意外模块。

## 内容

- `replay.py`：重放石桥水位 1→2、构造对 M（维护边界）、W（窗口边界）、R（重启跨代），
  并断言「粗粒度同累计同待核、细粒度准入相反 / 跨代加密仍未知」等关键性质。
- `fixtures/`：三个构造对的契约与观测 JSON。粗粒度文件模拟现有 5 分钟级同步，
  细粒度文件模拟每分钟同步；成对文件在粗采样点上的 `(total, bad)` 逐点相等。
- `output/`：每次运行覆盖写出的原始引擎报告，供核对 `DECISION.md` 引用的全部数值。
- `explore.py`：辅助探查脚本，打印石桥样例各结束分钟的完整窗口与 trace 细节。

## 证伪入口

修改 `fixtures/` 内任一场景后重跑 `replay.py`：断言 FAIL 即表示 `DECISION.md` 第 7 节
列出的某条推翻条件被触发，需要按表重排采集改造顺序。
