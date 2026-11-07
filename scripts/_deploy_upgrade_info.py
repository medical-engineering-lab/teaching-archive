"""升级前信息收集：部署目录/.env/数据卷/当前版本。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts._deploy_probe import connect, run

c = connect()
checks = [
    ("部署目录", "docker inspect tams-prod-backend-1 --format '{{index .Config.Labels \"com.docker.compose.project.working_dir\"}}' 2>&1"),
    ("compose 文件", "docker inspect tams-prod-backend-1 --format '{{index .Config.Labels \"com.docker.compose.project.config_files\"}}' 2>&1"),
    ("数据卷", "docker inspect tams-prod-postgres-1 --format '{{range .Mounts}}{{.Type}} {{.Name}} -> {{.Destination}}{{println}}{{end}}' 2>&1"),
    ("backend 镜像创建时间", "docker inspect tams-prod-backend-1 --format '{{.Image}}' | xargs -I{} docker inspect {} --format '{{.Created}}' 2>&1"),
    ("当前迁移版本", "docker exec tams-prod-backend-1 alembic current 2>&1 | tail -2"),
    ("业务表数量", "docker exec tams-prod-postgres-1 psql -U tams -d tams -tAc \"select count(*) from information_schema.tables where table_schema='public'\" 2>&1"),
]
for title, cmd in checks:
    code, text = run(c, cmd)
    print(f"== {title} (exit={code}) ==\n{text}\n")
c.close()
