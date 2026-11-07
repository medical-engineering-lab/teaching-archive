import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

PROD = "/root/tams-prod"
CMP = "cd %s && docker compose -f docker-compose.prod.yml" % PROD

c = connect()

def step(title, cmd, timeout=600):
    code, text = run(c, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)

step("构建日志尾部", "tail -5 /root/tams-build-all.log")
step("容器状态", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams")
step("alembic upgrade head", f"{CMP} exec -T backend alembic upgrade head 2>&1 | tail -8")
step("alembic current", f"{CMP} exec -T backend alembic current 2>&1 | tail -2")
step("init_db 同步权限/配置", f"{CMP} exec -T -e PYTHONPATH=/app backend python scripts/init_db.py 2>&1 | tail -20")
step("重启 nginx", f"{CMP} restart nginx")
step("容器状态(复检)", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams")
step("首页 / 健康检查", "curl -s -o /dev/null -w 'home=%{http_code}\\n' http://127.0.0.1/; curl -s -o /dev/null -w 'health=%{http_code}\\n' http://127.0.0.1/health; curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1")
c.close()
print("finish done")
