import asyncio
from app.core.database import get_session_factory
from app.services import system_config_service

async def main():
    factory = get_session_factory()
    async with factory() as session:
        print(await system_config_service.password_min_length(session))

asyncio.run(main())
