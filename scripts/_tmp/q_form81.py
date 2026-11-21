import asyncio, sys
sys.path.insert(0, '/mnt/h/档案/backend')
from sqlalchemy import text
from app.core.database import get_session_factory

async def main():
    f = get_session_factory()
    async with f() as s:
        vs = (await s.execute(text(
            "select id, version_no, status, effective_year from archive_form_version "
            "where form_id=59 order by version_no"
        ))).all()
        print('版本：', [dict(v._mapping) for v in vs])
        for v in vs:
            fr = (await s.execute(text(
                "select id, key, label, field_type, required, options, sort_order "
                "from archive_form_field where version_id=:v order by sort_order, id"
            ), {'v': int(v.id)})).all()
            print(f"\n--- version {v.id} (v{v.version_no}, status={v.status}) 字段 {len(fr)} ---")
            for x in fr:
                d = dict(x._mapping)
                print(' ', d['sort_order'], '|', d['key'], '|', d['label'], '|', d['field_type'],
                      '| req=', d['required'], '|', str(d['options'])[:220])

asyncio.run(main())
