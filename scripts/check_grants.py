import asyncio
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def main() -> None:
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        rows = (await conn.execute(text(
            "select id, grantee_user_id, org_id, target_type, scope_level, status, can_reject from review_grant order by id"
        ))).all()
        print("review_grant 行数:", len(rows))
        for row in rows[:30]:
            print("  ", row)
        r2 = (await conn.execute(text("select count(*) from archive"))).scalar()
        print("archive 总数:", r2)
        r3 = (await conn.execute(text("select status, count(*) from archive group by status"))).all()
        print("按状态:", r3)
    await engine.dispose()


asyncio.run(main())
