"""给当前工作区打一个自描述的备份包（排除可重建的依赖/缓存）。"""
from __future__ import annotations

import hashlib
import json
import os
import tarfile
from datetime import datetime
from pathlib import Path

ROOT = Path(r"D:\work\jaioxuedangan")
DEST_DIR = Path(r"D:\work\backups")
STAMP = datetime.now().strftime("%Y%m%d-%H%M%S")
OUT = DEST_DIR / f"jaioxuedangan-{STAMP}.tar.gz"

EXCLUDE_DIRS = {
    ".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".idea", ".vscode", ".git",
}
EXCLUDE_EXT = {".pyc", ".pyo", ".log"}
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db"}


def skip(path: Path) -> bool:
    if path.name in EXCLUDE_DIRS or path.name in EXCLUDE_NAMES:
        return True
    return path.suffix.lower() in EXCLUDE_EXT


def fingerprints() -> dict:
    dist = ROOT / "frontend" / "dist" / "assets"
    entries = sorted(p.name for p in dist.glob("index-*.js")) if dist.exists() else []
    docs = sorted(p.name for p in (ROOT / "docs").glob("*.md"))
    return {
        "frontend_dist_entry_chunks": entries,
        "docs_md_count": len(docs),
        "latest_docs": docs[-6:],
        "backend_test_files": len(list((ROOT / "backend" / "tests").glob("*.py"))),
    }


def main() -> None:
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    fp = fingerprints()
    count = 0
    total = 0
    with tarfile.open(OUT, "w:gz", compresslevel=6) as tf:
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if not skip(Path(dirpath) / d)]
            for fn in filenames:
                full = Path(dirpath) / fn
                if skip(full):
                    continue
                if full.resolve() == OUT.resolve():
                    continue
                rel = full.relative_to(ROOT).as_posix()
                tf.add(full, arcname=f"jaioxuedangan/{rel}")
                count += 1
                total += full.stat().st_size

        manifest = "\n".join(
            [
                "TAMS 工作区备份",
                f"备份时间(本机): {datetime.now().isoformat(timespec='seconds')}",
                f"源目录: {ROOT}",
                f"文件数: {count}    原始字节: {total}",
                f"排除: {sorted(EXCLUDE_DIRS)} + {sorted(EXCLUDE_EXT)} （依赖/缓存，可重建）",
                "说明: storage/ 已包含（运行时上传件不可重建）；frontend/dist 已包含（与线上一致）",
                "",
                "指纹:",
                json.dumps(fp, ensure_ascii=False, indent=2),
                "",
                "线上对应版本(2026-10-05 20:28 部署): /assets/index-CIoTZC2I.js（含实时通道 + 图片预览分流 + 编辑表格选表）",
            ]
        )
        data = manifest.encode("utf-8")
        info = tarfile.TarInfo("jaioxuedangan/BACKUP-MANIFEST.txt")
        info.size = len(data)
        info.mtime = int(datetime.now().timestamp())
        import io as _io

        tf.addfile(info, _io.BytesIO(data))

    digest = hashlib.sha256(OUT.read_bytes()).hexdigest()
    OUT.with_suffix(".sha256.txt").write_text(f"{digest}  {OUT.name}\n", encoding="utf-8")
    print(f"OK {OUT}")
    print(f"size={OUT.stat().st_size / 1024 / 1024:.2f} MB  files={count}  raw={total / 1024 / 1024:.2f} MB")
    print(f"sha256={digest}")
    print("fingerprints=" + json.dumps(fp, ensure_ascii=False))


if __name__ == "__main__":
    main()
