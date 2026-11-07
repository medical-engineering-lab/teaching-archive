"""Phase 23 整改版部署：上传 → 解压 → build → 迁移 → 冒烟。

用法：DEPLOY_PWD=... python scripts/_deploy_p23.py <phase>
phase: upload | build | wait | migrate | smoke
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

PKG = r"D:\work\tams-deploy.tar.gz"
phase = sys.argv[1] if len(sys.argv) > 1 else "upload"


def do_upload() -> None:
    c = connect()
    sftp = c.open_sftp()
    print("上传部署包（11MB，耐心等）...")
    sftp.put(PKG, "/root/tams-deploy.tar.gz")
    sftp.close()
    code, text = run(c, "ls -lh /root/tams-deploy.tar.gz | awk '{print $5}' && md5sum /root/tams-deploy.tar.gz | awk '{print $1}'")
    print(f"== 包体 (exit={code}) ==\n{text}\n")
    code, text = run(
        c,
        "cd /root/tams-prod && tar -xzf /root/tams-deploy.tar.gz && echo EXTRACTED && ls backend/migrations/versions/ | tail -4 && ls frontend/dist/index.html && ls /root/tams-prod/.env && echo ENV_OK",
        timeout=300,
    )
    print(f"== 解压覆盖 (exit={code}) ==\n{text}\n")
    c.close()


def do_build() -> None:
    c = connect()
    # 后台启动：用裸 channel 发起后立刻断开（nohup + 重定向保证远程存活），
    # 避免 paramiko stdout.read() 等 channel 关闭被本地沙箱 SIGTERM。
    ch = c.get_transport().open_session()
    ch.exec_command(
        "cd /root/tams-prod && nohup docker compose -f docker-compose.prod.yml up -d --build "
        "> /root/tams-build.log 2>&1 < /dev/null & disown"
    )
    time.sleep(3)
    ch.close()
    c.close()
    print("BUILD_STARTED (detached)")
    code, text = run(connect(), "sleep 2; head -3 /root/tams-build.log; echo ---; pgrep -f 'docker compose' > /dev/null && echo COMPOSE_RUNNING || echo COMPOSE_NOT_RUNNING", timeout=60)
    print(f"== 构建确认 (exit={code}) ==\n{text}\n")


def do_wait() -> None:
    c = connect()
    for i in range(60):
        code, text = run(c, "tail -5 /root/tams-build.log", timeout=60)
        print(f"[{i}] {text.strip().splitlines()[-1] if text.strip() else '(no log)'}")
        done, err = run(
            c,
            "grep -c 'Started' /root/tams-build.log 2>/dev/null; grep -ci 'error' /root/tams-build.log 2>/dev/null",
            timeout=30,
        )
        lines = err.strip().splitlines()
        started = lines[0] if lines else "0"
        if started.strip() != "0":
            print("构建完成（Started 出现）")
            break
        if "ERROR" in text.upper() and "error" in text.lower():
            print("疑似构建错误，查看完整日志：")
            code, full = run(c, "tail -40 /root/tams-build.log", timeout=60)
            print(full)
            break
        time.sleep(20)
    else:
        print("等待超时（20 分钟）")
    code, text = run(
        c,
        "docker compose -f /root/tams-prod/docker-compose.prod.yml ps --format 'table {{.Name}}\t{{.Status}}'",
        timeout=60,
    )
    print(f"== 容器状态 (exit={code}) ==\n{text}\n")
    c.close()


def do_migrate() -> None:
    c = connect()
    steps = [
        ("迁移 0012→0016", "docker exec tams-prod-backend-1 alembic upgrade head 2>&1 | tail -5"),
        ("当前版本", "docker exec tams-prod-backend-1 alembic current 2>&1 | tail -1"),
        ("表单种子(幂等)", "docker exec tams-prod-backend-1 python scripts/seed_forms.py 2>&1 | tail -2"),
        ("新表核对", "docker exec tams-prod-backend-1 python -c \"import sqlalchemy as sa; e=sa.create_engine(sa.URL.create('postgresql+psycopg2', username=__import__('os').environ.get('POSTGRES_USER','tams'), password=__import__('os').environ.get('POSTGRES_PASSWORD',''), host='db', database=__import__('os').environ.get('POSTGRES_DB','tams'))); insp=sa.inspect(e); ts=insp.get_table_names(); print('form_catalog_topic:', 'form_catalog_topic' in ts); print('task_required_form:', 'task_required_form' in ts); print('instance seq:', [c['name'] for c in insp.get_columns('archive_form_instance') if c['name']=='seq'])\""),
    ]
    for title, cmd in steps:
        code, text = run(c, cmd, timeout=300)
        print(f"== {title} (exit={code}) ==\n{text}\n")
    c.close()


def do_smoke() -> None:
    c = connect()
    steps = [
        ("health", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health; echo"),
        ("首页", "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/; echo"),
        ("前端含任务中心路由", "curl -s http://127.0.0.1/ | grep -c 'assets/index' "),
        ("登录冒烟", "curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{\"username\":\"admin\",\"password\":\"admin123\"}' | head -c 120"),
        ("backend 最近错误", "docker logs tams-prod-backend-1 2>&1 | grep -iE 'traceback|error' | tail -5"),
    ]
    for title, cmd in steps:
        code, text = run(c, cmd, timeout=120)
        print(f"== {title} (exit={code}) ==\n{text}\n")
    c.close()


if __name__ == "__main__":
    {"upload": do_upload, "build": do_build, "wait": do_wait, "migrate": do_migrate, "smoke": do_smoke}[phase]()
