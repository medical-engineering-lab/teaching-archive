"""为模拟档案补真实可下载 PDF 版本链。

背景：`seed_full_demo_test_data.py` 之前只写了 revision 壳，`pdf_version_id` 为空，
所以材料行显示「无归档 PDF」，下载按钮不可用。

本脚本对 `change_type='submit' AND pdf_version_id IS NULL` 的 revision 逐条补齐：
1. 生成一份最小合法 PDF；
2. 写入 StorageDriver；
3. 建 `archive_file` + `archive_version`；
4. 回填 `archive_revision.pdf_version_id`，并更新 `archive.current_version_id`。

默认 dry-run，`--apply` 才写库；幂等可重复运行。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.storage_drivers import get_storage_driver  # noqa: E402
from app.models.archive import Archive, ArchiveFile, ArchiveRevision, ArchiveVersion  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.services import file_service  # noqa: E402


def build_minimal_pdf(title: str, body: str) -> bytes:
    """生成 ASCII 内容的最小合法 PDF。"""
    safe_title = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in title)
    safe_body = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in body)
    stream = (
        "BT /F1 12 Tf 72 780 Td ("
        + safe_title.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        + ") Tj 0 -20 Td ("
        + safe_body.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        + ") Tj ET"
    ).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


async def backfill(*, apply: bool) -> int:
    factory = get_session_factory()
    async with factory() as session:
        revisions = list(
            (
                await session.scalars(
                    select(ArchiveRevision)
                    .where(
                        ArchiveRevision.change_type == "submit",
                        ArchiveRevision.pdf_version_id.is_(None),
                    )
                    .order_by(
                        ArchiveRevision.archive_id,
                        ArchiveRevision.maintenance_item_id,
                        ArchiveRevision.revision_no,
                    )
                )
            ).all()
        )
        print(f"待补 PDF 的 submit revision：{len(revisions)} 条")
        if not apply or not revisions:
            if not apply:
                print("dry-run 结束（未写库）。确认后加 --apply。")
            return 0

        driver = get_storage_driver()
        created = 0
        for revision in revisions:
            archive = await session.get(Archive, int(revision.archive_id))
            if archive is None:
                continue
            item = (
                await session.get(MaintenanceItem, int(revision.maintenance_item_id))
                if revision.maintenance_item_id is not None
                else None
            )
            title = str(revision.title or (item.title if item is not None else "") or "Demo PDF")
            body = f"Archive {archive.archive_no} / revision {revision.revision_no}"
            pdf_bytes = build_minimal_pdf(title, body)
            md5 = hashlib.md5(pdf_bytes, usedforsecurity=False).hexdigest()
            sha256 = hashlib.sha256(pdf_bytes).hexdigest()
            object_key = file_service.build_object_key(".pdf", kind="pdf")
            temp_path = file_service.temp_root() / f"demo-pdf-{uuid.uuid4().hex}.pdf"
            temp_path.write_bytes(pdf_bytes)
            driver.put_stream(temp_path, object_key)

            file_record = ArchiveFile(
                original_name=f"{archive.archive_no}-v{revision.revision_no}.pdf",
                storage_name=Path(object_key).name,
                storage_path=object_key,
                storage_backend=driver.backend,
                file_kind="pdf",
                file_type="pdf",
                mime_type="application/pdf",
                file_size=len(pdf_bytes),
                md5=md5,
                sha256=sha256,
                conversion_status="not_required",
                metadata_json={
                    "demo": True,
                    "archive_id": int(archive.id),
                    "revision_id": int(revision.id),
                },
                uploader_id=int(revision.created_by or archive.uploader_id),
                created_at=revision.created_at or dt.datetime.now(tz=dt.UTC),
            )
            session.add(file_record)
            await session.flush()

            max_no = await session.scalar(
                select(func.max(ArchiveVersion.version_no)).where(
                    ArchiveVersion.archive_id == int(archive.id)
                )
            )
            version = ArchiveVersion(
                archive_id=int(archive.id),
                version_no=int(max_no or 0) + 1,
                file_id=int(file_record.id),
                file_name=file_record.original_name,
                file_size=len(pdf_bytes),
                file_type="pdf",
                md5=md5,
                pdf_file_id=None,
                uploader_id=int(revision.created_by or archive.uploader_id),
                source_ref=(
                    {"form_instance_id": int(item.form_instance_id)}
                    if item is not None and item.form_instance_id is not None
                    else None
                ),
                remark="Demo PDF backfill",
                created_at=revision.created_at or dt.datetime.now(tz=dt.UTC),
            )
            session.add(version)
            await session.flush()
            revision.pdf_version_id = int(version.id)
            archive.current_version_id = int(version.id)
            created += 1

        await session.commit()
        print(f"完成：生成并回填 PDF 版本 {created} 条")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="为模拟档案补真实可下载 PDF 版本链")
    parser.add_argument("--apply", action="store_true", help="写库；缺省 dry-run")
    args = parser.parse_args()
    return asyncio.run(backfill(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())