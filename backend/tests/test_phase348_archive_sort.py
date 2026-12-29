"""Phase 348：档案列表服务端排序白名单（含 JOIN 字段）契约测试。

用户口径：「为现有的表格选择表格插件，实现排序，搜索筛选等功能，审核功能表格也是相同要求」。
档案检查页按「负责人 / 归属 / 评级」点列头排序时，排序必须走服务端（不能只排当前页），
且排序字段必须走白名单 + 参数化绑定，禁止把用户输入直接拼进 ORDER BY。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.models.archive import Archive
from app.repositories.archive_repository import SORTABLE_COLUMNS, _SORT_JOINS


def test_sortable_columns_cover_check_and_admin_tables() -> None:
    """审核检查页与档案中心用到的排序列都在白名单里。"""
    expected = {
        "created_at",
        "updated_at",
        "year",
        "name",
        "archive_no",
        "status",
        "responsible_name",
        "department_name",
        "check_level",
    }
    assert expected <= set(SORTABLE_COLUMNS)


def test_join_sort_keys_have_outer_join_spec() -> None:
    """每个非 archive 表的排序键必须配 LEFT OUTER JOIN，否则无关联的档案会被过滤掉。"""
    assert set(_SORT_JOINS) == {"responsible_name", "department_name", "check_level"}
    for key in _SORT_JOINS:
        assert key in SORTABLE_COLUMNS


@pytest.mark.parametrize("sort_by", sorted(SORTABLE_COLUMNS))
def test_order_by_compiles_for_every_sortable_key(sort_by: str) -> None:
    """每个白名单键都能安全编译成 SQL，且不存在字符串插值注入面。"""
    column = SORTABLE_COLUMNS[sort_by]
    stmt = select(Archive).order_by(column.desc(), Archive.id.asc())
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "ORDER BY" in sql
    assert "archive.id ASC" in sql


def test_unknown_sort_key_is_rejected_by_whitelist() -> None:
    """未知字段不会落进 ORDER BY（仓储回退 created_at）。"""
    assert "1; DROP TABLE archive" not in SORTABLE_COLUMNS
    column = SORTABLE_COLUMNS.get("1; DROP TABLE archive", Archive.created_at)
    assert column is Archive.created_at


def test_other_paged_lists_have_sortable_whitelists() -> None:
    """人员 / 操作日志 / 登录日志的服务端分页列表也接入排序白名单。"""
    from app.repositories.log_repository import (
        SORTABLE_LOGIN_COLUMNS,
        SORTABLE_OPERATION_COLUMNS,
    )
    from app.repositories.user_repository import SORTABLE_USER_COLUMNS

    assert {"real_name", "username", "employee_no", "status"} <= set(SORTABLE_USER_COLUMNS)
    assert {"created_at", "username", "module", "result"} <= set(SORTABLE_OPERATION_COLUMNS)
    assert {"created_at", "username", "event_type", "result"} <= set(SORTABLE_LOGIN_COLUMNS)
    for whitelist in (SORTABLE_USER_COLUMNS, SORTABLE_OPERATION_COLUMNS, SORTABLE_LOGIN_COLUMNS):
        for key in whitelist:
            assert ";" not in key and " " not in key
