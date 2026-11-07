"""SSH 隧道 + 临时库，直接在本地跑 test_statistics_integration（绕过 conftest 的假 DATABASE_URL）。"""
from __future__ import annotations
import os, select, socket, subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

SCRATCH = "tams_scratch_itest"
PY = r"D:\work\jaioxuedangan\backend\.venv\Scripts\python.exe"
BACKEND = r"D:\work\jaioxuedangan\backend"
c = connect()
_, pwd_out = run(c, "grep -E '^POSTGRES_PASSWORD=' /root/tams-prod/.env | cut -d= -f2-", timeout=30)
pg_pwd = pwd_out.strip()
_, ip_out = run(c, "docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' tams-prod-postgres-1", timeout=30)
pg_ip = ip_out.strip().splitlines()[-1].strip()
run(c, f"docker exec tams-prod-postgres-1 psql -U tams -d postgres -c \"DROP DATABASE IF EXISTS {SCRATCH};\" -c \"CREATE DATABASE {SCRATCH};\"", timeout=120)

transport = c.get_transport()
port = 15434
server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", port))
server.listen(16)


def handle(cli):
    try:
        ch = transport.open_channel("direct-tcpip", (pg_ip, 5432), cli.getpeername())
    except Exception:
        cli.close(); return
    if ch is None:
        cli.close(); return
    try:
        while True:
            r, _, _ = select.select([cli, ch], [], [], 120)
            if cli in r:
                d = cli.recv(8192)
                if not d: break
                ch.sendall(d)
            if ch in r:
                d = ch.recv(8192)
                if not d: break
                cli.sendall(d)
    finally:
        ch.close(); cli.close()


def loop():
    while True:
        try:
            cli, _ = server.accept()
        except OSError:
            return
        threading.Thread(target=handle, args=(cli,), daemon=True).start()


threading.Thread(target=loop, daemon=True).start()
time.sleep(0.4)

HARNESS = f'''
import asyncio, os, sys
os.environ["DATABASE_URL"] = "postgresql+asyncpg://tams:{pg_pwd}@127.0.0.1:{port}/{SCRATCH}"
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"
os.environ["JWT_SECRET"] = "scratch-secret-scratch-secret-1234"
os.environ["ENVIRONMENT"] = "test"
os.environ["STORAGE_ROOT"] = r"D:\\work\\jaioxuedangan\\backend\\.pytest_storage"
sys.path.insert(0, r"{BACKEND}")
sys.path.insert(0, r"{BACKEND}\\tests")
import test_statistics
asyncio.run(test_statistics.test_statistics_integration())
print("INTEGRATION_TEST_OK")
'''
proc = subprocess.run([PY, "-c", HARNESS], cwd=BACKEND, capture_output=True, text=True, timeout=1200)
print("---- stdout ----")
print(proc.stdout[-5000:])
print("---- stderr ----")
print(proc.stderr[-4000:])
print("exit", proc.returncode)

run(c, f"docker exec tams-prod-postgres-1 psql -U tams -d postgres -c \"DROP DATABASE IF EXISTS {SCRATCH} WITH (FORCE);\"", timeout=180)
print("dropped scratch", flush=True)
c.close()
