"""从权威 85 表 docx 逐条目抽取「空白表」Word 模板（2026-11-19，幂等）。

产物：`backend/templates/category/<栏目 code>.docx`（如 `T02.docx`）。
内容 = 源表的**表号行 + 标题段 + 该表全部物理表格**，版式原样保留（源表本身就是空白表：
表头 + 空行），因此它既能给「文件上传」类的老师下载填写，也是「表格」类在线表格的版式依据。

为什么不复用 `build_form_templates.py` 的落地流程：那条流程把模板写进 StorageDriver 并登记到
`archive_form_version.template_path` —— 只有存在在线表格的条目才挂得上。而文件上传类
（26 项）没有表格，模板得挂在**栏目**上，所以这里单独出目录，由
`app/services/category_template_service.py` 定位、`GET /archive-categories/{code}/template` 下发。

用法（backend 目录下）：

    python scripts/build_category_templates.py            # 只打印计划
    python scripts/build_category_templates.py --write    # 真正写文件
    python scripts/build_category_templates.py --write --force   # 覆盖已存在的
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.build_form_templates import build_template_docx  # noqa: E402
from scripts.form_docx_source import physical_positions  # noqa: E402
from scripts.seed_demo import CHILDREN  # noqa: E402

DEFAULT_SOURCE = Path(
    os.environ.get("TAMS_SOURCE_DOCX", "/mnt/h/档案/教学档案纵表格式(85).docx")
)
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "templates" / "category"


def _lookup(positions: dict[str, list[int]], code: str) -> tuple[str, list[int]]:
    """栏目 code → (源文档里的表号写法, 物理表位置)。

    表号写法不统一：目录里是 `T01`，源文档/表格目录里是 `1`（去前导零），
    子表是 `18-1`。这里两种都试，避免 T01–T09 被误判成「没有表」；
    返回的**命中写法**要拿去生成标题（`apply_source_title` 按表号查源表样式，
    传 `01` 查不到会退化成合成标题「表01 …」）。
    """
    raw = code[1:] if code.upper().startswith("T") else code
    major, _, minor = raw.partition("-")
    candidates = [raw]
    candidates.append(f"{int(major)}-{minor}" if minor else str(int(major)))
    for key in candidates:
        if positions.get(key):
            return key, positions[key]
    return candidates[-1], []


def main() -> int:
    parser = argparse.ArgumentParser(description="抽取栏目空白表 Word 模板")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE), help="权威 85 表 docx")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    parser.add_argument("--write", action="store_true", help="真正写文件（默认只打印计划）")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的模板")
    args = parser.parse_args()

    source = Path(args.source)
    if not source.is_file():
        print(f"✗ 找不到源文档：{source}")
        return 2
    out_dir = Path(args.out)

    positions = physical_positions(source)
    print(f"源文档：{source}\n物理表归属：{len(positions)} 个表号\n输出目录：{out_dir}")

    written = skipped = missing = 0
    for item in CHILDREN:
        code, name = item.code, item.name
        form_no, spots = _lookup(positions, code)
        target = out_dir / f"{code}.docx"
        if not spots:
            missing += 1
            print(f"  - {code} {name}：源表没有独立物理表，跳过（PDF 走合成版式回退）")
            continue
        if target.exists() and not args.force:
            skipped += 1
            continue
        if not args.write:
            print(f"  · {code} {name}：将写入 {target.name}（物理表 {spots}）")
            written += 1
            continue
        data = build_template_docx(source, spots, form_no, name)
        out_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written += 1
        print(f"  ✓ {code} {name} → {target.name}（{len(data) // 1024} KB）")

    verb = "写入" if args.write else "待写入"
    print(f"\n{verb} {written} 份 / 已存在跳过 {skipped} 份 / 无表 {missing} 份")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
