import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run
PROD="/root/tams-prod"; CMP="cd %s && docker compose -f docker-compose.prod.yml"%PROD
c=connect(); sftp=c.open_sftp(); sftp.put(r"D:\work\tams-deploy.tar.gz","/root/tams-deploy.tar.gz"); sftp.close()
print(run(c,f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED",timeout=300)[1])
try: run(c,f"{CMP} up -d --build backend worker beat frontend > /root/tams-all2.log 2>&1 & echo STARTED",timeout=20)
except Exception: pass
c.close(); deadline=time.time()+25*60
while time.time()<deadline:
    time.sleep(25)
    try:
        c=connect(); _,t=run(c,"pgrep -f '[d]ocker compose -f docker-compose.prod.yml up' >/dev/null && echo BUILDING || echo DONE",timeout=40); c.close()
        if "DONE" in t: break
    except Exception: pass
c=connect(); print(run(c,f"{CMP} restart nginx >/dev/null 2>&1 && sleep 4 && curl -s -o /dev/null -w 'home=%{{http_code}}\\n' http://127.0.0.1/ && curl -s -o /dev/null -w 'health=%{{http_code}}\\n' http://127.0.0.1/api/v1/system/health",timeout=300)[1]); c.close()
