import asyncio
from app.core.database import get_session_factory
from app.repositories import system_config_repository
from app.services import system_config_service

async def main():
    factory = get_session_factory()
    async with factory() as session:
        print('password_min_length', await system_config_service.password_min_length(session))
        print('login_policy', await system_config_service.login_policy(session))
        print('page_size_policy', await system_config_service.page_size_policy(session))
        print('business_today', await system_config_service.business_today(session))
        print('image_to_pdf', await system_config_repository.get_effective(session, 'conversion.image_to_pdf_enabled'))
        print('max_filename_length', await system_config_repository.get_effective(session, 'upload.max_filename_length'))

asyncio.run(main())
