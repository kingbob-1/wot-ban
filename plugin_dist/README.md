# plugin_dist · 实时对局插件发行目录

本目录是 **wot-ban 实时对局插件（wotban_bridge）的发行源**，由仓库维护、随便携包一起分发。
工具运行时的「安装插件」按钮会优先从这里取插件文件，缺失时再按 `index.json` 记录的
远端地址下载，然后复制到 `<游戏目录>\mods\<游戏版本>\`。**不需要用户手动复制文件**。

## 目录内容

| 文件 | 说明 |
|---|---|
| `wotban_bridge_<插件版本>_<游戏版本>.wotmod` | 插件安装包本体（文件名约定：`wotban_bridge_1.0.0_2.4.2.0.wotmod`） |
| `index.json` | 发行索引：记录每个 `.wotmod` 的文件名、插件版本、游戏版本、sha256 与字节大小 |
| `README.md` | 本说明 |

## index.json 格式（schema=1）

```json
{
  "schema": 1,
  "updated_at": "2026-12-01",
  "plugins": [
    {
      "file": "wotban_bridge_1.0.0_2.4.2.0.wotmod",
      "mod_version": "1.0.0",
      "game_version": "2.4.2.0",
      "sha256": "7dfa65696703e9a288ec3d34a615ece910c40f6a2ce1f705dab9a3ad76235fa7",
      "size": 62299
    }
  ]
}
```

- `schema`：索引格式版本，当前固定为 `1`；工具遇到不认识的版本会降级为「只按文件名找本地文件」。
- `updated_at`：索引更新时间（`YYYY-MM-DD`，仅提示用，不参与校验）。
- `plugins`：发行条目列表；同一个 `game_version` 可以有多条（按 `mod_version` 取最新）。
- `sha256` / `size`：**唯一可信的完整性凭据**；工具下载后必须校验，不符会删除坏文件并报错。

## 游戏版本约束

- 插件必须与游戏版本匹配：`.wotmod` 只能放进 `<游戏目录>\mods\<当前游戏版本>\`，
  例如游戏版本 `2.4.2.0` 对应 `mods\2.4.2.0\`。
- **版本目录口径（2026-12-01 加固）**：以 `<游戏目录>\mods\` 下**实际存在的版本目录**为准
  （`X.Y.Z.W` 形式的目录，多个时取最新的，按数值排序）；`mods\` 为空或不存在时才回退读
  `<游戏目录>\version.xml` 的 `<version>v.X.Y.Z.W</version>`。两者不一致时以实际目录为准，
  并在界面状态行里提示以哪个为准（实机观测到过 `version.xml` 写 `2.4.1.1`、而实际目录是
  `2.4.1.0`；客户端只认实际目录，按 XML 装会永远不生效）。
- 安装时还会在同一版本目录写入回环鉴权 token `wotban_bridge.token`（32 位十六进制）；
  插件启动读它、每条消息携带，工具用常量时间比较校验。已有合法 token 会沿用、不轮换。
- 游戏升级后旧目录里的插件仍会留在原目录（工具**不删除任何文件**），
  请在新版本目录里重新点一次「安装插件」；工具不会把不匹配版本的文件复制进新目录。

## 从远端拉取规则

- 远端基址（与 GitHub 仓库 `master` 分支保持一致）：
  - 索引：`https://raw.githubusercontent.com/kingbob-1/wot-ban/master/plugin_dist/index.json`
  - 文件：`https://raw.githubusercontent.com/kingbob-1/wot-ban/master/plugin_dist/<文件名>`
- 本地 `plugin_dist` 没有适配当前游戏版本的文件时，工具用标准库 `urllib` 拉取上述地址
  （遵循系统代理设置）；下载先写 `.part` 临时文件，sha256/size 校验通过后才原子替换正式文件，
  校验失败会删除 `.part` 并回中文错误。
- 只拉取 `index.json` 里登记过、且 `game_version` 与当前游戏一致的条目；不认识的条目一律忽略。
- 本目录**只由维护者发布**：新增插件包后运行 `scripts/sync_plugin_dist.py` 重建索引
  （`--check` 校验索引与文件一致），不要手工改 `index.json` 里的哈希。
