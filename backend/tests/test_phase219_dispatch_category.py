# -*- coding: utf-8 -*-
"""Phase 219（用户 2026-11-19 交办）：项目下发弹窗「去掉完成形式 / 主题→档案类别 / 全称+全部」。

用户原话：「去掉完成形式，主题改为档案类别，下拉菜单中为档案分类的全称+全部，
跑通一个项目下发的完整流程验证各个过程」。

本文件钉住落地时改掉的**三处后端语义**（都是"改前必然走不通"的点）：

1. **「全部」= 不限类别**：下发时不传 `topic_id`，`category_id` 只做落档兜底，
   且**不写** `config_json.sources.category_id` —— 于是类别的来源不是 COLLEGE，
   配置阶段不该再被"学院已确定主题"挡住。
2. **类别闸门按子树判**：项目档案挂的是一级类别（S1–S9），表格挂的是叶子栏目
   （T01–T85），旧实现用 `ArchiveForm.category_id == 档案栏目` 等值反查，恒为空，
   等于把所有表格都挡掉。
3. **项目档案不许被维护项提交改成 MAINTENANCE**：项目成员的维护项挂在项目档案上，
   旧代码在提交材料时无条件 `archive.archive_type = MAINTENANCE`，会把项目档案洗成维护档案。

前两条用 `_category_locked_by_college` 的纯函数行为断言，后两条用源码契约钉住
（闸门依赖异步会话与真实栏目树，端到端已由 `scripts/_e2e_project_flow.py` 覆盖 15 项断言）。
"""
from __future__ import annotations

from pathlib import Path

from app.services import maintenance_chain_service as svc

SERVICE_SRC = Path(svc.__file__).read_text(encoding="utf-8")
SCHEMA_SRC = Path(svc.__file__).resolve().parents[1].joinpath("schemas/maintenance.py").read_text(
    encoding="utf-8"
)


class _FakeArchive:
    """只带 `config_json` 的替身：`_config_sources` 只读这一个字段。"""

    def __init__(self, sources: dict | None = None) -> None:
        self.config_json = {"sources": sources or {}}


def test_all_category_is_not_locked() -> None:
    """选「全部」→ 下发不写 category_id 来源 → 闸门不生效。"""
    assert svc._category_locked_by_college(_FakeArchive({})) is False


def test_college_chosen_category_is_locked() -> None:
    """学院明确选了类别 → 来源 COLLEGE → 教研室只能在该类别子树里选表。"""
    archive = _FakeArchive({"category_id": {"source": "COLLEGE", "by": 1}})
    assert svc._category_locked_by_college(archive) is True


def test_department_source_does_not_lock() -> None:
    """教研室自己改过的类别（DEPARTMENT）不算学院锁定。"""
    archive = _FakeArchive({"category_id": {"source": "DEPARTMENT", "by": 2}})
    assert svc._category_locked_by_college(archive) is False


def test_gate_uses_lock_and_subtree() -> None:
    """闸门必须同时满足"学院锁了类别"与"按子树取允许的表"。"""
    assert "_category_locked_by_college(archive)" in SERVICE_SRC
    assert "_allowed_form_ids_in_category(" in SERVICE_SRC
    # 旧的等值反查（恒空 → 全挡）不得复活
    assert "ArchiveForm.category_id == int(archive.category_id)" not in SERVICE_SRC
    # 报错文案跟着改名（主题 → 档案类别）
    assert "学院已确定档案类别，只能选择该类别下的表格" in SERVICE_SRC


def test_project_archive_type_not_overwritten() -> None:
    """提交维护材料时不得把 PROJECT 档案改成 MAINTENANCE。"""
    assert 'if str(getattr(archive, "archive_type", "") or "") != str(ArchiveType.PROJECT):' in (
        SERVICE_SRC
    )


def test_schema_has_topic_id() -> None:
    """`ProjectCreate` 需要 `topic_id`：它是"学院选了类别"的显式信号。"""
    assert "topic_id: int | None = Field(default=None, ge=1)" in SCHEMA_SRC


def test_dispatch_payload_shape() -> None:
    """前端载荷契约：topic_id 传类别 id、不传 category_id（由后端落档/兜底）。"""
    panel = (
        Path(svc.__file__).resolve().parents[3]
        / "frontend/src/components/CollegeProjectPanel.vue"
    ).read_text(encoding="utf-8")
    assert "topic_id: categoryId.value || undefined," in panel
    # 2026-11-19：学院不再选表 → 模式写死「两可」（省掉该字段后端会按 FORM_ONLY 处理）
    assert "archive_mode: 'FORM_AND_ATTACHMENT'," in panel
    assert "form_ids:" not in panel
    # 完成形式单选、旧主题下拉、表格下拉都不得复活
    assert 'el-radio-group v-model="mode"' not in panel
    assert "const topicOptions = computed(" not in panel
    assert 'label="表格"' not in panel
    # 负责人默认开启，且不能再用拦人式校验堵死「不选教研室 = 只建项目」
    assert "use_director: true," in panel
    assert "form.value.use_director && form.value.department_ids.length > 0" in panel
