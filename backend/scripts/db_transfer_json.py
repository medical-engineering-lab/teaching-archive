"""库到库搬运：把当前库全表导出成 JSON，再灌进另一台机器的同名库。

为什么不用 `pg_dump`：这台 WSL 里的 `pg_dump` 12.2 连不上本地 socket（`No such file or
directory`，而 `psql -h /var/run/postgresql` 正常），历史上还出现过「rc=0 但输出 0 字节」。
项目里已经用 asyncpg 直连做过多次备份，这里沿用同一条路。

```text
导出（本机 WSL，需先起 PostgreSQL）：
  /opt/tams/venv/bin/python backend/scripts/db_transfer_json.py --export /mnt/h/档案/tmp/dbmig

导入（目标机 backend 容器内，先 alembic upgrade head）：
  docker compose exec -e PYTHONPATH=/app backend \
    python scripts/db_transfer_json.py --import /app/dbmig
```

口径：
- **跳过 `alembic_version`** —— 目标库的版本由 `alembic upgrade head` 决定，不能被旧库覆盖；
- 导入前 `TRUNCATE ... RESTART IDENTITY CASCADE`，再 `SET session_replication_role = replica`
  （临时关掉外键触发器，省掉拓扑排序；事务提交后自动恢复）；
- 导入后按每张表的最大 id 回填序列（`pg_get_serial_sequence` + `setval`），否则下一次
  INSERT 会撞主键；
- 类型映射：`datetime/date` → ISO 串、`Decimal` → 字符串、`UUID` → 字符串、`bytea` →
  `{"__bytea__": base64}`、JSON 列原样（asyncpg 给的是文本）。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as dt
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

SKIP_TABLES = {"alembic_version"}

#: `_bak_*` 是历史迁移时的临时备份表（2026-11 的状态回滚留痕），新版 schema 里不存在，
#: 搬过去会因「表不存在」整批失败 —— 直接跳过。


def dsn_from_env() -> str:
    """优先 DATABASE_URL；缺省走本机 socket（WSL 里 sudo -u postgres 之外的普通用户）。"""
    url = os.environ.get("DATABASE_URL")
    if url:
        # SQLAlchemy 风格 → asyncpg 风格
        return url.replace("postgresql+asyncpg://", "postgresql://")
    return "postgresql://postgres@/tams?host=/var/run/postgresql"


def encode(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__bytea__": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, (list, tuple)):
        return [encode(item) for item in value]
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items()}
    return str(value)


def decode(value: Any) -> Any:
    if isinstance(value, dict) and set(value.keys()) == {"__bytea__"}:
        return base64.b64decode(value["__bytea__"])
    if isinstance(value, list):
        return [decode(item) for item in value]
    if isinstance(value, dict):
        return {k: decode(v) for k, v in value.items()}
    return value


def decode_for_type(value: Any, data_type: str, udt_name: str) -> Any:
    """按**目标列的类型**还原 —— asyncpg 是强类型的，`date` 列喂字符串会直接 DataError。

    这一步不能省：JSON 里日期 / 数值 / UUID 都是字符串，靠猜一定漏。
    """
    if value is None:
        return None
    if data_type == "ARRAY":
        if not isinstance(value, list):
            return value
        # 元素类型从 `_int8` / `_text` 这类 udt_name 推；非标量数组这里不特殊处理
        element_type = {
            "_date": "date",
            "_timestamptz": "timestamp with time zone",
            "_timestamp": "timestamp without time zone",
            "_numeric": "numeric",
            "_uuid": "uuid",
        }.get(udt_name, "")
        return [decode_for_type(item, element_type, "") if element_type else decode(item) for item in value]
    if data_type == "date":
        return dt.date.fromisoformat(str(value))
    if data_type == "timestamp with time zone":
        return dt.datetime.fromisoformat(str(value))
    if data_type == "timestamp without time zone":
        return dt.datetime.fromisoformat(str(value))
    if data_type == "time without time zone":
        return dt.time.fromisoformat(str(value))
    if data_type == "numeric":
        return Decimal(str(value))
    if data_type == "uuid":
        return UUID(str(value))
    if data_type == "bytea":
        return decode(value)
    # json / jsonb：asyncpg 默认按文本收发，字符串原样即可
    return value


async def table_list(conn: asyncpg.Connection) -> list[str]:
    rows = await conn.fetch(
        "select table_name from information_schema.tables "
        "where table_schema = 'public' and table_type = 'BASE TABLE' order by table_name"
    )
    return [
        row["table_name"]
        for row in rows
        if row["table_name"] not in SKIP_TABLES and not row["table_name"].startswith("_bak_")
    ]


async def columns_of(conn: asyncpg.Connection, table: str) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        select column_name, data_type, udt_name, is_identity, column_default,
               is_nullable
        from information_schema.columns
        where table_schema = 'public' and table_name = $1
        order by ordinal_position
        """,
        table,
    )
    return [dict(row) for row in rows]


async def export(out_dir: Path) -> int:
    dsn = dsn_from_env()
    conn = await asyncpg.connect(dsn)
    try:
        tables = await table_list(conn)
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, Any] = {"tables": [], "rows": 0}
        for table in tables:
            records = await conn.fetch(f'select * from public."{table}"')
            payload = [{key: encode(value) for key, value in dict(record).items()} for record in records]
            (out_dir / f"{table}.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            manifest["tables"].append({"table": table, "rows": len(payload)})
            manifest["rows"] += len(payload)
            print(f"  {table:<40} {len(payload):>6} 行")
        (out_dir / "_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"导出完成：{len(tables)} 表 / {manifest['rows']} 行 → {out_dir}")
        return 0
    finally:
        await conn.close()


async def import_dir(src_dir: Path) -> int:
    manifest = json.loads((src_dir / "_manifest.json").read_text(encoding="utf-8"))
    dsn = dsn_from_env()
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            await conn.execute("SET session_replication_role = replica")
            tables = [item["table"] for item in manifest["tables"]]
            # 先清空（CASCADE 处理外键），再灌
            for table in reversed(tables):
                await conn.execute(f'truncate table public."{table}" restart identity cascade')
            total = 0
            for table in tables:
                rows = json.loads((src_dir / f"{table}.json").read_text(encoding="utf-8"))
                if not rows:
                    continue
                columns = list(rows[0].keys())
                types = {
                    column["column_name"]: (column["data_type"], column["udt_name"])
                    for column in await columns_of(conn, table)
                }
                sql = (
                    f'insert into public."{table}" '
                    f'({", ".join(chr(34) + c + chr(34) for c in columns)}) '
                    f'values ({", ".join(f"${i}" for i in range(1, len(columns) + 1))})'
                )
                await conn.executemany(
                    sql,
                    [
                        [
                            decode_for_type(row.get(c), *types.get(c, ("text", "text")))
                            for c in columns
                        ]
                        for row in rows
                    ],
                )
                total += len(rows)
                print(f"  {table:<40} {len(rows):>6} 行")
            # 序列回填
            for table in tables:
                cols = await columns_of(conn, table)
                for column in cols:
                    name = column["column_name"]
                    default = column["column_default"] or ""
                    if "nextval(" not in default and not column["is_identity"]:
                        continue
                    seq = await conn.fetchval("select pg_get_serial_sequence($1, $2)", f"public.{table}", name)
                    if not seq:
                        continue
                    max_id = await conn.fetchval(f'select max("{name}") from public."{table}"')
                    if max_id is None:
                        continue
                    await conn.execute("select setval($1, $2, true)", seq, max_id)
            await conn.execute("SET session_replication_role = origin")
        print(f"导入完成：{len(tables)} 表 / {total} 行")
        return 0
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="库内容 JSON 搬运（导出 / 导入）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--export", metavar="DIR", help="导出到目录")
    group.add_argument("--import", dest="import_dir", metavar="DIR", help="从目录导入（先 alembic upgrade head）")
    args = parser.parse_args()
    if args.export:
        return asyncio.run(export(Path(args.export)))
    return asyncio.run(import_dir(Path(args.import_dir)))


if __name__ == "__main__":
    sys.exit(main())
