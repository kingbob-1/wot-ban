# 实时对局封禁标识插件（wot-ban/plugin，插件 v1.0.0）

> **已并入 wot-ban（2026-11-27 INT1）**：本目录是工具的插件子项目，不再是独立项目；
> 工具进程内已内嵌监听服务（`wot-ban/src/live/`），**用户不需要命令行/run_bridge.bat**。
> 用户流程（2026-11-28 第五轮起）= **在工具「实时对局」页点「安装插件」一键安装**（工具自动确认游戏版本 → 本地 `plugin_dist/` 有精确适配版本则直接用 → 没有则先试**兼容复制**（2026-12-02 起，包内 pyc 与游戏运行时 Python 版本一致才复制改名）→ 仍不行才从 GitHub 远端拉取并校验 → 复制到游戏 `mods\<版本>\`）；手动备选 = 把 `../plugin_dist/`（或本目录构建产物 `dist/`）下的 `.wotmod` 复制到游戏 `mods\<版本>\` 后打开工具（详见 `docs/安装说明-插件.md`）。
> 状态：Phase 0 完成 + 真机一局跑通；真机暴露的 tank/匿名/日志问题已在 mod **v0.1.1** 修复（`docs/真机校准修复报告-0.1.1.md`）。
> **版本现状（2026-12-02）**：插件源码/产物已到 **1.0.0**（2026-12-01 构建，`dist/build_manifest.json` 记录 `mod_version=1.0.0` / `game_version=2.4.2.0`），2.4.2.1 的包是同一份字节复制改名（见 `../plugin_dist/`）。**注意：1.0.0 尚未在真机加载过**——历史真机一局记录出自 0.1.1；安装与真机确认步骤见 `docs/安装说明-插件.md` §二。
> 集成契约（给 T21）：`wot-ban/src/live/契约-给T21.md`；迁移/集成报告：`docs/迁移清单与INT1集成报告-20261127.md`。

## 这是什么

一句数据链路：

```text
游戏内 Python mod（只读本局名册）
   → 127.0.0.1 TCP JSON Lines
   → 本机桥接服务（只读 wotban.db 匹配官方公开封禁记录）
   → 结构化命中 JSON（latest_report.json / 进程内回调）
   → 由 wot-ban 工具「实时对局」页面（另由 ui-dev 承接）决定怎么显示
```

本轮**只做链路与协议，不做任何显示形态**（用户 2026-11-27 口径：显示形态另行说明：
不做置顶悬浮窗/overlay）。原先的 overlay 原型已作废并移入 `delete/wot-ban-plugin/`。

## 合规红线（本项目永不触碰）

- 只用**官方支持的 Python mod 层**（游戏目录 `mods/<版本>/*.wotmod` / `res_mods/<版本>/`）；
- **不读游戏内存、不注入 DLL、不做自动瞄准/锁定/透视/模拟输入**；
- 只展示**官方公开历史封禁记录**，不判定"当前是否在作弊"；文案固定标注"不代表当前违规"；
- 不与外网通信（桥接只监听 `127.0.0.1`）；本仓库不写游戏安装目录（安装动作由用户手动完成）。

## 快速开始（本机调试；用户实际流程见上）

```bat
:: 以下 bat 仅供开发/真机抓数据调试，发行版用户不需要
bat\run_tests.bat        :: 48 项插件单测（含真机校准回归）
bat\run_demo.bat         :: mock 端到端（独立进程接收端，历史调试方式）
bat\build_mod.bat        :: 构建 .wotmod（Python 2.7 编译 + 冒烟）
..\..\runtime\python.exe bridge\run_bridge.py --inspect   :: 只读查看名单索引
```

工具内嵌监听的 mock 端到端证据：`..\runtime\python.exe plugin\scripts\demo_live_e2e.py`（在仓库根 `wot-ban/` 运行）
→ 证据落 `plugin/output/live_e2e/`。

真机测试（需用户本人启动游戏）见 [`docs/真机测试步骤.md`](docs/真机测试步骤.md)。

## 产物清单

| 路径 | 内容 | 状态 |
|---|---|---|
| `../plugin_dist/` | **发行目录（入库、随便携包分发）**：`wotban_bridge_1.0.0_2.4.2.0.wotmod` + `wotban_bridge_1.0.0_2.4.2.1.wotmod`（两者逐字节相同）+ `index.json`（文件名 / 插件版本 / 游戏版本 / sha256 / size，两条目、`updated_at=2026-12-02`）+ `README.md`；工具「安装插件」优先从这里取精确适配的包，没有则先兼容复制 | 发行源 |
| `../scripts/sync_plugin_dist.py` | 发行目录维护脚本：把 `plugin/dist` 的发布 `.wotmod` 同步进 `plugin_dist/` 并重建 `index.json`（2026-12-02 起为**合并保留**语义：源目录不产出的游戏版本条目在文件与校验值一致时保留）；`--check`（只校验，退出码 0/2）/ `--dry-run` / `--json` | 已测 |
| `mod/wotban_bridge/` | 原型 mod 源码（Python 2.7，9 个模块）+ `meta.xml`（`version=1.0.0`） | v1.0.0 |
| `dist/wotban_bridge_1.0.0_2.4.2.0.wotmod` | **构建产物**（63,031 B，sha256 `57673b38…c5ec00`，见 `dist/build_manifest.json`，2026-12-01 构建）；发行请用仓库根 `plugin_dist/`（2.4.2.1 那份是它的复制改名） | 可复现 |
| `dist/res_mods_1.0.0_2.4.2.0.zip` | 旧式 res_mods 安装形态（调试用，29,754 B） | 已生成 |
| `dist/build_manifest.json` | 构建清单（版本/哈希/条目/冒烟结果） | 已生成 |
| `bridge/` | 本机接收/匹配服务、结果存储、集成门面 `BridgeService` | 已测 |
| `mock/` | mock 名册发送器 + 从真实 DB 生成 demo 名册 | 已测 |
| `scripts/` | 静态盘点、构建、e2e demo、性能基线、pyc 字符串探针、API 符号扫描 | 已跑 |
| `tests/` | pytest 48 项（含真机 fixture 回归）+ Python 2.7 冒烟脚本 | 全绿 |
| `tools/py27/` | 官方 Python 2.7.18 解压副本（仅构建 pyc 用） | 就绪 |
| `output/` | 证据：`realdevice_20261127/`（真机留档）、`e2e_current/`（修复后 mock e2e）、静态盘点/性能基线 | 已留档 |
| `docs/` | 技术验证报告、修复报告、协议、设计、真机测试步骤、待用户输入清单、插件开发方式 | 已写 |

## 文档索引

- [相位 0 技术验证报告](docs/相位0-技术验证报告.md) —— 已证实/推断/未证实分级 + 未完成项 + 下一步入口
- [**真机校准修复报告（0.1.1）**](docs/真机校准修复报告-0.1.1.md) —— 真机一局结果 + tank/匿名/日志三项修复（问题→根因→改法→证据→复验步骤）
- [JSON 协议 v1](docs/JSON协议-v1.md) —— mod ↔ 本机 消息字段、时序、错误处理、版本演进
- [设计文档](docs/设计文档-对局封禁标识插件.md) —— 数据流、与 wot-ban 工具的集成点、版本适配、安装回滚、风险
- [真机测试步骤](docs/真机测试步骤.md) —— 用户手动执行的一局验证流程与回传材料（日志已校正为 game.log）
- [待用户输入：游戏内显示形态清单](docs/待用户输入-游戏内显示形态清单.md) —— 一次说清显示需求
- [坦克世界插件开发方式](docs/坦克世界插件开发方式.md) —— 插件开发知识底稿（顶部含真机校正补丁）
- [原型 mod 说明](mod/wotban_bridge/README.md) —— 构建/安装/卸载/日志判读

## 与 wot-ban 主项目的关系

- 本轮**不修改 wot-ban 内任何文件**（只读 `data/wotban.db`；数据库以 SQLite `mode=ro` 打开，
  e2e 已用 sha256 证明未被改动）；
- 集成接口已为「实时对局」页面预留两种方式（见设计文档 §4）：
  1. **同进程**：`from bridge.service import BridgeService` → `subscribe()` / `latest_report()`；
  2. **跨进程**：单独跑 `bridge/run_bridge.py`，页面读 `output/latest_report.json`。

## 已知限制

- 真机链路已通（2026-11-27 一局）：mod 加载/名册/心跳/battle_end 均验证；字段细节以 `game.log` 的 SPECIMEN v2 为准（可选复验）；
- 匿名玩家（DBID=0）无法匹配；`wgid` 覆盖仅 100/322,806 条，昵称匹配存在改名/重名误报风险
  （命中报告带 `confidence` 与 `matched_by` 供人工复核）；真机 30 人局未出现匿名/bot 样本，相关路径暂为逻辑测试；
- `tank` 优先本地化名，若客户端环境取不到则显示内部代号（如 `G56_E_100`），绝不显示对象 repr；
- 索引常驻内存约 **95 MB / 加载约 3.9 s**（322,806 条实测，见 `output/bench_lookup.json`）；
  桥接进程启动即后台预加载，正常进战斗时已就绪（粗测稳态单局查询 ~20 ms）；
- mod 自有日志默认写到 `%APPDATA%\Wargaming.net\WorldOfTanks\mods\wotban_bridge\wotban_bridge.log`（可配置/关闭）。
