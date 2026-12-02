# 原型 mod：wotban_bridge

> Phase 0 原型（**v0.1.1，已由用户真机一局验证加载/名册/结束链路**；v0.1.1 按真机数据校准 tank/匿名/日志）。
> **版本现状（2026-12-02）**：`meta.xml` 已是 **1.0.0**（2026-12-01 构建，含 token 鉴权 / 协议 v2）；2.4.2.1 下只需重打包、代码零改动（pyc 仍为 CPython 2.7，与游戏 2.4.2.1 运行时 2.7.18 一致）。**1.0.0 尚未在真机加载过**（历史真机记录是 0.1.1）。面向用户的安装与真机确认步骤见 [`../../docs/安装说明-插件.md`](../../docs/安装说明-插件.md)。
> 只做一件事：**战斗开始时把本局名册通过 127.0.0.1 TCP 发给本机桥接服务**，
> 并在战斗结束/退出时发结束事件。不实现任何战斗操作、不读内存、不注入 DLL、不发外网。

## 目录

```text
mod/wotban_bridge/
├── meta.xml                              # .wotmod 元数据（id=com.wotban.bridge）
├── src/res/scripts/client/
│   ├── gui/mods/mod_wotban_bridge.py     # 入口（客户端自动加载 mod_*.pyc，调用 init/fini）
│   └── wotban_bridge/                    # 业务包（py2.7 源码，9 个文件）
│       ├── app.py                        # 轮询状态机：战局检测/心跳/结束
│       ├── roster.py                     # 名册提取（对象链车名解析 + 匿名校准 + SPECIMEN v2）
│       ├── client.py                     # 非阻塞 socket 客户端（失败静默/限流日志/队列上限）
│       ├── protocol.py                   # JSON Lines 消息构造（含对象 repr 防御）
│       ├── game.py                       # BigWorld API 薄封装
│       ├── config.py                     # 配置（回环地址强制；可选配置文件覆盖）
│       ├── log.py                        # 日志：game.log 打印 + 可选自有文件（限流，绝不抛异常）
└── README.md
```

## 构建

```bat
bat\build_mod.bat
```

内部流程（`scripts/build_wotmod.py`）：

1. 用项目内 `tools/py27/python.exe`（官方 Python 2.7.18 解压副本）把 `src` 下全部 `.py`
   编译为 **magic `03f30d0a`** 的 pyc（与客户端 `win64\python27.dll` 2.7.18 一致）；
2. 打包为 `dist/wotban_bridge_<插件版本>_<游戏版本>.wotmod`（zip，ZIP_STORED；含 `meta.xml` + `res/`）；
3. 另出 `dist/res_mods_<游戏版本>.zip` 与解压目录（旧式安装/调试用）；
4. 自动在 **Python 2.7** 下跑冒烟：pyc-only 导入、假名册提取、BridgeApp→SocketClient 真实 TCP 收发、
   入口 pyc exec + init/fini、wotmod 结构与 pyc magic 校验（`tests/py27_smoke.py`）。

构建清单 `dist/build_manifest.json` 含哈希，用户安装前可核对。

## 安装（用户手动；本仓库不写游戏目录）

目标版本以 `<游戏目录>\mods\` 下**实际存在的版本目录**为准（`version.xml` 只兜底；本机 2026-12-02 为 **2.4.2.1**，之前是 2.4.2.0）。
**普通用户推荐用工具「安装插件」一键安装**（见 `../../docs/安装说明-插件.md`）；以下是源码仓库内的手动方式。

**方式 A（推荐）：.wotmod**

1. 完全退出游戏；
2. 把 `dist\wotban_bridge_1.0.0_2.4.2.0.wotmod` 复制到
   `<游戏目录>\mods\<当前游戏版本>\`（例：`F:\World_of_Tanks_CN\mods\2.4.2.1\`；本包里只带 2.4.2.0 那份，**同一份字节可直接用**，要让工具认出版本就把文件名改成 `wotban_bridge_1.0.0_2.4.2.1.wotmod`；如存在旧版 `wotban_bridge_*.wotmod` 建议只留一个，避免双版本共存）；
3. 启动本机桥接（`bat\run_bridge.bat`）后再进游戏（用 wot-ban 工具时不需要这一步，工具自带监听）。

**方式 B（调试）：res_mods 目录**

把 `dist\res_mods_1.0.0_2.4.2.0.zip` 解压到游戏根目录，得到
`res_mods\<当前游戏版本>\scripts\client\gui\mods\mod_wotban_bridge.pyc` 与
`res_mods\<当前游戏版本>\scripts\client\wotban_bridge\*.pyc`（包内目录名是 2.4.2.0，换版本时改目录名或用构建脚本按新版本重出）。

## 卸载 / 回滚

1. 退出游戏；
2. 删除 `<游戏目录>\mods\<版本>\wotban_bridge_*.wotmod`（方式 A）或
   删除 `<游戏目录>\res_mods\<版本>\scripts\client\gui\mods\mod_wotban_bridge.pyc` 与
   `<游戏目录>\res_mods\<版本>\scripts\client\wotban_bridge\`（方式 B）；
3. 无需改 `paths.xml`，无注册表写入；下次启动游戏即不再加载。

> 客户端 mod 加载器对旧式文件有 `.pyc_dis` 禁用约定（本机 `res_mods\...\CameraNode.pyc_dis` 实证），
> 但 .wotmod 直接删除即可，不必使用该约定。

## 日志与首局校准（真机 2026-11-27 校正）

⚠️ **客户端脚本日志位置 = 游戏根目录 `game.log`**（当前客户端 2.4.2.1 #1013 实测；2026-11-27 的 `2.4.2.0 #1005` 同样是这里）；
`python.log` 已停更于 2026-09-02，**不要再找它**。本 mod 输出全部带 `[wotban_bridge]` 前缀，便于检索：

```bat
findstr /C:"[wotban_bridge]" F:\World_of_Tanks_CN\game.log > %USERPROFILE%\Desktop\wotban_bridge_from_game_log.txt
```

0.1.1 起另有**自有日志文件**（默认开启，方便直接取日志；game.log 仍保留为可检索证据）：

- 路径：`%APPDATA%\Wargaming.net\WorldOfTanks\mods\wotban_bridge\wotban_bridge.log`
  （`%APPDATA%`=`C:\Users\<用户名>\AppData\Roaming`；超 2MB 自动轮转 `.1`）；
- 启动首行会打印 `log_file=... file_logging=True`，用户可直接定位；
- 可配置/关闭：`LOG_FILE_ENABLED` / `LOG_FILE_DIR` / `LOG_FILE_MAX_BYTES`；
- 开发/测试环境可用环境变量 `WOTBAN_BRIDGE_LOG_FILE=0` 关闭文件日志。

关键日志行：

- `INFO: mod started ...` —— 加载成功（能确认 mod 生效）；
- `INFO: bridge connected 127.0.0.1:39301` / `bridge unreachable ...` —— 与本机接收端连接状态（限流）；
- `INFO: battle start battle_id=... map=... vehicles=30 own_team=...` —— 名册取到并已发送；
- `INFO: SPECIMEN BEGIN ... SPECIMEN END` —— **首局字段校准包（v2，见下）**；
- `INFO: battle end ...` / `INFO: mod stopped ...` —— 结束与退出清理。

**首局校准（SPECIMEN v2）**：`config.DEBUG_DUMP_SPECIMEN = True`（默认）时，每进程第一次进战斗会打印：

- 完整 `vinfo.keys()`（v1 曾因截断导致需要猜字段）；
- `vehicleType` 对象链每层的类型名/公开属性/`userString`/`shortName`/`typeName`/`name` 取值；
- `fakeName` 与 `name` 是否相等、`accountDBID` 值与类型、`botDisplayStatus` 是否存在及取值；
- 解析结果 `tank_readable=...` 与 `identity_guess: dbid=... bot=... anonymous=...`。

## 真机校准结论（0.1.1，详见 `docs/真机校准修复报告-0.1.1.md`）

1. **车型**：`vinfo['vehicleType']` 是 `items.vehicles.VehicleDescriptor` 对象；0.1.0 把对象 `str()` 成 repr 写进 tank（真机 bug）。
   0.1.1 改为对象链解析：只接受字符串属性，优先 `userString`（本地化名）→ `shortName`/`typeName`/`name`（内部名）→ 空串，绝不输出对象 repr；
2. **匿名**：`fakeName` 对普通玩家恒非空且等于 `name`（真机 SPECIMEN 证据），**不是匿名标志**；
   0.1.1 以 `accountDBID == 0 且非 bot` 判定匿名/无法查询；
3. **机器人**：显式 `bot`/`player.isBot` 字段优先，否则 DBID=0 且昵称 `:名字:` 形式；`botDisplayStatus` 语义未证实，仅打印不参与判定。

## 配置（可选）

默认桥接地址 `127.0.0.1:39301`，仅接受回环地址。可在游戏根目录放
`mods/configs/wotban_bridge/config.json`（读取失败静默回退默认值）：

```json
{ "PORT": 39301, "POLL_INTERVAL": 1.0, "HEARTBEAT_INTERVAL": 5.0,
  "DEBUG_DUMP_SPECIMEN": true, "LOG_FILE_ENABLED": true }
```

> 注意：可选配置文件读取路径/时机依赖客户端 CWD，属**未证实**便利项；读不到就按默认值运行，
> 不影响主链路。

## 兼容性与版本适配

- 目标客户端：国服 **`2.4.2.0` / `2.4.2.1`**（`python27.dll` 2.7.18 / pyc magic `03f30d0a`；2.4.2.1 实测运行时仍是 Python 2.7.18、`gui/mods` 加载器形态未变，见仓库根 `docs/迭代-2026-12-02-2.4.2.1插件安装验证.md`）；**真机一局验证记录出自 0.1.1**，1.0.0 待补一次真机（步骤见 [`../../docs/安装说明-插件.md`](../../docs/安装说明-插件.md) §二）。
- 游戏每次更新（含小版本）会切换到 `mods\<新版本>\`，旧目录失效：
  1. 用同一份源码按新版本目录名重新构建（`bat\build_mod.bat --game-version <新版本>`）；**若包内 pyc 与游戏运行时 Python 版本一致，工具侧也支持「兼容复制」**（把旧包改名进新目录，2026-12-02 起）；
  2. 真机进一局，看 `game.log` 是否仍有 `[wotban_bridge]` 与 SPECIMEN v2 的 `tank_readable/identity_guess`；
  3. 若客户端 Python 版本变化（pyc magic 改变），需同步更换编译用 Python 版本。
- 实现刻意只依赖稳定 API：`BigWorld.player()` / `arena.vehicles` / `BigWorld.callback` / `cancelCallback`，
  不 hook 战斗 UI、不依赖版本易变的事件名。
