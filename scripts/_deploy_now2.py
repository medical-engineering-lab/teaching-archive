"""安全部署：先跑迁移（旧镜像仍在跑，容忍新列），成功后再重建镜像。"""
from __future__ import annotations
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(r"D:\work\jaioxuedangan")))
from scripts._deploy_probe import connect, run  # noqa: E402

PROD = "/root/tams-prod"
PKG = r"D:\work\tams-deploy.tar.gz"
LOG = "/root/tams-deploy2-build.log"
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
         f"> /root/tams-dep2-{STAMP}.dump && ls -lh /root/tams-dep2-{STAMP}.dump", 600)
    step(c, ".env 备份", f"cp -f {PROD}/.env /root/tams-env2-{STAMP}.bak && echo ENV_OK", 60)
    print(f"[时间戳] {STAMP}\n", flush=True)

    sftp = c.open_sftp(); sftp.put(PKG, "/root/tams-deploy.tar.gz"); sftp.close()
    print("== 上传完成 ==\n", flush=True)
    step(c, "解压覆盖",
         f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz && ls .env "
         "&& ls backend/migrations/versions/0054_maintenance_material_model.py && echo EXTRACTED", 300)

    # ---- 关键：先只把「新迁移」拷进正在运行的旧容器，单独验证迁移 ----
    step(c, "拷贝新迁移到运行中容器",
         "docker cp /root/tams-prod/backend/migrations/. tams-prod-backend-1:/app/migrations/ && echo COPIED", 120)
    code, text = step(c, "★ 迁移验证（先跑迁移，旧代码仍在跑）",
                      f"{CMP} exec -T backend alembic upgrade head 2>&1 | tail -8", 600)
    if code != 0 or "error" in text.lower():
        print("!!! 迁移失败 —— 已停止，未重建镜像；线上仍是旧代码+旧结构", flush=True)
        c.close()
        raise SystemExit(1)
    step(c, "迁移后 current", f"{CMP} exec -T backend alembic current 2>&1 | tail -2", 120)
    step(c, "列与回填核对",
         "docker exec tams-prod-postgres-1 psql -U tams -d tams -P pager=off -c "
         "\"SELECT count(*) AS items, count(title) AS titled, count(entry_no) AS numbered FROM maintenance_item;\" "
         "-c \"SELECT count(*) AS revs, count(title) AS titled FROM archive_revision;\"", 120)
    step(c, "旧代码仍可用（迁移后冒烟）",
         "curl -s -o /dev/null -w 'home=%{http_code} health=%{http_code}\\n' http://127.0.0.1/ http://127.0.0.1/health", 120)
    c.close()

    # ---- 迁移 OK，再重建镜像 ----
    c = connect()
    try:
        run(c, f"nohup sh -c '{CMP} up -d --build' > {LOG} 2>&1 < /dev/null & echo BUILD_STARTED", timeout=10)
    except Exception as exc:  # noqa: BLE001
        print(f"[启动重建] 已发出（channel 超时正常）：{type(exc).__name__}\n", flush=True)
    c.close()

    deadline = time.time() + 30 * 60
    while time.time() < deadline:
        time.sleep(25)
        try:
            c = connect()
            _, text = run(c, "pgrep -f '[d]ocker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; "
                             f"tail -1 {LOG} 2>/dev/null", timeout=40)
            c.close()
            print(f"[{time.strftime('%H:%M:%S')}] {text.strip()[:140]}", flush=True)
            if "DONE" in text:
                break
        except Exception as exc:  # noqa: BLE001
            print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
    else:
        raise SystemExit("构建超时")

    c = connect()
    step(c, "init_db", f"{CMP} exec -T -e PYTHONPATH=/app backend python scripts/init_db.py 2>&1 | tail -4", 600)
    step(c, "重启 nginx", f"{CMP} restart nginx", 120)
    time.sleep(5)
    step(c, "容器状态", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams", 60)
    step(c, "健康 / 产物",
         "curl -s -o /dev/null -w 'home=%{http_code} ' http://127.0.0.1/; "
         "curl -s -o /dev/null -w 'health=%{http_code} ' http://127.0.0.1/health; "
         "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1", 120)
    c.close()


if __name__ == "__main__":
    main()
