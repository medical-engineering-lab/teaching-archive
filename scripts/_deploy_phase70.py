"""Phase 70 部署：备份 -> 上传 -> 解压 -> 重建 -> 迁移 -> init_db -> 验收。

用法（密码只经环境变量传入，不落盘）：
    $env:DEPLOY_PWD='...'; python scripts/_deploy_phase70.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run  # noqa: E402

PROD = "/root/tams-prod"
PKG = r"D:\work\tams-deploy.tar.gz"
BUILD_LOG = "/root/tams-build-phase70.log"
CMP = "cd %s && docker compose -f docker-compose.prod.yml" % PROD
STAMP = time.strftime("%Y%m%d_%H%M%S")


def step(client, title, cmd, timeout=300):
    code, text = run(client, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)
    return code, text


def main():
    client = connect()
    # 1) 备份
    step(client, "数据库备份",
         "docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams "
         f"> /root/tams-p70-pre-{STAMP}.dump && ls -lh /root/tams-p70-pre-{STAMP}.dump",
         timeout=600)
    step(client, ".env 备份",
         f"cp -f {PROD}/.env /root/tams-p70-env-{STAMP}.bak && echo ENV_OK", 60)
    print(f"[备份时间戳] {STAMP}\n", flush=True)

    # 2) 上传
    sftp = client.open_sftp()
    sftp.put(PKG, "/root/tams-deploy.tar.gz")
    sftp.close()
    print("== 上传部署包 == 完成\n", flush=True)

    # 3) 解压覆盖
    step(client, "解压覆盖",
         f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz "
         "&& ls frontend/dist/index.html && ls docs/phase70-teacher-ia-and-collaboration-visibility.md "
         "&& ls .env && echo EXTRACTED", 300)
    client.close()

    # 4) 后台重建
    client = connect()
    # 注意：不要让 setsid 去执行 `cd ... && ...`（setsid 只吃单个程序名）——直接用 sh -c 包一层。
    step(client, "启动重建",
         f"nohup sh -c 'cd {PROD} && docker compose -f docker-compose.prod.yml "
         f"up -d --build' > {BUILD_LOG} 2>&1 < /dev/null & echo BUILD_STARTED", 60)
    client.close()

    deadline = time.time() + 30 * 60
    while time.time() < deadline:
        time.sleep(30)
        try:
            client = connect()
            _, text = run(client,
                          "pgrep -f '[d]ocker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; "
                          f"tail -1 {BUILD_LOG}", timeout=60)
            client.close()
            state = "DONE" if "DONE" in text else "BUILDING"
            print(f"[{time.strftime('%H:%M:%S')}] {state} | {text.splitlines()[-1][:110]}", flush=True)
            if state == "DONE":
                break
        except Exception as exc:
            print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
    else:
        raise SystemExit("构建超时（30 分钟）")

    # 5) 迁移 / init_db / nginx
    client = connect()
    step(client, "alembic upgrade head", f"{CMP} exec -T backend alembic upgrade head 2>&1 | tail -5", 600)
    step(client, "alembic current", f"{CMP} exec -T backend alembic current 2>&1 | tail -2", 120)
    step(client, "init_db 同步权限/配置",
         f"{CMP} exec -T -e PYTHONPATH=/app backend python scripts/init_db.py 2>&1 | tail -12", 600)
    step(client, "重启 nginx", f"{CMP} restart nginx", 120)

    # 6) 验收
    step(client, "容器状态", "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams", 60)
    step(client, "首页 / 健康检查",
         "curl -s -o /dev/null -w 'home=%{http_code}\\n' http://127.0.0.1/; "
         "curl -s -o /dev/null -w 'health=%{http_code}\\n' http://127.0.0.1/health; "
         "curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1", 120)
    client.close()


if __name__ == "__main__":
    main()
