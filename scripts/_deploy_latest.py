"""一次性部署最新包：备份 -> 上传 -> 解压 -> 重建 -> 迁移 -> init_db -> 验收。

用法（密码只经环境变量传入，不落盘）：
    $env:DEPLOY_PWD='...'; python scripts/_deploy_latest.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run  # noqa: E402

PROD = "/root/tams-prod"
PKG = r"D:\work\tams-deploy.tar.gz"
BUILD_LOG = "/root/tams-build-all.log"
CMP = "cd %s && docker compose -f docker-compose.prod.yml" % PROD


def step(client, title: str, cmd: str, timeout: int = 300) -> tuple[int, str]:
    code, text = run(client, cmd, timeout=timeout)
    print(f"== {title} (exit={code}) ==\n{text}\n", flush=True)
    return code, text


def main() -> None:
    client = connect()

    # 1) 备份数据库 + .env
    _, stamp = run(client, "date +%Y%m%d_%H%M%S")
    stamp = stamp.strip().splitlines()[-1]
    step(
        client,
        "数据库备份",
        "docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams "
        f"> /root/tams-pre-upgrade-{stamp}.dump && ls -lh /root/tams-pre-upgrade-{stamp}.dump",
        timeout=600,
    )
    step(client, ".env 备份", f"cp -f {PROD}/.env /root/tams-env-{stamp}.bak && echo ENV_OK", 60)
    print(f"[备份时间戳] {stamp}\n", flush=True)

    # 2) 上传部署包
    sftp = client.open_sftp()
    sftp.put(PKG, "/root/tams-deploy.tar.gz")
    sftp.close()
    print("== 上传部署包 == 完成\n", flush=True)

    # 3) 解压覆盖（.env 不在包内，保留）
    step(
        client,
        "解压覆盖",
        f"cd {PROD} && tar -xzf /root/tams-deploy.tar.gz "
        "&& ls frontend/dist/index.html && ls backend/migrations/versions/0039_maintenance_config.py "
        "&& ls .env && echo EXTRACTED",
        300,
    )
    client.close()

    # 4) 后台重建全部服务
    client = connect()
    _, started = step(
        client,
        "启动重建",
        f"nohup setsid sh -c '{CMP} up -d --build' > {BUILD_LOG} 2>&1 < /dev/null & echo BUILD_STARTED",
        60,
    )
    if "failed to execute" in started or "setsid:" in started:
        raise SystemExit(
            "构建未启动（setsid 执行失败）—— 检查命令包装："
            " \n" + started
        )
    client.close()

    # 5) 轮询构建
    deadline = time.time() + 30 * 60
    while time.time() < deadline:
        time.sleep(30)
        try:
            client = connect()
            _, text = run(
                client,
                "pgrep -f '[d]ocker.*compose.*up' >/dev/null && echo BUILDING || echo DONE; "
                f"tail -1 {BUILD_LOG}",
                timeout=60,
            )
            client.close()
            state = "DONE" if "DONE" in text else "BUILDING"
            print(f"[{time.strftime('%H:%M:%S')}] {state} | {text.splitlines()[-1][:110]}", flush=True)
            if state == "DONE":
                break
        except Exception as exc:  # noqa: BLE001
            print(f"[{time.strftime('%H:%M:%S')}] SSH 重试: {exc}", flush=True)
    else:
        raise SystemExit("构建超时（30 分钟）")

    # 6) 迁移 + init_db
    client = connect()
    step(client, "alembic upgrade head", f"{CMP} exec -T backend alembic upgrade head 2>&1 | tail -5", 600)
    step(client, "alembic current", f"{CMP} exec -T backend alembic current 2>&1 | tail -2", 120)
    step(
        client,
        "init_db 同步权限/配置",
        f"{CMP} exec -T -e PYTHONPATH=/app backend python scripts/init_db.py 2>&1 | tail -15",
        600,
    )
    step(client, "重启 nginx", f"{CMP} restart nginx", 120)

    # 7) 验收
    step(
        client,
        "容器状态",
        "docker ps --format '{{.Names}}\t{{.Status}}' | grep tams",
        60,
    )
    _, accept = step(
        client,
        "首页 / 健康检查 / 资源一致性",
        "curl -s -o /dev/null -w 'home=%{http_code}\\n' http://127.0.0.1/; "
        "curl -s -o /dev/null -w 'health=%{http_code}\\n' http://127.0.0.1/health; "
        "disk=$(grep -oE 'index-[A-Za-z0-9_-]+\\.js' /root/tams-prod/frontend/dist/index.html | head -1); "
        "served=$(curl -s http://127.0.0.1/ | grep -oE 'index-[A-Za-z0-9_-]+\\.js' | head -1); "
        "echo \"asset: disk=$disk served=$served\"; "
        "if [ -n \"$disk\" ] && [ \"$disk\" = \"$served\" ]; then echo ASSET_MATCH; "
        "else echo ASSET_MISMATCH; fi",
        120,
    )
    client.close()
    if "ASSET_MATCH" not in accept:
        raise SystemExit(
            "验收失败：服务中的前端产物与磁盘不一致——镜像没真重建，别信上面那些 200。"
            " \n" + accept
        )
    print("\n部署完成 ✅", flush=True)


if __name__ == "__main__":
    main()
