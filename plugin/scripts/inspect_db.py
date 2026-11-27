# -*- coding: utf-8 -*-
"""只读检查 wot-ban 主项目数据库（wotban.db）的表结构与数据规模。

约束：
- 以 SQLite read-only URI 打开（mode=ro），不建表、不写入、不改动 WAL；
- 主项目可能正在写入（WAL 模式），本脚本只做短查询，失败时回退 immutable=1 快照读取；
- 输出 JSON 证据到工作区。

用法：
    ..\\runtime\\python.exe scripts/inspect_db.py --db data\\wotban.db --out output/db_schema.json
"""

import argparse
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

# plugin 目录 -> wot-ban 仓库根 -> data/wotban.db（不写死机器绝对路径）
_DEFAULT_DB = str(Path(__file__).resolve().parents[2] / "data" / "wotban.db")
_DEFAULT_OUT = str(Path(__file__).resolve().parents[1] / "output" / "db_schema.json")


@dataclass
class Config:
    """命令行参数集中配置。"""

    db_path: str = _DEFAULT_DB
    out_path: str = r"output\db_schema.json"
    sample_rows: int = 3


def build_parser():
    parser = argparse.ArgumentParser(description="read-only inspection of wotban.db")
    parser.add_argument("--db", default=Config.db_path)
    parser.add_argument("--out", default=Config.out_path)
    parser.add_argument("--sample-rows", type=int, default=3)
    return parser


def connect_readonly(path, immutable=False):
    uri_path = os.path.abspath(path).replace("\\", "/")
    if immutable:
        uri = "file:%s?mode=ro&immutable=1" % uri_path
    else:
        uri = "file:%s?mode=ro" % uri_path
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def list_objects(connection):
    cursor = connection.cursor()
    cursor.execute("SELECT name, type, sql FROM sqlite_master WHERE type IN ('table','view','index') ORDER BY type, name")
    rows = []
    for name, kind, sql in cursor.fetchall():
        rows.append({"name": name, "type": kind, "sql": (sql or "")[:4000]})
    return rows


def table_summary(connection, table, sample_rows):
    cursor = connection.cursor()
    info = {"table": table, "columns": [], "count": None, "sample": []}
    try:
        cursor.execute('PRAGMA table_info("%s")' % table)
        info["columns"] = [
            {"name": row[1], "type": row[2], "notnull": row[3], "pk": row[5]} for row in cursor.fetchall()
        ]
        cursor.execute('SELECT COUNT(*) FROM "%s"' % table)
        info["count"] = cursor.fetchone()[0]
        if sample_rows > 0:
            cursor.execute('SELECT * FROM "%s" LIMIT %d' % (table, sample_rows))
            names = [desc[0] for desc in cursor.description]
            for row in cursor.fetchall():
                info["sample"].append(dict(zip(names, [str(value) if value is not None else None for value in row])))
    except sqlite3.Error as exc:
        info["error"] = repr(exc)
    return info


def collect_extra(connection):
    """采集与匹配逻辑直接相关的统计。"""
    extra = {}
    cursor = connection.cursor()
    queries = {
        "distinct_nicknames": "SELECT COUNT(DISTINCT nickname) FROM bans",
        "with_wgid": "SELECT COUNT(*) FROM bans WHERE wgid IS NOT NULL",
        "max_batch_day": "SELECT MAX(batch_day) FROM bans",
        "min_batch_day": "SELECT MIN(batch_day) FROM bans",
        "durations": "SELECT duration, COUNT(*) FROM bans GROUP BY duration ORDER BY COUNT(*) DESC LIMIT 20",
        "recent_batches": "SELECT batch_day, COUNT(*) FROM bans GROUP BY batch_day ORDER BY batch_day DESC LIMIT 10",
    }
    for key, sql in queries.items():
        try:
            cursor.execute(sql)
            rows = cursor.fetchall()
            extra[key] = [list(row) for row in rows] if key in ("durations", "recent_batches") else rows[0][0]
        except sqlite3.Error as exc:
            extra[key] = "ERROR: %r" % (exc,)
    try:
        cursor.execute("SELECT key, value, updated_at FROM meta ORDER BY key")
        extra["meta"] = [list(row) for row in cursor.fetchall()]
    except sqlite3.Error as exc:
        extra["meta"] = "ERROR: %r" % (exc,)
    return extra


def run(config):
    started = time.time()
    payload = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "db_path": config.db_path}
    connection = None
    access_mode = "mode=ro"
    try:
        connection = connect_readonly(config.db_path, immutable=False)
        connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.Error as exc:
        payload["readonly_warning"] = "mode=ro failed: %r; retry with immutable=1" % (exc,)
        if connection is not None:
            connection.close()
        connection = connect_readonly(config.db_path, immutable=True)
        access_mode = "mode=ro&immutable=1"
    payload["access_mode"] = access_mode
    print("[step] open %s (%s)" % (config.db_path, access_mode))

    objects = list_objects(connection)
    payload["objects"] = [{"name": item["name"], "type": item["type"]} for item in objects]
    tables = [item["name"] for item in objects if item["type"] == "table"]
    payload["tables"] = []
    for table in tables:
        summary = table_summary(connection, table, config.sample_rows)
        payload["tables"].append(summary)
        print("[step] table %-20s rows=%s cols=%s" % (table, summary.get("count"), len(summary.get("columns", []))))
    payload["extra"] = collect_extra(connection)
    connection.close()

    directory = os.path.dirname(os.path.abspath(config.out_path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory)
    with open(config.out_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print("[step] wrote %s (%.2fs)" % (config.out_path, time.time() - started))
    return payload


def main(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    args = build_parser().parse_args(argv)
    config = Config(db_path=args.db, out_path=args.out, sample_rows=args.sample_rows)
    run(config)


if __name__ == "__main__":
    main(sys.argv[1:])
