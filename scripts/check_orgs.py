import asyncio
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def main() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as conn:
        rows = (await conn.execute(text(
            "select id, type, name, code, parent_id, status from department order by id"
        ))).all()
        for row in rows:
            print(row)
        print("--- users ---")
        users = (await conn.execute(text(
            "select id, username, real_name, department_id from \"user\" where deleted_at is null order by id"
        ))).all()
        for u in users:
            print(u)
    await engine.dispose()


asyncio.run(main())
