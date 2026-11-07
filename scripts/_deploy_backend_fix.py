"""上传最新包 -> 解压 -> 重建 backend/worker/beat -> 等待 -> 跑项目维护项修复脚本。"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

PROD = "/root/tams-prod"
CMP = "cd %s && docker compose -f docker-compose.prod.yml" % PROD
LOG = "/root/tams-build-fix.log"

c = connect()
sftp = c.open_sftp()
sftp.put(r"D:\work\tams-deploy.tar.gz", "/root/tams-deploy.tar.gz")
sftp.close()
print("uploaded", flush=True)
code, text = run(c, f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz && ls backend/scripts/repair_project_items.py && echo EXTRACTED", timeout=300)
print(code, text, flush=True)
code, text = run(c, f"{CMP} up -d --build backend worker beat > {LOG} 2>&1 & echo STARTED", timeout=60)
print(code, text, flush=True)
c.close()

deadline = time.time() + 25 * 60
while time.time() < deadline:
    time.sleep(30)
    try:
        c = connect()
        _, t = run(c, "pgrep -f '[d]ocker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; tail -1 " + LOG, timeout=60)
        c.close()
        state = "DONE" if "DONE" in t else "BUILDING"
        print(f"[{time.strftime('%H:%M:%S')}] {state} | {t.splitlines()[-1][:110]}", flush=True)
        if state == "DONE":
            break
    except Exception as e:
        print("ssh retry", e, flush=True)
else:
    raise SystemExit("build timeout")

c = connect()
for title, cmd, to in [
    ("容器", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams", 60),
    ("修复脚本 dry-run", f"{CMP} exec -T -e PYTHONPATH=/app backend python scripts/repair_project_items.py 2>&1 | tail -3", 300),
]:
    code, t = run(c, cmd, timeout=to)
    print(f"== {title} (exit={code}) ==\n{t}\n", flush=True)
c.close()
print("done")
