# -*- coding: utf-8 -*-
"""Phase 241 端到端：表格「佐证内容」附件列（PDF）。

链路（与界面完全同一条）：
  FormRenderer「上传 PDF」→ `POST /archive-forms/instances/{id}/field-attachments`
  → content 行里写 `{attachment_id, file_name, file_size}` → 保存草稿（归属校验）
  → 归档 PDF 单元格只出**文件名**。

本脚本直接调服务层（而不是 HTTP），**全程 rollback**，演示数据零变化；
只有上传的那份 PDF 会落盘，脚本结束时物理删除。

用法（WSL）：
    bash scripts/_run_with_env.sh scripts/_e2e_field_attachment.py
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/mnt/h/档案/backend")

from sqlalchemy import select  # noqa: E402

from app.core.auth import DataScope, Principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.core.storage_drivers import get_storage_driver  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormAttachment,
    ArchiveFormData,
    ArchiveFormInstance,
)
from app.models.user import Role, User, UserRole  # noqa: E402
from app.schemas.forms import DraftSaveRequest  # noqa: E402
from app.services import form_field_attachment_service as fa  # noqa: E402
from app.services import form_pdf_service, form_service  # noqa: E402

FORM_NO = "81"
FIELD_KEY = "col8"
FILE_NAME = "Phase241探针-多模态检索.pdf"
# 最小合法 PDF（%PDF 魔数 + 一个空页）；校验只认魔数，不需要真实内容
PDF_BYTES = (
    b"%PDF-1.4\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def ok(label: str, condition: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}{(' — ' + detail) if detail else ''}")
    return condition


async def _principal_of(session, user_id: int) -> Principal:
    user = await session.get(User, user_id)
    if user is None:
        raise SystemExit(f"用户 {user_id} 不存在")
    roles = (
        await session.execute(
            select(Role.code)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == int(user_id))
        )
    ).scalars().all()
    return Principal(
        user_id=int(user.id),
        username=str(user.username),
        real_name=str(user.real_name or user.username),
        college_id=user.college_id,
        department_id=user.department_id,
        roles=tuple(str(r) for r in roles),
        # 演示账号的教师权限里至少有 `maintenance:self:edit`（材料/表单本人可写）；
        # 这里只需所有权那条链，故给最小集合，别用空集合去撞 can_write_entry。
        permissions=frozenset({"maintenance:self:edit"}),
        data_scope=DataScope.SELF,
        is_super="SUPER_ADMIN" in roles,
    )


async def _pick_instance(session) -> tuple[ArchiveFormInstance, int]:
    """挑一份「表81 + 草稿档案 + 有负责人」的实例。"""
    form_ids = (
        await session.execute(select(ArchiveForm.id).where(ArchiveForm.form_no == FORM_NO))
    ).scalars().all()
    instances = (
        await session.execute(
            select(ArchiveFormInstance)
            .where(ArchiveFormInstance.form_id.in_(form_ids))
            .order_by(ArchiveFormInstance.id.desc())
            .limit(20)
        )
    ).scalars().all()
    for instance in instances:
        if instance.archive_id is None:
            continue
        archive = await session.get(Archive, int(instance.archive_id))
        if (
            archive is not None
            and str(archive.status) == "draft"
            and archive.responsible_user_id
        ):
            return instance, int(archive.responsible_user_id)
    raise SystemExit("找不到可用的表81 草稿实例（需要 draft 档案 + 负责人）")


async def main() -> int:
    factory = get_session_factory()
    async with factory() as session:
        instance, owner_id = await _pick_instance(session)
        # ⚠️ rollback 会让 ORM 对象过期；后面 finally 里再读 `instance.id` 会触发
        # 同步懒加载 → MissingGreenlet。所有 id 先落成普通 int。
        instance_id = int(instance.id)
        archive_id = int(instance.archive_id or 0)
        principal = await _principal_of(session, owner_id)
        data = (
            await session.execute(
                select(ArchiveFormData).where(ArchiveFormData.instance_id == instance_id)
            )
        ).scalar_one_or_none()
        original = dict(data.content or {}) if data is not None else {}
        print(
            f"实例 #{instance_id}（archive #{archive_id}）负责人={principal.username}"
            f" 现有数据行={'有' if data is not None else '无（空草稿）'}"
            f" 现有行数={len((original.get('rows') or []))}"
        )

        storage_path: str | None = None
        passed = True
        try:
            # ① 上传（一格一份 PDF）
            ref = await fa.upload_pdf(
                session,
                principal=principal,
                instance_id=instance_id,
                field_key=FIELD_KEY,
                file_name=FILE_NAME,
                data=PDF_BYTES,
                meta={"request_ip": "127.0.0.1", "user_agent": "e2e-phase241"},
            )
            passed &= ok(
                "上传返回 attachment_id / file_name",
                bool(ref.get("attachment_id")) and ref.get("file_name") == FILE_NAME,
                str(ref),
            )

            row = (
                await session.execute(
                    select(ArchiveFormAttachment).where(
                        ArchiveFormAttachment.id == int(ref["attachment_id"])
                    )
                )
            ).scalar_one()
            storage_path = row.storage_path
            passed &= ok(
                "附件行挂在实例 + 字段上（不挂材料）",
                int(row.instance_id or 0) == instance_id
                and str(row.field_key) == FIELD_KEY
                and row.maintenance_item_id is None,
            )
            passed &= ok("文件已落盘", get_storage_driver().exists(storage_path))

            # ② 保存草稿：content 行里写引用（会跑归属校验）
            rows = list(original.get("rows") or [])
            rows.append(
                {
                    "col1": str(len(rows) + 1),
                    "col2": "Phase241 探针论文",
                    "col7": "SCI",
                    FIELD_KEY: ref,
                }
            )
            saved = await form_service.save_draft(
                session,
                principal=principal,
                instance_id=instance_id,
                payload=DraftSaveRequest(content={**original, "rows": rows}),
            )
            passed &= ok("保存草稿成功且仍可编辑", saved.editable is True)

            fresh = (
                await session.execute(
                    select(ArchiveFormData).where(ArchiveFormData.instance_id == instance_id)
                )
            ).scalar_one()
            saved_row = (fresh.content.get("rows") or [])[-1]
            passed &= ok(
                "content 行里保留了附件引用",
                (saved_row.get(FIELD_KEY) or {}).get("attachment_id") == ref["attachment_id"],
                str(saved_row.get(FIELD_KEY)),
            )

            # ③ 归档 PDF：按当前内容渲染（只读，不写 archive_file）
            pdf, file_name, _hit = await form_pdf_service.render_instance_pdf(
                session, principal=principal, instance_id=instance_id
            )
            passed &= ok("渲染出非空 PDF", pdf.startswith(b"%PDF") and len(pdf) > 800, file_name)
            with tempfile.TemporaryDirectory(prefix="e2e-241-") as tmp:
                path = Path(tmp) / "out.pdf"
                path.write_bytes(pdf)
                text = subprocess.run(
                    ["pdftotext", "-layout", str(path), "-"],
                    capture_output=True,
                    text=True,
                    check=False,
                ).stdout
            # 表格列窄时中文会折行，且 `pdftotext -layout` 会把相邻列的同视觉行穿插
            # （实测得到 `…探针-多` + 题目列的`文` + `模态检索.pdf`），整名不一定连续。
            # 因此校验两个独特片段都出现即可证明「单元格渲染的是文件名」。
            compact = "".join(text.split())
            passed &= ok(
                "PDF 里出现佐证文件名",
                "Phase241探针" in compact and "模态检索.pdf" in compact,
                f"len={len(text)} 含佐证列={'佐证内容' in text}",
            )

            # ④ 越权引用必须被拒：改一个不存在的 attachment_id
            bad_rows = list(rows)
            bad_rows[-1] = {
                **bad_rows[-1],
                FIELD_KEY: {"attachment_id": 99999999, "file_name": "x.pdf", "file_size": 1},
            }
            try:
                await form_service.save_draft(
                    session,
                    principal=principal,
                    instance_id=instance_id,
                    payload=DraftSaveRequest(content={**original, "rows": bad_rows}),
                )
                passed &= ok("伪造 attachment_id 被拒", False, "居然保存成功了")
            except Exception as exc:  # noqa: BLE001
                passed &= ok(
                    "伪造 attachment_id 被拒",
                    "佐证附件引用无效" in str(exc) or "400" in str(exc),
                    str(exc)[:120],
                )
        finally:
            await session.rollback()
            if storage_path:
                try:
                    get_storage_driver().delete(storage_path)
                except Exception as exc:  # noqa: BLE001
                    print(f"  [WARN] 清理落盘文件失败：{exc}")
            # 回滚后再确认原内容未被改动（原本没有数据行时也应回到「没有」）
            check = (
                await session.execute(
                    select(ArchiveFormData).where(ArchiveFormData.instance_id == instance_id)
                )
            ).scalar_one_or_none()
            passed &= ok(
                "回滚后内容与原件一致",
                (dict(check.content or {}) if check is not None else {}) == original,
            )

        print("\n结果：" + ("全部通过" if passed else "存在失败项"))
        return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
