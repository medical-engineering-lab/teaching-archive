import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run

c = connect()
def step(title, cmd, timeout=180):
    code, text = run(c, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)

step("前端新资源包含填报修复文案",
     "curl -s http://127.0.0.1/assets/index-CDSAwQmB.js | grep -c '选择预设表格' || true; "
     "curl -s http://127.0.0.1/assets/index-CDSAwQmB.js | grep -c '项目档案详情' || true")
step("系统健康(经 nginx)",
     "curl -s http://127.0.0.1/api/v1/system/health | head -c 400; echo")
step("迁移版本",
     "cd /root/tams-prod && docker compose -f docker-compose.prod.yml exec -T backend alembic current 2>&1 | tail -1")
step("backend 最近错误日志",
     "docker logs --since 10m tams-prod-backend-1 2>&1 | grep -iE 'error|traceback|exception' | tail -10 || echo NO_ERROR")
step("frontend/worker/beat 状态",
     "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams")
c.close()
