import asyncio
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def main() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as conn:
        async def q(sql: str):
            result = await conn.execute(text(sql))
            return result.all()

        print("栏目总数:", (await q("select count(*) from archive_category where deleted_at is null"))[0][0])
        print(
            "叶子栏目:",
            (
                await q(
                    "select count(*) from archive_category c where deleted_at is null "
                    "and not exists (select 1 from archive_category k where k.parent_id=c.id and k.deleted_at is null)"
                )
            )[0][0],
        )
        print(
            "顶层栏目:",
            (await q("select count(*) from archive_category where deleted_at is null and parent_id is null"))[0][0],
        )
        print("表格库:", (await q("select count(*) from archive_form"))[0][0])
        print("档案按学院:", await q("select college_id, count(*) from archive where deleted_at is null group by college_id order by 1"))
        print("有档案的栏目数:", (await q("select count(distinct category_id) from archive where deleted_at is null"))[0][0])
        print(
            "档案按类型:",
            await q("select archive_type, count(*) from archive where deleted_at is null group by 1"),
        )
    await engine.dispose()


asyncio.run(main())
