"""Phase 173 数据迁移的**离线**验证（本机没有 PostgreSQL，不连库）。

做法：把 `op.get_bind()` 换成记录式假连接 —— 只断言「发了哪些 SQL、参数对不对」，
不校验数据库方言行为（那部分靠部署前的真实迁移）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.services.form_field_layout import DOC_HINT_FIELDS, V2_FIELD_SETS, V2_FORM_NOS

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "0061_field_hints_and_v2.py"
)


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0061", _MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migration = _load_migration()


class _Result:
    def __init__(self, row: tuple | None = None) -> None:
        self._row = row

    def first(self) -> tuple | None:
        return self._row

    def scalar_one(self) -> int:
        return 901


class _FakeConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.calls.append((sql, params or {}))
        if "FROM archive_form a" in sql and "version_no = :version_no" in sql:
            # 只给「v1 存在、v2 不存在」的答案
            if params and params.get("version_no") == 1:
                return _Result((11, 22, "form-templates/1/v1/template.docx"))
            return _Result(None)
        return _Result()

    def sql_of(self, fragment: str) -> list[dict[str, Any]]:
        return [params for sql, params in self.calls if fragment in sql]


@pytest.fixture()
def fake_conn(monkeypatch: pytest.MonkeyPatch) -> _FakeConn:
    conn = _FakeConn()
    monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
    return conn


def test_upgrade_patches_every_hint_field_except_v2_samples(fake_conn: _FakeConn) -> None:
    migration.upgrade()

    patched_forms = {params["form_no"] for params in fake_conn.sql_of("SET label = :label")}
    expected = {form_no for form_no in DOC_HINT_FIELDS if form_no not in V2_FORM_NOS}
    assert patched_forms == expected
    # 表 1 的新文案由 v2 承载，v1 不动
    assert "1" not in patched_forms


def test_upgrade_patch_carries_hint_binding_and_hidden_label(fake_conn: _FakeConn) -> None:
    migration.upgrade()

    patches = {params["form_no"]: params for params in fake_conn.sql_of("SET label = :label")}
    text_value = patches["22"]["patch"]
    assert '"ui_hint"' in text_value
    assert '"pdf_label_mode": "hidden"' in text_value
    assert '"mode": "replace_cell_content"' in text_value
    assert patches["22"]["label"] == "试讲制度内容"


def test_upgrade_creates_v2_for_sample_tables(fake_conn: _FakeConn) -> None:
    migration.upgrade()

    inserts = fake_conn.sql_of("INSERT INTO archive_form_version")
    assert len(inserts) == len(V2_FORM_NOS)


def test_v2_template_path_copies_v1_instead_of_new_object(fake_conn: _FakeConn) -> None:
    """v2 指向的对象必须先存在 —— 默认复制 v1 路径，避免「一渲染就 500」。"""
    migration.upgrade()

    for params in fake_conn.sql_of("INSERT INTO archive_form_version"):
        assert params["template_path"] == "form-templates/1/v1/template.docx"


def test_upgrade_inserts_every_v2_field(fake_conn: _FakeConn) -> None:
    migration.upgrade()

    field_params = fake_conn.sql_of("INSERT INTO archive_form_field")
    # 5 张表 × 每张的字段数（每次迁移都会对每张表发一遍，v2 不存在时）
    expected = sum(len(V2_FIELD_SETS[form_no]) for form_no in V2_FORM_NOS)
    assert len(field_params) == expected
    keys = {params["key"] for params in field_params}
    assert "graduation_date" in keys
    assert "recorder" in keys


def test_downgrade_only_removes_v2(fake_conn: _FakeConn) -> None:
    migration.downgrade()

    deletes = fake_conn.sql_of("DELETE FROM archive_form_version")
    assert len(deletes) == 1
    assert "version_no = 2" in " ".join(sql for sql, _ in fake_conn.calls)


def test_migration_chain_is_linked() -> None:
    assert migration.revision == "0061_field_hints_and_v2"
    assert migration.down_revision == "0060_form_layout_options"
