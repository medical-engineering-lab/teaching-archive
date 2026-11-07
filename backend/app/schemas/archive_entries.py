"""维护档案「年度记录」与「内容版本」请求契约（Phase 64）。

设计见 docs/phase64-maintenance-archive-rework.md、docs/api.md §2.20。

口径提醒：维护档案**不走审核流程** —— `PUT` 是「直接保存」而非「提交」，
每次保存都新增一条 `archive_revision`（内容版本），可随时回退。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, Field


class ArchiveEntryCreate(BaseModel):
    """新增一份**材料**（Phase 72 §6.3：每次新建，不再取旧；不创建新 archive）。

    `year` / `term` 已退出业务 —— 留空取档案学年（前端不再要求填年份）。
    """

    year: int | None = Field(default=None, ge=2000, le=2100, description="留空取档案学年")
    term: int | None = Field(default=None, ge=0, le=3, description="留空为 0（全学年）")
    form_id: int | None = Field(default=None, ge=1, description="在线表格 id（仅附件材料可空）")
    user_id: int | None = Field(
        default=None, ge=1, description="材料负责人；留空取档案负责人"
    )
    deadline: dt.date | None = Field(default=None, description="截止日期")
    title: str | None = Field(
        default=None, max_length=200, description="材料名；留空则提交时自动生成"
    )


class ArchiveEntrySave(BaseModel):
    """**直接保存**年度记录内容（不进审核，生成新 revision）。"""

    content: dict[str, Any] | None = Field(
        default=None, description="在线表格内容；留空则快照当前实例内容"
    )
    note: str | None = Field(default=None, max_length=2000, description="本版备注")


class ArchiveEntryFinalize(BaseModel):
    """提交材料（Phase 72 起为 `/submit` 的兼容别名，可多次提交）。"""

    note: str | None = Field(default=None, max_length=2000)


class ArchiveEntrySubmit(BaseModel):
    """提交材料（Phase 72 §6.2）：落 `submit` 版本 + 生成归档 PDF，可多次提交。

    `title` 留空自动生成 `{表名}-{工号}-{yyyyMMdd-HHmm}`（前端提交弹窗应展示该预览）。
    """

    title: str | None = Field(default=None, max_length=200, description="材料名；留空自动生成")
    note: str | None = Field(default=None, max_length=2000)


class ArchiveEntryReopen(BaseModel):
    """重新开放年度记录（`finalized / locked / cancelled → draft`，仅管理员）。

    对 `cancelled` 即「撤销取消」。
    """

    reason: str | None = Field(default=None, max_length=2000)


class ArchiveEntryCancel(BaseModel):
    """作废年度记录（`draft/finalized/locked → cancelled`）。

    **只改状态**：不新增 revision（内容版本只记内容，状态流转进审计日志）、
    不删内容 / 历史版本 / 附件，也不删 archive。负责人只能作废 `draft`，
    管理员可作废 `finalized/locked`（见 docs/phase64-maintenance-archive-rework.md §9.1）。
    """

    reason: str | None = Field(default=None, max_length=2000, description="作废原因（写入审计日志）")


class ArchiveEntryUpdateTitle(BaseModel):
    """**修改信息**（Phase 73 §3.2）：只改材料名，不生成 revision、不出 PDF。

    `entry_no` 提交时已生成、不回改（Phase 72 §6.6）。
    """

    title: str = Field(min_length=1, max_length=200, description="材料名")


class ArchiveEntryEnsure(BaseModel):
    """**幂等补建**年度记录（打开维护档案详情时调用，字段全部可选）。

    取或建 `(archive_id, year, term)` 的年度记录，并补 `form_instance` 与初始 revision；
    重复调用不产生重复数据。留空时 `year` 取档案学年、`term=0`（全学年）。
    """

    year: int | None = Field(default=None, ge=2000, le=2100, description="留空取档案学年")
    term: int | None = Field(default=None, ge=0, le=3, description="留空为 0（全学年）")


__all__ = [
    "ArchiveEntryCancel",
    "ArchiveEntryCreate",
    "ArchiveEntryEnsure",
    "ArchiveEntryFinalize",
    "ArchiveEntryReopen",
    "ArchiveEntrySave",
    "ArchiveEntrySubmit",
    "ArchiveEntryUpdateTitle",
]
