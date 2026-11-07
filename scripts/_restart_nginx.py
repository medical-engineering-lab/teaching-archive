import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run
c = connect()
code, t = run(c, "cd /root/tams-prod && docker compose -f docker-compose.prod.yml restart nginx && sleep 3 && curl -s -o /dev/null -w 'home=%{http_code}\\n' http://127.0.0.1/ && curl -s -o /dev/null -w 'health=%{http_code}\\n' http://127.0.0.1/api/v1/system/health", timeout=180)
print(code, t)
c.close()
