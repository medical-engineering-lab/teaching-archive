"""档案检查评分模型（Phase 346，2026-12-09 用户口径）。

用户原话：

> 在现有的项目基础上增加一类用户，名称为档案检查，具体的职责是审查院系和教研室档案打分，
> 并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D

```text
设计要点
--------
1. **与审核链解耦**：审核（`review_record`）决定"能不能归档"，检查（本表）回答"做得怎么样"。
   检查不改档案状态、不生成版本、不通知负责人，纯粹是质量评价台账。
2. **一份档案一条有效评分**：`uq_archive_check_score_active` 唯一索引（`deleted_at IS NULL`），
   重评走 UPDATE（记 `inspector_id` / `checked_at` 覆盖）。这样统计口径天然不会重复计数
   —— 若允许多条，就得在每条 SQL 里写 "取最新一条"，迟早漏一处。
3. **学年与归属做快照**：`archive_year` / `college_id` / `department_id` / `scope_kind`
   全部冗余存一份。理由：统计要按学年 + 按教研室分组，而这些是档案的属性，
   档案被改派 / 跨学年复用时不希望历史评分跟着漂；也让统计查询不必回表 join archive。
4. **`level` 只有四档**：A 完整规范 / B 较完整 / C 不完整 / D 无。
   Phase 347（2026-12-09 用户口径「去掉填入分数的功能」）**已删除 0-100 分数字段** ——
   等级本身就是结论，再要一个分数只会让检查员纠结"85 分算 A 还是 B"。
```
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin

#: 四档评价（顺序即严重程度，A 最好）。
CHECK_LEVELS: tuple[str, ...] = ("A", "B", "C", "D")

#: 前端与导出共用中文名。放这里是为了 **一处定义**：后端统计接口、
#: 前端标签、Excel 导出都从这里取，避免"完整规范"和"完整、规范"两种写法。
CHECK_LEVEL_LABELS: dict[str, str] = {
    "A": "完整规范",
    "B": "较完整",
    "C": "不完整",
    "D": "无",
}


class ArchiveCheckScore(Base, TimestampMixin, SoftDeleteMixin):
    """档案检查评分：一名检查员对一份档案给出的等级与意见。"""

    __tablename__ = "archive_check_score"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    inspector_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    # 等级：A 完整规范 / B 较完整 / C 不完整 / D 无
    level: Mapped[str] = mapped_column(String(1), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- 下面是统计用的快照列（见模块 docstring 第 3 点） ---
    archive_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    college_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=False
    )
    # college = 院系档案（department_id == college_id） / department = 教研室档案
    scope_kind: Mapped[str] = mapped_column(String(16), nullable=False)

    checked_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("level IN ('A','B','C','D')", name="ck_archive_check_score_level"),
        CheckConstraint(
            "scope_kind IN ('college','department')", name="ck_archive_check_score_scope"
        ),
        Index(
            "uq_archive_check_score_active",
            "archive_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_archive_check_score_year", "archive_year"),
        Index("ix_archive_check_score_dept", "college_id", "department_id", "archive_year"),
        Index("ix_archive_check_score_inspector", "inspector_id"),
    )
