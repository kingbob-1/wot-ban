# -*- coding: utf-8 -*-
"""工具内嵌桥接 mock 端到端证据（INT1）：mod 客户端 mock → 工具进程内 listener → AppService 匹配。

不启动游戏、不写游戏目录；只在 127.0.0.1 回环收发。证据写入 ``plugin/output/live_e2e/``。

跑法（仓库根 G:\\PythonProject\\wot-ban）：
    ..\\runtime\\python.exe plugin\\scripts\\demo_live_e2e.py
"""

from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
WOTBAN_ROOT = PLUGIN_ROOT.parent
if str(WOTBAN_ROOT) not in sys.path:
    sys.path.insert(0, str(WOTBAN_ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from src.live import LiveBattleController  # noqa: E402
from src.live import protocol  # noqa: E402


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def find_free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def wait_until(predicate, timeout=30.0, interval=0.1) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def main(argv) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    out_dir = PLUGIN_ROOT / "output" / "live_e2e"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = WOTBAN_ROOT / "data" / "wotban.db"
    if not db_path.is_file():
        print("[e2e] 缺少名单库：%s" % db_path)
        return 2
    db_hash_before = sha256_file(db_path)
    roster_path = out_dir / "demo_roster.json"
    print("[e2e] 1/4 生成 mock 名册（只读名单库抽样）")
    build = subprocess.run(
        [sys.executable, str(PLUGIN_ROOT / "mock" / "build_demo_roster.py"), "--db", str(db_path), "--out", str(roster_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    print((build.stdout or "").strip())
    if build.returncode != 0:
        print((build.stderr or "").strip())
        return 2

    print("[e2e] 2/4 启动工具内嵌 listener（LiveBattleController）")
    events = {}
    statuses = []
    event_ready = threading.Event()
    controller = LiveBattleController()
    direct = Qt.ConnectionType.DirectConnection

    def on_started(payload):
        events["started"] = payload
        event_ready.set()

    def on_ended(payload):
        events["ended"] = payload

    controller.battle_started.connect(on_started, direct)
    controller.battle_ended.connect(on_ended, direct)
    controller.status_changed.connect(lambda text: statuses.append(text), direct)
    port = find_free_port()
    if not controller.start(port):
        print("[e2e] listener 启动失败：%s" % statuses)
        return 3
    print("[e2e] listener listening:%d status=%s" % (controller.port, statuses[-1]))

    print("[e2e] 3/4 mock mod 发送名册")
    sender = subprocess.run(
        [
            sys.executable,
            str(PLUGIN_ROOT / "mock" / "mock_roster_sender.py"),
            "--port",
            str(controller.port),
            "--roster",
            str(roster_path),
            "--delay",
            "0.05",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    sender_output = (sender.stdout or "").strip()
    print(sender_output)
    if sender.returncode != 0:
        print((sender.stderr or "").strip())
        controller.stop()
        return 3
    if not event_ready.wait(20.0):
        print("[e2e] 未收到 battle_started 信号")
        controller.stop()
        return 3
    wait_until(lambda: "ended" in events, timeout=10.0)
    battle = events["started"]
    print("[e2e] 收到名册 battle_id=%s players=%d map=%s" % (battle["battle_id"], len(battle["players"]), battle["map"]))

    print("[e2e] 4/4 AppService.match_live_roster 匹配")
    from src.app.service import AppService

    service = AppService()
    started = time.time()
    matched = service.match_live_roster(battle["players"])
    match_seconds = round(time.time() - started, 4)
    controller.stop()
    hits = [item for item in matched if item.is_hit]
    db_hash_after = sha256_file(db_path)
    evidence = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "port": controller.port,
        "statuses": statuses,
        "battle": {key: battle[key] for key in ("battle_id", "map", "own_team", "vehicle_count")},
        "players_total": len(battle["players"]),
        "matched_total": len(matched),
        "hit_count": len(hits),
        "match_seconds": match_seconds,
        "matched": [
            {
                "nickname": item.nickname,
                "dbid": item.dbid,
                "team": item.team,
                "tank": item.tank,
                "clan_abbrev": item.clan_abbrev,
                "match_type": item.match_type,
                "level": item.level,
                "ban_count": item.ban_count,
                "latest_ban_day": item.latest_ban_day,
            }
            for item in matched
        ],
        "battle_end": events.get("ended"),
        "db_path": str(db_path),
        "db_sha256_before": db_hash_before,
        "db_sha256_after": db_hash_after,
        "db_unchanged": db_hash_before == db_hash_after,
        "sender_output": sender_output.splitlines(),
        "live_listener_source": "src/live（工具进程内，后台线程监听 127.0.0.1）",
    }
    report_path = out_dir / "live_e2e_report.json"
    report_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# 工具内嵌桥接 mock 端到端证据（INT1 / task-20）",
        "",
        "> 链路：mock mod（plugin/mock/mock_roster_sender.py）→ 工具进程内 LiveBattleController 监听 127.0.0.1:%d → AppService.match_live_roster → 命中 %d 人" % (port, len(hits)),
        "",
        "| 项 | 值 |",
        "|---|---|",
        "| battle_id | `%s` |" % battle["battle_id"],
        "| 地图 | %s |" % battle["map"],
        "| 名册人数 | %d |" % len(battle["players"]),
        "| 命中人数 | **%d** |" % len(hits),
        "| 匹配耗时 | %.4f s |" % match_seconds,
        "| 监听状态 | %s |" % " → ".join(statuses),
        "| DB 只读 | %s（before=%s… after=%s…）" % ("是" if db_hash_before == db_hash_after else "否", db_hash_before[:16], db_hash_after[:16]),
        "",
        "## 命中列表",
        "",
        "| 昵称 | 队伍 | 车型 | 匹配方式 | 等级 | 封禁条数 | 最近批次 |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in hits:
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |"
            % (item.nickname, item.team, item.tank or "-", item.match_type, item.level, item.ban_count, item.latest_ban_day or "-")
        )
    summary_path = out_dir / "live_e2e_summary.md"
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[e2e] OK hit=%d/%d db_unchanged=%s" % (len(hits), len(battle["players"]), db_hash_before == db_hash_after))
    print("[e2e] report=%s" % report_path)
    print("[e2e] summary=%s" % summary_path)
    return 0 if hits else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
