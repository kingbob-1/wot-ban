# JSON 协议 v1（游戏内 mod ↔ 本机桥接服务）

> 状态：Phase 0 原型协议，已在 mock e2e 与 Python 2.7 冒烟中真实收发验证；**现已用于正式集成**（工具内「对局中」实时页）。
> 接收端：**wot-ban 工具内嵌本机桥接**（`wot-ban/src/live/`，`LiveBattleController` 契约见 `src/live/契约-给T21.md`）——工具启动即自动监听，用户无需运行独立 bridge 进程；`plugin/bridge/` 的 CLI（`run_bridge` 等）仅保留作调试/取证入口。
> 方向：**单向**（mod → 工具内嵌接收端）。mod 不读回包、不发起任何其他网络请求。
> 传输：TCP `127.0.0.1:39301`（默认端口，仅回环；当前版本未提供界面修改），**UTF-8 JSON Lines**：一行一个 JSON 对象，`\n` 结尾。

## 1. 消息包封

| 字段 | 类型 | 必有 | 说明 |
|---|---|---|---|
| `v` | int | 是 | 协议版本。当前 `1`；接收端遇到非 1 直接丢弃该行并记日志 |
| `type` | string | 是 | `hello` / `battle_start` / `heartbeat` / `battle_end` |
| `ts` | float | 是 | 发送端 Unix 时间戳（秒，可带小数） |

约束：单行 ≤ 1 MiB；接收端对未知字段忽略、未知 `type` 丢弃该行（不断连接）。

## 2. 消息类型

### 2.1 `hello`（mod 加载后 / 每局首个消息前）

```json
{"v":1,"type":"hello","mod":"wotban_bridge","mod_version":"0.1.1","ts":1795737000.123}
```

| 字段 | 说明 |
|---|---|
| `mod` | 固定 `wotban_bridge` |
| `mod_version` | mod 版本（用于真机排查/兼容判断） |

> 连接失败时 `hello` 与 `battle_start` 一起排队，恢复连接后按序发送；接收端可能先看到旧对局数据，
> 以 `battle_id` 判断新鲜度。

### 2.2 `battle_start`（战斗开始、名册可取到时发送一次）

```json
{
  "v": 1,
  "type": "battle_start",
  "battle_id": "1795737000001",
  "map": "34_redshire",
  "own_team": 1,
  "vehicle_count": 30,
  "players": [
    {"vehicle_id": 10001, "name": "示例玩家", "dbid": 123456789, "team": 1,
     "tank": "germany:G177_E65_Zwilling", "clan": "ABCD",
     "bot": false, "anonymous": false, "alive": true}
  ],
  "ts": 1795737010.456
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `battle_id` | string | 战局标识：优先 `arena.arenaUniqueID`，其次 `player.arenaUniqueID`，都没有时退化为 `local-<时间戳>-<本车ID>`（仅本机去重用） |
| `map` | string | 地图名（取 `arena.arenaType.name/geometryName`，取不到为空串） |
| `own_team` | int | 自己所在队伍（配合玩家 `team` 判断我方/敌方；0=未知） |
| `vehicle_count` | int | 名册人数（与 `players` 长度一致） |
| `players` | array | 玩家对象数组（见 §2.2.1），最多 64 个 |

#### 2.2.1 玩家对象

| 字段 | 类型 | 说明 | 数据来源/兜底 |
|---|---|---|---|
| `vehicle_id` | int | 载具 ID | `arena.vehicles` 的 key |
| `name` | string | 显示昵称，≤64 | `vinfo.name` → `vinfo.playerName` → `vinfo.player.name` → `arena.players[dbid].name` |
| `dbid` | int | 账号 DBID，0=未知/匿名/机器人 | `vinfo.accountDBID` → `vinfo.dbID` → `vinfo.player.accountDBID` → 按昵称反查 `arena.players` |
| `team` | int | 队伍原始值（1/2，0=未知） | `vinfo.team` → `vinfo.teamID` → `vinfo.player.team` |
| `tank` | string | **可读车名**：优先客户端本地化名（`userString`），退内部名（如 `G56_E_100`），拿不到为空串；**绝不输出对象 repr** | 对象链解析：`vehicleType` 沿 `typeDescriptor/type` 递归（≤4 层），每层只取字符串属性 `userString`→`shortName`→`typeName`→`name` |
| `clan` | string | 军团缩写，≤32 | `vinfo.clanAbbrev` → `vinfo.player.clanAbbrev` → `arena.players[dbid].clanAbbrev` |
| `bot` | bool | 机器人 | 显式 `bot`/`player.isBot` 字段；否则 `dbid==0` 且昵称形如 `:名字:` |
| `anonymous` | bool | 无法按 DBID 查询（匿名/无 ID；展示层应提示"无法查询"） | **`dbid == 0` 且非 bot**（`fakeName` 非空不代表匿名，见下） |
| `alive` | bool | 当前是否存活 | `isAlive`/`health`，取不到默认 true |

> **真机校准（2026-11-27，mod v0.1.1，见 `docs/真机校准修复报告-0.1.1.md`）**：
> 1. `vinfo['vehicleType']` 实测为 `items.vehicles.VehicleDescriptor` **对象**（不是字符串）。v0.1.0 把 `.type`
>    拿到的 `items.vehicles.VehicleType` 对象 `str()` 成 `<... object at 0x...>` 写进 `tank`（真机 bug）。
>    v0.1.1 改为「对象链 + 仅接受字符串属性」，并在协议/接收端双重拒绝对象 repr；
> 2. `fakeName` 对普通玩家**恒非空且等于 `name`**（真机 SPECIMEN 证据），是"对外显示名镜像"，**不是匿名标志**；
>    匿名判定以 `accountDBID == 0`（社区一手代码 + 真机 DBID 非 0 实证）为准；
> 3. `botDisplayStatus` 字段在真机 `vinfo.keys()` 中存在，但语义未证实，暂不参与判定。
>
> 赠送/兼容：即使旧版 0.1.0 mod 发来对象 repr，v0.1.1 接收端也会清空该字段（不会展示 repr）。

### 2.3 `heartbeat`（战斗进行中，默认每 5 秒）

```json
{"v":1,"type":"heartbeat","battle_id":"1795737000001","seq":3,"ts":1795737025.789}
```

| 字段 | 说明 |
|---|---|
| `battle_id` | 与 `battle_start` 一致 |
| `seq` | 本局内递增序号（从 1 开始） |

用途：让接收端判断「对局仍在进行」；接收端 v1 只记日志，不做超时清空（Phase 1 可按需实现）。

### 2.4 `battle_end`（战斗结束 / 客户端退出 / 战局被替换）

```json
{"v":1,"type":"battle_end","battle_id":"1795737000001","reason":"arena_gone","ts":1795737400.234}
```

| `reason` | 触发 |
|---|---|
| `arena_gone` | 连续 2 次轮询（默认 1s/次）检测不到 arena（防加载界面瞬时抖动误判） |
| `fini` | 客户端退出清理 |
| `battle_changed` | battle_id 变化（异常/快速重开） |
| 其他字符串 | 接收端按通用结束处理（宽容） |

## 3. 时序与重试

```text
mod 加载 ──hello──▶ 接收端
战斗开始（arena.vehicles 非空）──battle_start──▶（匹配/查库）
   ├─ 每 5s ──heartbeat──▶
   └─ 战斗结束 ──battle_end──▶
接收端进程退出：无回包、无需 ACK
```

- 连接策略：非阻塞 connect，失败每 3s 重试；发送队列上限 64 条，超出丢弃最旧（避免内存增长）；
- 连接失败**静默**：只按 key 限流写日志，绝不抛异常影响游戏；日志位置：客户端 `game.log`（`[wotban_bridge]` 前缀）
  + 可选自有文件 `%APPDATA%\Wargaming.net\WorldOfTanks\mods\wotban_bridge\wotban_bridge.log`（v0.1.1 起默认开启）；
- 无 ACK：v1 本地回环场景下 TCP 语义足够；断线期间产生的消息在重连后按序补发；
- 接收端对坏行（非法 JSON/版本不符/类型未知）丢弃并记日志，不主动断开。

## 4. 接收端输出（供 wot-ban 工具「对局中」页面消费）

mod 协议之上，桥接服务输出**命中报告**（内存对象 + `output/latest_report.json` 原子落盘 +
`output/battle_reports.jsonl` 追加历史）。字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `battle_id` / `map` / `own_team` | string/int | 透传自 `battle_start` |
| `players_total` | int | 本局名册人数 |
| `matched_count` | int | 命中人数 |
| `anonymous_count` | int | 匿名/无 DBID 人数（提示"查不到≠清白"） |
| `bot_count` | int | 机器人数 |
| `hits` | array | 命中对象数组（见 §4.1），排序：永久优先 → 次数降序 → 最近批次降序 |
| `index` | object | 名单索引快照：`records` / `distinct_names` / `latest_batch_day` / `db_meta_updated_at` / `load_seconds` / `wgid_rows` |
| `query_seconds` | float | 本次查询耗时 |
| `disclaimer` | string | 固定口径："仅展示官方公开历史封禁记录…查不到不代表清白" |
| `report_sequence` | int | 桥接进程内递增序号（页面可用它判断"新报告"） |
| `stored_at` | float | 落盘时间 |

### 4.1 命中对象

玩家原字段（`vehicle_id/name/dbid/team/tank/clan/bot/anonymous/alive`）之外：

```json
{
  "name": "示例玩家", "team": 2, "tank": "ussr:R158_Object_705A",
  "ban": {
    "records": 2, "times": 3, "first_day": "2024-01-30", "latest_day": "2026-11-06",
    "latest_reason": "使用违规插件", "latest_duration": "永久",
    "latest_duration_kind": "permanent", "permanent": true,
    "display_name": "示例玩家"
  },
  "matched_by": ["nickname"],
  "confidence": "medium"
}
```

| 字段 | 说明 |
|---|---|
| `ban.times` / `ban.records` | 封禁次数（`ban_times` 求和）/ 公开记录条数 |
| `ban.permanent` | 任一条记录为永久封禁（`永久/永封/永久封禁`；历史乱码 `姘镐箙` 自动修复） |
| `ban.latest_*` | 最近批次的原因/时长/日期 |
| `ban.display_name` | 官方记录里的昵称（改名/别名匹配时与对局昵称可能不同） |
| `matched_by` | `nickname`（昵称归一化匹配）/ `dbid`（`bans.wgid`）/ `alias`（`aliases` 表按 DBID 反查） |
| `confidence` | `high`=有 DBID/别名佐证；`medium`=仅昵称匹配（存在改名/重名风险，需人工复核） |

### 4.2 匹配口径（v1）

- 昵称归一化：`NFKC` → 去零宽字符 → 去首尾空白/压缩空白 → `casefold`；并修复历史 GBK/UTF-8 乱码；
- 匹配顺序：先昵称（归一化后唯一索引），再 `bans.wgid == dbid`，再 `aliases.account_id == dbid → 别名昵称`；
- 同一玩家多路命中时合并摘要（次数相加、取最近批次、永久取或），`matched_by` 记录全部方式；
- 已知局限：匿名玩家匹配不到；昵称改名/重名可能误报；`wgid` 覆盖率仅 100/322,806（2026-11-27 快照）。

## 5. 版本演进规则

- `v` 仅在**破坏性变更**时递增（字段改名/语义变化/传输变化）；
- 新增可选字段不升版：发送端可多发，接收端忽略未知字段；
- 新增消息类型：接收端 `v1` 会丢弃未知 `type` 并记日志（前向兼容），新增类型时同步升 `v` 更稳；
- 游戏小版本适配**不改协议**：只改 mod 内部字段兜底（`roster.py`）并重新打包。

## 6. 安全与隐私

- 只允许回环地址：mod 侧 `config.py` 强制 `Host=127.0.0.1`；桥接侧 `load_config` 强制监听 `127.0.0.1`；
- 不访问外网、不上传任何数据；名单查询全部在本机只读完成；
- v1 无鉴权（同机同用户场景）；Phase 1 可加「实例令牌 + 入站只允许本机进程」；
- 日志只记录事件摘要（不记录完整名册），避免无关数据落盘。
