"""校验备份包：可完整解压读取 + 关键文件在位。"""
from __future__ import annotations
import io, tarfile
from pathlib import Path

OUT = sorted(Path(r"D:\work\backups").glob("jaioxuedangan-*.tar.gz"))[-1]
KEY = [
    "jaioxuedangan/BACKUP-MANIFEST.txt",
    "jaioxuedangan/backend/app/services/archive_service.py",
    "jaioxuedangan/backend/app/core/events.py",
    "jaioxuedangan/backend/app/core/request.py",
    "jaioxuedangan/frontend/src/views/ArchivesView.vue",
    "jaioxuedangan/frontend/src/utils/realtime.ts",
    "jaioxuedangan/frontend/dist/index.html",
    "jaioxuedangan/docs/phase61-restore-fix-and-program-refactor.md",
    "jaioxuedangan/scripts/_deploy_probe.py",
]
with tarfile.open(OUT) as tf:
    names = {m.name for m in tf.getmembers()}
    total_files = sum(1 for m in tf.getmembers() if m.isfile())
    readable = 0
    for m in tf.getmembers():
        if m.isfile():
            f = tf.extractfile(m)
            assert f is not None
            f.read()
            readable += 1
    missing = [k for k in KEY if k not in names]
    print(f"archive      : {OUT.name}")
    print(f"files        : {total_files}  全部可读: {readable == total_files}")
    print(f"关键文件缺失 : {missing or '无'}")
    man = tf.extractfile("jaioxuedangan/BACKUP-MANIFEST.txt")
    print("---- MANIFEST 头 6 行 ----")
    print("\n".join(man.read().decode("utf-8").splitlines()[:6]))
