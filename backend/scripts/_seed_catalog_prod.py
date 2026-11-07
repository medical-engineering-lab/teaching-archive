"""生产部署：只种 85 表目录树（不含演示师生/任务/档案），再回填表单挂接。"""

import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from app.core.database import get_session_factory
    from scripts.seed_demo import seed_categories
    from scripts.seed_forms import seed_forms

    factory = get_session_factory()
    async with factory() as session:
        r1 = await seed_categories(session)
        r2 = await seed_forms(session)
        await session.commit()
    print("categories:", r1)
    print("forms:", r2)


asyncio.run(main())
