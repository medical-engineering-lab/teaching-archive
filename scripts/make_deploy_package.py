"""生成服务器部署包（tar.gz）。

用途：把当前工作区的可部署内容打包成一个 tar.gz，供上传到服务器
`docker compose -f docker-compose.prod.yml up -d --build` 使用。

约定（与 Phase 15 生产编排一致）：
- 前端为**静态镜像**，直接服务已构建的 `frontend/dist/`，故 dist 必须随包（服务器不再 npm 构建）。
  若改动前端源码，请先 `cd frontend && npm install && npm run build` 重新生成 dist 再打包。
- 后端镜像基于 `backend/`，pip 走阿里云镜像。

默认排除：`.git`、`node_modules`、各种缓存、`.env`、`*.log`、`*.docx`、临时脚本。

用法：
    python scripts/make_deploy_package.py                  # 输出到 D:\\work\\tams-deploy.tar.gz
    python scripts/make_deploy_package.py --out D:\\x.tar.gz
"""

from __future__ import annotations

import argparse
import os
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXCLUDE_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".venv",
    ".idea",
    ".vscode",
}
EXCLUDE_EXT = {".pyc", ".log", ".docx"}
EXCLUDE_NAMES = {".env", ".DS_Store", "Thumbs.db"}


def _skip(path: Path) -> bool:
    base = path.name
    if base in EXCLUDE_DIRS or base in EXCLUDE_NAMES:
        return True
    # 打包脚本自身、临时排查脚本
    if base.startswith(("_check", "_ls", "_pack", "_verify")):
        return True
    if base == "make_deploy_package.py":
        return True
    if path.suffix.lower() in EXCLUDE_EXT:
        return True
    return False


def build(out: Path) -> tuple[int, int]:
    count = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz", compresslevel=6) as tf:
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if not _skip(Path(dirpath) / d)]
            for fn in filenames:
                full = Path(dirpath) / fn
                if _skip(full):
                    continue
                rel = full.relative_to(ROOT).as_posix()
                tf.add(full, arcname=rel)
                count += 1
    return count, out.stat().st_size


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 TAMS 部署包")
    parser.add_argument("--out", default=r"D:\work\tams-deploy.tar.gz", help="输出 tar.gz 路径")
    args = parser.parse_args()

    out = Path(args.out)
    count, size = build(out)
    print(f"打包完成：{count} 个文件 -> {out}（{size / 1024 / 1024:.2f} MB）")


if __name__ == "__main__":
    main()
