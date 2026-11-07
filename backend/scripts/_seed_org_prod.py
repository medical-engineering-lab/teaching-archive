"""生产部署：只种组织机构树（学院+教研室），不含演示师生/任务/档案。"""

import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from app.core.database import get_session_factory
    from scripts.seed_demo import seed_organization

    factory = get_session_factory()
    async with factory() as session:
        r = await seed_organization(session)
        await session.commit()
    print("organization:", r)


asyncio.run(main())
