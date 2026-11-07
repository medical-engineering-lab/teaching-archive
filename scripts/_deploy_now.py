"""一键部署当前工作区：备份 -> 上传 -> 解压 -> 重建 -> 迁移 -> init_db -> 验收。"""
from __future__ import annotations
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(r"D:\work\jaioxuedangan")))
from scripts._deploy_probe import connect, run  # noqa: E402

PROD = "/root/tams-prod"
PKG = r"D:\work\tams-deploy.tar.gz"
LOG = "/root/tams-deploy-build.log"
STAMP = time.strftime("%Y%m%d_%H%M%S")
CMP = f"cd {PROD} && docker compose -f docker-compose.prod.yml"


def step(c, title, cmd, timeout=300):
    code, text = run(c, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)
    return code, text


def main():
    c = connect()
    step(c, "数据库备份",
         "docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams "
         f"> /root/tams-dep-{STAMP}.dump && ls -lh /root/tams-dep-{STAMP}.dump", 600)
    step(c, ".env 备份", f"cp -f {PROD}/.env /root/tams-env-{STAMP}.bak && echo ENV_OK", 60)
    print(f"[备份时间戳] {STAMP}\n", flush=True)

    sftp = c.open_sftp(); sftp.put(PKG, "/root/tams-deploy.tar.gz"); sftp.close()
    print("== 上传部署包 == 完成\n", flush=True)

    step(c, "解压覆盖",
         f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz && ls frontend/dist/index.html "
         "&& ls .env && echo EXTRACTED", 300)
    step(c, "alembic heads（包内）",
         f"{CMP} exec -T backend alembic heads 2>&1 | tail -2", 120)
    c.close()

    # 后台重建：用 sh -c 包一层（setsid 不能直接执行 cd），并用短超时避免阻塞
    c = connect()
    try:
        run(c, f"nohup sh -c '{CMP} up -d --build' > {LOG} 2>&1 < /dev/null & echo BUILD_STARTED",
            timeout=10)
    except Exception as exc:  # noqa: BLE001 —— 后台进程会挂住 channel，正常现象
        print(f"[启动重建] 已发出（channel 超时属正常）：{type(exc).__name__}\n", flush=True)
    c.close()

    deadline = time.time() + 30 * 60
    while time.time() < deadline:
        time.sleep(25)
        try:
            c = connect()
            _, text = run(c, "pgrep -f '[d]ocker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; "
                             f"tail -1 {LOG} 2>/dev/null", timeout=40)
            c.close()
            print(f"[{time.strftime('%H:%M:%S')}] {text.strip()[:150]}", flush=True)
            if "DONE" in text:
                break
        except Exception as exc:  # noqa: BLE001
            print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
    else:
        raise SystemExit("构建超时（30 分钟）")

    c = connect()
    step(c, "alembic upgrade head", f"{CMP} exec -T backend alembic upgrade head 2>&1 | tail -4", 600)
    step(c, "alembic current", f"{CMP} exec -T backend alembic current 2>&1 | tail -2", 120)
    step(c, "init_db 同步权限/配置",
         f"{CMP} exec -T -e PYTHONPATH=/app backend python scripts/init_db.py 2>&1 | tail -6", 600)
    step(c, "重启 nginx", f"{CMP} restart nginx", 120)
    time.sleep(5)
    step(c, "容器状态", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams", 60)
    step(c, "首页 / 健康检查",
         "curl -s -o /dev/null -w 'home=%{http_code} ' http://127.0.0.1/; "
         "curl -s -o /dev/null -w 'health=%{http_code} ' http://127.0.0.1/health; "
         "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1", 120)
    c.close()


if __name__ == "__main__":
    main()
