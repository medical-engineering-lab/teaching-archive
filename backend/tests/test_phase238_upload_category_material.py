"""Phase 238（2026-11-20 用户反馈）：**文件上传类栏目发布时也要建一条材料**。

用户原话（贴了两张图：左「当期档案」有 T42，右「我维护的档案」没有）：

> 当期档案中有 T42 教学检查记录，我的维护档案中没有 T42 教学检查记录

根因链条：

1. `create_archive` 只在 `form_id` 非空时建 `maintenance_item`；
2. `entry_mode='UPLOAD'` 的栏目建档即 `archive_mode=ATTACHMENT_ONLY` + `form_id=None`
   → 该档案下**零材料**；
3. 「我维护的档案」不是按档案出的，是按**材料行**出的
   （`list_member_project_materials` 要求 `maintenance_item` 存在）；
4. ⇒ 这批上传类条目在老师那儿既看不见、也没上传入口，只能从「当期档案」
   （只读的进展视图）里看到名字。

实测范围（2026-11-20）：`(entry_mode, 有材料) -> {('UPLOAD', False): 129, ('FORM', True): 261, ('AUTO', True): 5}`。

本文件钉住两件事：

- **机制**：`annual_task_service` 发布时 `form_id is None` 必须补一条无表材料，
  且归属 = 该组织负责人、标题 = 档案名（否则前端卡片显示「上传文件」而不是「T42 …」）；
- **存量**：回填脚本存在、默认 dry-run、幂等（`not exists`），操作人可追溯。

真实库上的端到端见 `scripts/_e2e_upload_material.py`（只读 7 步 / 18 断言）与
`backend/scripts/backfill_upload_archive_materials.py`（可复跑的存量回填）。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


ANNUAL = _read("backend/app/services/annual_task_service.py")
ENTRY = _read("backend/app/services/archive_entry_service.py")
CHAIN = _read("backend/app/services/maintenance_chain_service.py")
BACKFILL_PATH = ROOT / "backend/scripts/backfill_upload_archive_materials.py"


def _publish_body() -> str:
    """截取发布循环里「建档 → 补材料」那一段，避免被别处的同名字符串蒙混过关。"""
    start = ANNUAL.index("row = await archive_service.create_archive(")
    # `have = len(leaf_ids & existing)` 在预览统计段也出现过一次，必须从 start 之后再找
    end = ANNUAL.index("have = len(leaf_ids & existing)", start)
    return ANNUAL[start:end]


# ---------------------------------------------------------------- 机制


def test_upload_category_creates_material_on_publish() -> None:
    """`form_id is None` 时必须补一条无表材料（Phase 238 的核心）。"""
    body = _publish_body()
    assert "if archive_row is not None and form_id is None:" in body, (
        "发布循环缺少「无表也要建材料」的分支 —— 上传类栏目又会变成零材料档案"
    )
    assert "archive_entry_service.create_material(" in body
    assert "form_id=None," in body


def test_material_owner_is_the_target_owner() -> None:
    """材料归属必须是该组织负责人，不能落到发布人身上（否则老师在「我维护」里看不到）。"""
    body = _publish_body()
    assert "user_id=int(target.owner_user_id)," in body


def test_material_title_is_the_archive_name() -> None:
    """标题要带栏目编号（`T42 教学检查记录`），前端卡片才不会退化成「上传文件」。"""
    body = _publish_body()
    assert "title=name," in body
    # name 的构造必须仍是「前缀 + 栏目编号 + 栏目名」
    assert 'name = f"{NAME_PREFIX}{category.code} {category.name}".strip()' in ANNUAL


def test_material_keeps_audit_source_tag() -> None:
    """审计里要能认出这批材料是发布时补的。"""
    body = _publish_body()
    assert '"source": "annual_task"' in body


def test_create_archive_has_a_form_branch_plus_the_phase240_else_branch() -> None:
    """`create_archive` 有 `form_id is not None:` 分支；Phase 240 又补了 `else:` 铺材料分支。

    Phase 238 当时这里钉的是「`create_archive` 本身的口径没改」—— 那是历史事实
    （只修了发布链 + 存量脚本）。**Phase 240** 删掉「+ 新增材料」入口后，建档链
    **必须**自己铺材料，否则新建的文件上传类档案无处上传（详见
    `tests/test_phase240_attachment_only_archive_material.py`）。
    """
    src = _read("backend/app/services/archive_service.py")
    assert "if form_id is not None:" in src
    assert '"source": "create_archive"' in src


# ---------------------------------------------------------------- 口径：无表材料也是材料


def test_member_materials_accept_items_without_form() -> None:
    """「我维护的档案」的成员通道**不能**按 `form_id` 过滤，无表材料同样要出。"""
    start = CHAIN.index("async def list_member_project_materials(")
    end = CHAIN.index("async def _member_material_rows(")
    body = CHAIN[start:end]
    assert "form_id" not in body, (
        "list_member_project_materials 里出现了 form_id 过滤 —— 会把上传类材料排除掉"
    )
    assert "MaintenanceItem.assignment_id.is_(None)" in body
    assert "Archive.deleted_at.is_(None)" in body


def test_synthetic_row_falls_back_to_archive_name() -> None:
    """无表材料的合成行 `theme_name` / `form_name` 均为 None，标题只能靠 `project_name`。"""
    assert "project_name=archive_names.get(archive_id)" in CHAIN


# ---------------------------------------------------------------- 存量回填


def test_backfill_script_exists_and_defaults_to_dry_run() -> None:
    assert BACKFILL_PATH.exists(), "缺少存量回填脚本"
    src = BACKFILL_PATH.read_text(encoding="utf-8")
    assert 'parser.add_argument("--apply", action="store_true"' in src
    assert "if not apply:" in src
    assert "[DRY-RUN] 未写入" in src


def test_backfill_is_idempotent() -> None:
    """已有任意材料（不论 form_id）的档案一律跳过 —— 重跑安全。"""
    src = BACKFILL_PATH.read_text(encoding="utf-8")
    assert "not exists (" in src
    assert "select 1 from maintenance_item mi where mi.archive_id = a.id" in src


def test_backfill_scopes_to_upload_project_archives() -> None:
    """只碰「项目档案 + 未归档未作废未删除 + UPLOAD 栏目」，别顺手改别的。"""
    src = BACKFILL_PATH.read_text(encoding="utf-8")
    for fragment in (
        "a.archive_type = 'PROJECT'",
        "a.deleted_at is null",
        "a.status not in ('archived', 'void')",
        "c.entry_mode = 'UPLOAD'",
    ):
        assert fragment in src, f"回填脚本缺少范围条件：{fragment}"


def test_backfill_uses_responsible_user_as_owner() -> None:
    src = BACKFILL_PATH.read_text(encoding="utf-8")
    assert 'owner_id = int(t["responsible_user_id"] or t["uploader_id"] or 0)' in src
    assert "form_id=None," in src
