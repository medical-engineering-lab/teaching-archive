import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts._deploy_probe import connect, run
PROD="/root/tams-prod"; CMP="cd %s && docker compose -f docker-compose.prod.yml"%PROD; LOG="/root/tams-build-full.log"
c=connect(); sftp=c.open_sftp(); sftp.put(r"D:\work\tams-deploy.tar.gz","/root/tams-deploy.tar.gz"); sftp.close(); print("uploaded",flush=True)
code,text=run(c,f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED",timeout=300); print(code,text,flush=True)
code,text=run(c,f"{CMP} up -d --build backend worker beat frontend > {LOG} 2>&1 & echo STARTED",timeout=60); print(code,text,flush=True)
c.close()
deadline=time.time()+25*60
while time.time()<deadline:
    time.sleep(30)
    try:
        c=connect(); _,t=run(c,"pgrep -f '[d]ocker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; tail -1 "+LOG,timeout=60); c.close()
        st="DONE" if "DONE" in t else "BUILDING"; print(f"[{time.strftime('%H:%M:%S')}] {st} | {t.splitlines()[-1][:100]}",flush=True)
        if st=="DONE": break
    except Exception as e: print("retry",e,flush=True)
else: raise SystemExit("timeout")
c=connect()
code,t=run(c,f"{CMP} restart nginx && sleep 3 && docker ps --format '{{{{.Names}}}}\t{{{{.Status}}}}' | grep tams && curl -s -o /dev/null -w 'home=%{{http_code}}\\n' http://127.0.0.1/ && curl -s -o /dev/null -w 'health=%{{http_code}}\\n' http://127.0.0.1/api/v1/system/health",timeout=300)
print(f"== final (exit={code}) ==\n{t}")
c.close()
