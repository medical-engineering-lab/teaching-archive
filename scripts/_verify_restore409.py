"""补齐验收：不泄露 SQL / 不落库 / 回归抽查（ASCII 输出）。"""
from __future__ import annotations
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

BASE = "http://127.0.0.1/api/v1"
CK = "/tmp/tams-p61b.cookies"
c = connect()


def psql(sql):
    return run(c, "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"" + sql + "\"", timeout=90)[1].strip()


run(c, f"rm -f {CK}; curl -s -c {CK} -X POST " + BASE + "/auth/login -H 'Origin: http://112.124.62.53' "
    "-H 'Content-Type: application/json' --data '{\"username\":\"GM\",\"password\":\"1234567890\"}' > /tmp/p61b.json", timeout=60)
token = run(c, "python3 -c \"import json;print(json.load(open('/tmp/p61b.json'))['data']['access_token'])\"", timeout=30)[1].strip()
csrf = run(c, f"awk '$6 == \"tams_csrf\" {{print $7}}' {CK} | tail -1", timeout=30)[1].strip()

_, http_code = run(c, "curl -s -b " + CK + " -X POST '" + BASE + "/archives/110/restore' "
                     "-H 'Origin: http://112.124.62.53' -H 'Content-Type: application/json' "
                     "-H 'X-CSRF-Token: " + csrf + "' -H 'Authorization: Bearer " + token + "' "
                     "--data '{}' -o /tmp/p61b.out -w '%{http_code}'", timeout=120)
payload = run(c, "cat /tmp/p61b.out", timeout=30)[1]
low = payload.lower()
leaks = [b for b in ("sqlalchemy", "select ", "update archive", "asyncpg", "detail:", "parameters") if b in low]
env = json.loads(payload)

print("HTTP:", http_code.strip(), "| code:", env.get("code"), "| data:", env.get("data"))
print("SQL leak check:", "NONE" if not leaks else f"LEAKED {leaks}")
print("110 still deleted:", psql("select case when deleted_at is null then 'NO(restored!)' else 'YES(still deleted)' end from archive where id=110;"))
print("MAINT-8 rows:", psql("select string_agg(id::text || case when deleted_at is null then '(alive)' else '(deleted)' end, ',' order by id) from archive where archive_no='MAINT-8';"))
print("---- regression ----")
print("home/health:", run(c, "curl -s -o /dev/null -w '%{http_code} ' http://127.0.0.1/; curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/v1/system/health", timeout=60)[1])
print("events/ticket (expect 401):", run(c, "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/v1/events/ticket", timeout=60)[1])
print("preview header:", run(c, "curl -s -I 'http://127.0.0.1/api/v1/files/125/content?ticket=x' | grep -i x-frame-options | tail -1", timeout=60)[1])
c.close()
