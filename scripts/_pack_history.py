"""本仓没有版本控制时的最小替代：打快照 / 看变更 / 单文件回退。

背景：`D:\\work\\jaioxuedangan` 没有 `.git`，改动既不可回退、也看不见「改了哪些文件」。
本脚本**复用已有的** `scripts/_pack_backup.py` 产出的 tar 快照
（`D:\\work\\backups\\jaioxuedangan-<时间戳>.tar.gz`），补齐版本控制里最要紧的两件事：

- `diff`    当前工作区 vs 某次快照：新增 / 删除 / 修改了哪些文件（可只看子树、可出 unified diff）
- `restore` 从快照里把**单个文件**取回来（取回前先把当前文件另存为 `.bak-<时间戳>`）

命名带 `_pack_` 前缀是有意的：`make_deploy_package.py` 的跳过规则会把 `_pack*`
排除在部署包外，所以它只是本机工具，不会跟着上生产。

用法：

    python scripts/_pack_history.py snap                           # 打一份新快照（转发 _pack_backup.py）
    python scripts/_pack_history.py list                           # 列出所有快照
    python scripts/_pack_history.py diff                           # 与最近一份快照对比
    python scripts/_pack_history.py diff --snapshot 20261011-140614
    python scripts/_pack_history.py diff --path backend/app        # 只看某个子树
    python scripts/_pack_history.py diff --text                   # 对文本文件输出 unified diff
    python scripts/_pack_history.py restore backend/app/main.py    # 单文件回退
    python scripts/_pack_history.py restore backend/app/main.py --dry-run
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import os
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

ROOT = Path(r"D:\work\jaioxuedangan")
BACKUP_DIR = Path(r"D:\work\backups")
PREFIX = "jaioxuedangan/"
MANIFEST_REL = "BACKUP-MANIFEST.txt"
PACKER = ROOT / "scripts" / "_pack_backup.py"

# 与 `_pack_backup.py` 保持**同一套**排除规则 —— 两边一旦漂移，diff 会报出根本不存在的「变更」。
EXCLUDE_DIRS = {
    ".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".idea", ".vscode", ".git",
}
EXCLUDE_EXT = {".pyc", ".pyo", ".log"}
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db"}

# diff 默认忽略构建产物：每次 build 几百个 hash 命名分块全变，会把真正的改动淹掉。
# 需要看时用 `--include-dist`。
DEFAULT_IGNORE_PREFIXES = ("frontend/dist/",)

TEXT_EXT = {
    ".py", ".ts", ".vue", ".js", ".mjs", ".cjs", ".json", ".md", ".css", ".scss",
    ".html", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".txt", ".csv", ".sql",
    ".sh", ".ps1", ".env", ".example",
}

# 超过这个体积只比大小、不算哈希（storage/ 里的上传件可能很大，全量哈希不划算）
HASH_LIMIT = 8 * 1024 * 1024


def should_skip(rel: str) -> bool:
    parts = rel.split("/")
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return True
    if parts[-1] in EXCLUDE_NAMES:
        return True
    return Path(rel).suffix.lower() in EXCLUDE_EXT


def is_text(rel: str) -> bool:
    return Path(rel).suffix.lower() in TEXT_EXT


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def all_snapshots() -> list[Path]:
    return sorted(BACKUP_DIR.glob("jaioxuedangan-*.tar.gz"))


def resolve_snapshot(stamp: str | None) -> Path:
    items = all_snapshots()
    if not items:
        sys.exit(f"✗ {BACKUP_DIR} 下没有快照，先跑 `python scripts/_pack_history.py snap`")
    if not stamp:
        return items[-1]
    for p in items:
        if stamp in p.name:
            return p
    sys.exit(f"✗ 找不到包含 “{stamp}” 的快照")


def snapshot_index(path: Path, rel_filter: str | None) -> dict[str, tuple[int, str | None]]:
    """读快照，返回 rel -> (size, sha256|None)。"""
    out: dict[str, tuple[int, str | None]] = {}
    with tarfile.open(path, "r:gz") as tf:
        for m in tf:
            if not m.isfile() or not m.name.startswith(PREFIX):
                continue
            rel = m.name[len(PREFIX):]
            if rel == MANIFEST_REL or should_skip(rel):
                continue
            if rel_filter and not rel.startswith(rel_filter):
                continue
            fh = tf.extractfile(m)
            data = fh.read() if fh is not None else b""
            out[rel] = (m.size, digest_bytes(data) if m.size <= HASH_LIMIT else None)
    return out


def current_index(rel_filter: str | None) -> dict[str, tuple[int, str | None]]:
    out: dict[str, tuple[int, str | None]] = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for fn in filenames:
            full = Path(dirpath) / fn
            rel = full.relative_to(ROOT).as_posix()
            if should_skip(rel):
                continue
            if rel_filter and not rel.startswith(rel_filter):
                continue
            size = full.stat().st_size
            out[rel] = (size, digest_bytes(full.read_bytes()) if size <= HASH_LIMIT else None)
    return out


def changed(old: dict, new: dict) -> tuple[list[str], list[str], list[str]]:
    added = sorted(k for k in new if k not in old)
    removed = sorted(k for k in old if k not in new)
    modified = sorted(
        k for k in (k for k in old if k in new) if old[k] != new[k]
    )
    return added, removed, modified


def group_counts(paths: list[str], depth: int = 2) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for p in paths:
        parts = p.split("/")
        key = "/".join(parts[:depth]) if len(parts) > depth else "/".join(parts[:-1]) or "."
        counts[key] = counts.get(key, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def unified_for(snapshot: Path, rel: str, context: int = 3, max_lines: int = 400) -> str:
    with tarfile.open(snapshot, "r:gz") as tf:
        try:
            fh = tf.extractfile(PREFIX + rel)
        except KeyError:
            return f"(快照里没有 {rel})\n"
        old_text = (fh.read() if fh is not None else b"").decode("utf-8", "replace").splitlines()
    target = ROOT / rel
    new_text = target.read_text(encoding="utf-8", errors="replace").splitlines() if target.exists() else []
    diff = list(
        difflib.unified_diff(old_text, new_text, fromfile=f"快照/{rel}", tofile=f"当前/{rel}", n=context)
    )
    if len(diff) > max_lines:
        diff = diff[:max_lines] + [f"...（已截断，共 {len(diff)} 行差异）"]
    return "\n".join(diff) + "\n"


def cmd_snap(_args: argparse.Namespace) -> int:
    code = subprocess.call([sys.executable, str(PACKER)])
    return code


def cmd_list(_args: argparse.Namespace) -> int:
    items = all_snapshots()
    if not items:
        print(f"（{BACKUP_DIR} 下还没有快照）")
        return 0
    print(f"{'时间戳':<20} {'大小MB':>8}  文件")
    for p in items:
        stamp = p.name[len("jaioxuedangan-"):-len(".tar.gz")]
        print(f"{stamp:<20} {p.stat().st_size / 1024 / 1024:>8.2f}  {p.name}")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    snapshot = resolve_snapshot(args.snapshot)
    rel_filter = args.path.replace("\\", "/").lstrip("/") if args.path else None
    old = snapshot_index(snapshot, rel_filter)
    new = current_index(rel_filter)
    added, removed, modified = changed(old, new)

    ignores = () if args.include_dist else DEFAULT_IGNORE_PREFIXES
    hidden = [p for p in added + removed + modified if p.startswith(ignores)]
    if ignores:
        added = [p for p in added if not p.startswith(ignores)]
        removed = [p for p in removed if not p.startswith(ignores)]
        modified = [p for p in modified if not p.startswith(ignores)]

    print(f"快照：{snapshot.name}")
    print(f"对比：{ROOT}" + (f"  （只看 {rel_filter}）" if rel_filter else ""))
    if ignores and hidden:
        print(f"已忽略构建产物 {len(hidden)} 个文件（{'、'.join(ignores)}，用 --include-dist 显示）")
    print()
    print(f"修改 {len(modified)} / 新增 {len(added)} / 删除 {len(removed)}")
    if not (added or removed or modified):
        print("\n（工作区与快照一致）")
        return 0

    for title, paths in (("修改", modified), ("新增", added), ("删除", removed)):
        if not paths:
            continue
        print(f"\n—— {title}（按目录聚合）——")
        for key, count in group_counts(paths):
            print(f"  {count:>4}  {key}/")
        print(f"  {title}文件清单：")
        for p in paths[: args.limit]:
            print(f"    {p}")
        if len(paths) > args.limit:
            print(f"    ...（还有 {len(paths) - args.limit} 个，用 --limit 调整）")

    if args.text:
        for p in modified:
            if not is_text(p):
                continue
            print(f"\n===== {p} =====")
            print(unified_for(snapshot, p))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    snapshot = resolve_snapshot(args.snapshot)
    rel = args.path.replace("\\", "/").lstrip("/")
    with tarfile.open(snapshot, "r:gz") as tf:
        try:
            member = tf.getmember(PREFIX + rel)
        except KeyError:
            print(f"✗ 快照里没有 {rel}")
            return 1
        fh = tf.extractfile(member)
        data = fh.read() if fh is not None else b""

    target = Path(args.out) if args.out else (ROOT / rel)
    print(f"来源快照：{snapshot.name}")
    print(f"回退文件：{rel}")
    print(f"写入目标：{target}")
    if args.dry_run:
        print("（--dry-run：未写入）")
        return 0

    if not args.out and target.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = target.with_name(target.name + f".bak-{stamp}")
        bak.write_bytes(target.read_bytes())
        print(f"当前版本已另存：{bak.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(f"✓ 已写入 {len(data)} 字节")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="没有版本控制时的快照 / 变更 / 单文件回退")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("snap", help="打一份新快照（转发 _pack_backup.py）").set_defaults(func=cmd_snap)
    sub.add_parser("list", help="列出所有快照").set_defaults(func=cmd_list)

    d = sub.add_parser("diff", help="当前工作区 vs 快照")
    d.add_argument("--snapshot", default=None, help="快照时间戳（子串匹配；缺省=最近一份）")
    d.add_argument("--path", default=None, help="只看某个子树，例如 backend/app")
    d.add_argument("--text", action="store_true", help="对修改过的文本文件输出 unified diff")
    d.add_argument("--include-dist", action="store_true", help="连 frontend/dist 一起比")
    d.add_argument("--limit", type=int, default=40, help="每个分组最多列几个文件")
    d.set_defaults(func=cmd_diff)

    r = sub.add_parser("restore", help="从快照取回单个文件")
    r.add_argument("path", help="仓库内相对路径，例如 backend/app/main.py")
    r.add_argument("--snapshot", default=None, help="快照时间戳（子串匹配；缺省=最近一份）")
    r.add_argument("--out", default=None, help="写到别处（用于安全试跑，不产生 .bak）")
    r.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    r.set_defaults(func=cmd_restore)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
