"""一次性并行消化 pending 文件转换（复用真实 conversion_service，与 worker 同代码路径）。

用法（WSL 内、venv 环境）：
    /opt/tams/venv/bin/python scripts/_oneshot_convert.py 821 830 836 ...
每个文件走 run_conversion_sync：claim（原子，防双跑）→ 转换 → 落 PDF 行。
与 Celery worker 并行安全——claim_file 只允许 pending/failed 被申领。
"""

from __future__ import annotations

import sys

from app.services import conversion_service


def main() -> int:
    ids = [int(a) for a in sys.argv[1:] if a.strip().isdigit()]
    if not ids:
        print("usage: _oneshot_convert.py <file_id> [<file_id> ...]", file=sys.stderr)
        return 2
    failed = 0
    for fid in ids:
        result = conversion_service.run_conversion_sync(fid, worker="oneshot-script")
        print(f"{fid}\t{result.status}\t{result.summary or ''}", flush=True)
        if result.status == "failed":
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
