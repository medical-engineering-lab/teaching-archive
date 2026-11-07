"""统一响应包与错误处理测试。"""

from __future__ import annotations

import pytest
from app.core.response import build_page_params, paginated, success
from app.core.storage import resolve_object_key
from fastapi.testclient import TestClient


def test_success_envelope() -> None:
    assert success({"id": 1}) == {"code": 0, "message": "success", "data": {"id": 1}}


def test_paginated_envelope() -> None:
    body = paginated([{"id": 1}], total=100, page=1, page_size=20)
    assert body["code"] == 0
    assert body["data"]["total"] == 100
    assert body["data"]["page"] == 1
    assert body["data"]["page_size"] == 20
    assert body["data"]["items"] == [{"id": 1}]


def test_page_params_clamped() -> None:
    assert build_page_params(0, 0) == (1, 1)
    assert build_page_params(2, 5000) == (2, 100)


def test_not_found_uses_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/not-exists")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 40400
    assert body["data"] is None


def test_object_key_must_stay_in_storage_root() -> None:
    """路径穿越必须被拒绝，用户提供的路径不能进入存储解析。"""
    assert resolve_object_key("original/2026/07/uuid.docx").name == "uuid.docx"
    for illegal in ("../etc/passwd", "..\\windows\\system32", "/etc/passwd", "", "a/../../b"):
        with pytest.raises(ValueError):
            resolve_object_key(illegal)
