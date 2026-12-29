"""Phase 221：81 个叶栏目的「填报类型」（文件上传 / 表格 / 自动计算）口径审查。

背景：用户在 2026-11-19 给出了完整清单（81 项），要求把类型落到档案上。类型不是每次
建档都要选的东西，而是**栏目固有属性**，所以落成 `archive_category.entry_mode`：

- `UPLOAD` 维护的老师上传 word；
- `FORM`   多人填在线表格，最后由一人审核，另配佐证材料（word）；
- `AUTO`   由其他表格汇总（T19 教师授课情况汇总）。

本文件只做**纯函数与源码契约**审查，不需要数据库：
1) 清单本身的完整性（81 项、抽样条目、分布数）；
2) 类型 → `archive_mode` 的映射，且**两个模块的口径必须一致**（历史上出过双口径漂移）；
3) 建档继承点必须存在，且不能绕过「显式传值优先」；
4) 迁移、schema、前端类型与标签都要跟上。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.category_entry_modes import (
    CATEGORY_ENTRY_MODES,
    ENTRY_MODE_LABELS,
    UPLOAD_EXTENSIONS,
    archive_mode_of,
    counts,
)
from app.services.archive_service import default_archive_mode_for_category

ROOT = Path(__file__).resolve().parents[1]


class _Category:
    """最小替身：`default_archive_mode_for_category` 只读 `entry_mode`。"""

    def __init__(self, entry_mode: str | None) -> None:
        if entry_mode is not None:
            self.entry_mode = entry_mode


# --------------------------------------------------------------------------- #
# 1) 清单本身
# --------------------------------------------------------------------------- #
def test_catalog_has_83_leaf_items() -> None:
    """叶栏目条目数：81 个原有 + 2026-12-23 T02 拆成 T02-1/T02-2（净 +1）+ T47（补录）= 83。"""
    assert len(CATEGORY_ENTRY_MODES) == 83


def test_catalog_distribution() -> None:
    """28 项文件上传（T32 / T47 已改上传）/ 54 项表格 / 1 项自动计算，其中 17 项需佐证材料。

    2026-12-23：T47「毕业生工作表现信息反馈表」改为文件上传（用户口径「表T08 …
    改为文件上传类型」）→ 清单补录 T47（UPLOAD）→ 83 项。
    """
    assert counts() == {"UPLOAD": 28, "FORM": 54, "AUTO": 1, "evidence": 17}


def test_catalog_codes_are_well_formed_and_unique() -> None:
    pattern = re.compile(r"^T\d{2}(-\d)?$")
    assert all(pattern.match(code) for code in CATEGORY_ENTRY_MODES)


def test_spot_check_known_items() -> None:
    """抽样核对用户清单，防止整表被误改。"""
    assert CATEGORY_ENTRY_MODES["T01"] == ("UPLOAD", False)  # 发展史
    # 2026-12-23：T02 拆成 T02-1 院系历届负责人 + T02-2 教研室历届负责人（前缀严格对应）
    assert CATEGORY_ENTRY_MODES["T02-1"] == ("FORM", False)  # T02-1 院系历届负责人
    assert CATEGORY_ENTRY_MODES["T02-2"] == ("FORM", False)  # T02-2 教研室历届负责人
    assert CATEGORY_ENTRY_MODES["T14-1"] == ("FORM", True)  # 教师在岗培训和进修情况 + 佐证
    assert CATEGORY_ENTRY_MODES["T19"] == ("AUTO", False)  # 教师授课情况汇总（自动计算）
    assert CATEGORY_ENTRY_MODES["T26"] == ("UPLOAD", False)  # 集体备课记录
    assert CATEGORY_ENTRY_MODES["T42"] == ("UPLOAD", True)  # 教学检查记录 + 佐证
    # 2026-12-23：T47「毕业生工作表现信息反馈表」改为文件上传（用户口径「表T08 … 改为文件上传类型」）
    assert CATEGORY_ENTRY_MODES["T47"] == ("UPLOAD", False)
    assert CATEGORY_ENTRY_MODES["T85-2"] == ("FORM", True)  # 教师处分记录 + 佐证


def test_upload_only_accepts_word() -> None:
    assert UPLOAD_EXTENSIONS == [".doc", ".docx"]


def test_labels_cover_all_modes() -> None:
    assert ENTRY_MODE_LABELS == {"UPLOAD": "文件上传", "FORM": "表格", "AUTO": "自动计算"}


# --------------------------------------------------------------------------- #
# 2) 类型 → 档案模式（两处口径必须一致）
# --------------------------------------------------------------------------- #
def test_archive_mode_mapping() -> None:
    assert archive_mode_of("UPLOAD") == "ATTACHMENT_ONLY"
    assert archive_mode_of("FORM") == "FORM_AND_ATTACHMENT"
    assert archive_mode_of("AUTO") == "FORM_AND_ATTACHMENT"


def test_service_helper_agrees_with_catalog_helper() -> None:
    """`archive_service.default_archive_mode_for_category` 与清单脚本必须同口径。

    两处各写一份是为了避免 `app.core` 反向依赖 `app.services`；这条断言把漂移钉死。
    """
    for mode in ("UPLOAD", "FORM", "AUTO"):
        assert default_archive_mode_for_category(_Category(mode)) == archive_mode_of(mode)


def test_unknown_or_missing_mode_falls_back_to_two_way() -> None:
    """取不到类型（老数据 / 空值）时退回两可，绝不能误判成「只能传附件」。"""
    assert default_archive_mode_for_category(_Category(None)) == "FORM_AND_ATTACHMENT"
    assert default_archive_mode_for_category(_Category("")) == "FORM_AND_ATTACHMENT"
    assert default_archive_mode_for_category(_Category("whatever")) == "FORM_AND_ATTACHMENT"


# --------------------------------------------------------------------------- #
# 3) 建档继承点
# --------------------------------------------------------------------------- #
def test_create_archive_inherits_category_mode() -> None:
    service = (ROOT / "app/services/archive_service.py").read_text(encoding="utf-8")
    # 显式传值优先：`requested_mode` 分支必须排在继承分支前面
    explicit = service.index("if requested_mode:\n            archive.archive_mode = requested_mode")
    inherit = service.index("elif category is not None and form_id is None:")
    assert explicit < inherit
    assert "archive.archive_mode = default_archive_mode_for_category(category)" in service
    # 带了表格就不继承（在线填表通道以表为准）
    assert "form_id is None" in service[inherit : inherit + 120]


# --------------------------------------------------------------------------- #
# 4) 迁移 / schema / 前端
# --------------------------------------------------------------------------- #
def test_migration_adds_columns_with_safe_defaults() -> None:
    migration = (ROOT / "migrations/versions/0067_category_entry_mode.py").read_text(encoding="utf-8")
    assert 'revision = "0067_category_entry_mode"' in migration
    assert 'down_revision = "0066_archive_assign_status"' in migration
    # 默认 FORM：存量 244 份档案的行为不能因迁移而改变
    assert "server_default=sa.text(\"'FORM'\")" in migration
    assert "ck_category_entry_mode" in migration


def test_schema_exposes_entry_mode() -> None:
    schema = (ROOT / "app/schemas/categories.py").read_text(encoding="utf-8")
    assert 'EntryMode = Literal["UPLOAD", "FORM", "AUTO"]' in schema
    for anchor in ("CategoryCreate", "CategoryUpdate", "CategoryRead", "CategoryTreeNode"):
        block = schema.split(f"class {anchor}(BaseModel):", 1)[1].split("\nclass ", 1)[0]
        assert "entry_mode" in block, f"{anchor} 没暴露 entry_mode"
        assert "needs_evidence" in block, f"{anchor} 没暴露 needs_evidence"


def test_apply_script_is_idempotent_by_construction() -> None:
    """脚本只写「与目标不同」的字段，并且默认 dry-run —— 重复跑不会翻车。"""
    script = (ROOT / "scripts/apply_category_entry_modes.py").read_text(encoding="utf-8")
    assert 'parser.add_argument("--apply"' in script
    assert 'if str(category.entry_mode or "") != mode:' in script
    assert "func.coalesce(Archive.archive_mode, \"\") != target_mode" in script
    # 只给 UPLOAD 类动白名单，其余栏目不能覆盖管理员手工收窄过的设置
    assert 'if mode == "UPLOAD":' in script


def test_frontend_shows_type_tags() -> None:
    view = (ROOT.parent / "frontend/src/views/ConfigCenterView.vue").read_text(encoding="utf-8")
    assert "ENTRY_MODE_LABELS" in view
    assert "entryModeTagType" in view
    assert "需佐证材料" in view
    assert "尚未配置在线表格" in view

    api = (ROOT.parent / "frontend/src/api/business.ts").read_text(encoding="utf-8")
    assert "entry_mode?: EntryMode" in api
    assert "export type EntryMode = 'UPLOAD' | 'FORM' | 'AUTO'" in api
