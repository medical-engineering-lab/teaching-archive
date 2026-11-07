"""预览与打印测试（Phase 11）。

- 票据原语：签发/校验/过期/跨文件/跨动作/篡改/TTL 钳制。
- Range 解析：206 区间与 416 不可满足。
- 端点契约：权限、CSRF、匿名访问内容被拒。
- 集成（需 PostgreSQL）：图片档案签发预览票据 → 票据访问内容（200/206）→ 打印审计 →
  档案删除后票据立即失效 → 批量 ZIP 逐条鉴权。
"""

from __future__ import annotations

import datetime as dt
import io
import socket
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.core.tickets import (
    TICKET_ACTION_PREVIEW,
    TICKET_ACTION_PRINT,
    issue_ticket,
    ttl_from_config,
    verify_ticket,
)
from app.models.enums import DataScope
from app.services import preview_service
from fastapi.testclient import TestClient

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(ALL_PERMISSION_CODES),
    data_scope=DataScope.ALL,
    is_super=True,
)
_VIEWER = Principal(
    user_id=9,
    username="viewer",
    real_name="只读",
    college_id=10,
    department_id=20,
    roles=(),
    permissions=frozenset({"archive:view", "archive:preview"}),
    data_scope=DataScope.SELF,
)
_NO_PERM = Principal(
    user_id=8,
    username="nop",
    real_name="无权限",
    college_id=10,
    department_id=20,
    roles=(),
    permissions=frozenset({"archive:view"}),
    data_scope=DataScope.SELF,
)


# --------------------------------------------------------------------------- #
# 票据原语
# --------------------------------------------------------------------------- #
def test_ticket_roundtrip() -> None:
    token, payload = issue_ticket(
        file_id=11,
        archive_id=22,
        version_id=33,
        user_id=44,
        action=TICKET_ACTION_PREVIEW,
        ttl_seconds=120,
    )
    assert token.count(".") == 1
    verified = verify_ticket(token, file_id=11, action=TICKET_ACTION_PREVIEW)
    assert verified == payload
    assert verified.archive_id == 22 and verified.version_id == 33
    assert verified.nonce


def test_ticket_rejects_expired() -> None:
    token, _ = issue_ticket(
        file_id=1,
        archive_id=1,
        version_id=1,
        user_id=1,
        action=TICKET_ACTION_PREVIEW,
        ttl_seconds=60,
        now=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
    )
    at_expiry = dt.datetime(2026, 1, 1, 0, 2, 1, tzinfo=dt.UTC)
    with pytest.raises(BusinessError) as exc:
        verify_ticket(token, file_id=1, action=TICKET_ACTION_PREVIEW, now=at_expiry)
    assert exc.value.code == int(ErrorCode.PREVIEW_TICKET_INVALID_OR_EXPIRED)


def test_ticket_rejects_cross_file_and_action() -> None:
    token, _ = issue_ticket(
        file_id=11,
        archive_id=1,
        version_id=1,
        user_id=1,
        action=TICKET_ACTION_PREVIEW,
        ttl_seconds=60,
    )
    with pytest.raises(BusinessError):
        verify_ticket(token, file_id=12, action=TICKET_ACTION_PREVIEW)
    with pytest.raises(BusinessError):
        verify_ticket(token, file_id=11, action=TICKET_ACTION_PRINT)
    # action=None（内容接口）接受任意已知动作
    assert verify_ticket(token, file_id=11, action=None).action == TICKET_ACTION_PREVIEW


def test_ticket_rejects_tampering() -> None:
    token, _ = issue_ticket(
        file_id=11,
        archive_id=1,
        version_id=1,
        user_id=1,
        action=TICKET_ACTION_PREVIEW,
        ttl_seconds=60,
    )
    body, _, signature = token.partition(".")
    # 篡改载荷
    with pytest.raises(BusinessError):
        verify_ticket(f"{body[:-2]}AA.{signature}", file_id=11, action=TICKET_ACTION_PREVIEW)
    # 篡改签名
    with pytest.raises(BusinessError):
        verify_ticket(f"{body}.{signature[:-2]}AA", file_id=11, action=TICKET_ACTION_PREVIEW)
    # 无效格式
    with pytest.raises(BusinessError):
        verify_ticket("garbage", file_id=11, action=TICKET_ACTION_PREVIEW)


def test_ticket_rejects_unknown_action() -> None:
    with pytest.raises(BusinessError):
        issue_ticket(
            file_id=1,
            archive_id=1,
            version_id=1,
            user_id=1,
            action="download",
            ttl_seconds=60,
        )


def test_ttl_clamped() -> None:
    assert ttl_from_config(None) == 120
    assert ttl_from_config(10) == 30
    assert ttl_from_config(9999) == 300
    assert ttl_from_config("bad") == 120


# --------------------------------------------------------------------------- #
# Range 解析
# --------------------------------------------------------------------------- #
def test_parse_range_rules() -> None:
    parse = preview_service.parse_range
    assert parse(None, 1000) is None

    first = parse("bytes=0-499", 1000)
    assert first == preview_service.RangeSpec(start=0, end=499)
    # 开放终点
    assert parse("bytes=500-", 1000) == preview_service.RangeSpec(start=500, end=999)
    # 后缀区间
    assert parse("bytes=-100", 1000) == preview_service.RangeSpec(start=900, end=999)
    # 终点越界钳制
    assert parse("bytes=500-2000", 1000) == preview_service.RangeSpec(start=500, end=999)

    for header in ("bytes=1000-", "bytes=-0", "bytes=900-100", "bytes=0-100,200-300", "chunks=0-1"):
        assert parse(header, 1000) is preview_service.RANGE_INVALID, header


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_as(client: TestClient):
    from app.main import app

    def _as(principal: Principal) -> TestClient:
        app.dependency_overrides[get_current_principal] = lambda: principal
        client.cookies.set("tams_csrf", "csrf-abc")
        return client

    yield _as
    app.dependency_overrides.clear()
    client.cookies.clear()


def test_preview_ticket_requires_permission(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.post("/api/v1/archives/1/preview-ticket", headers=CSRF_HEADERS)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_print_requires_permission(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.post("/api/v1/archives/1/print", headers=CSRF_HEADERS)
    assert resp.status_code == 403


def test_batch_download_requires_permission(client_as, monkeypatch) -> None:
    async def _fake_batch(session, *, principal, archive_ids):  # noqa: ANN001, ANN202
        return b"PK", {"included": 1, "skipped": 0, "file_name": "archives.zip", "total_size": 2}

    monkeypatch.setattr(preview_service, "build_batch_zip", _fake_batch)
    c = client_as(_VIEWER)
    resp = c.post(
        "/api/v1/archives/batch-download", json={"archive_ids": [1]}, headers=CSRF_HEADERS
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_batch_download_requires_csrf(client_as) -> None:
    c = client_as(_SUPER)
    c.cookies.clear()
    resp = c.post(
        "/api/v1/archives/batch-download",
        json={"archive_ids": [1]},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


def test_content_anonymous_without_ticket_rejected(client_as) -> None:
    c = client_as(_SUPER)
    c.cookies.clear()
    app_headers = {}
    resp = c.get("/api/v1/files/1/content", headers=app_headers)
    assert resp.status_code == 401


def test_content_with_ticket_bypasses_auth(client_as, monkeypatch) -> None:
    """票据路径无需登录：monkeypatch 掉会话访问，直接断言响应头。"""

    class _FakeRecord:  # 最小文件记录
        id = 11
        file_kind = "pdf"
        file_type = "pdf"
        mime_type = "application/pdf"
        file_size = 10
        md5 = "0" * 32
        original_name = "a.pdf"
        storage_path = "pdf/2026/09/x.pdf"
        deleted_at = None
        metadata_json = None

    class _FakeArchive:
        deleted_at = None

    async def _fake_get_file(session, file_id, **kwargs):  # noqa: ANN001, ANN202
        return _FakeRecord()

    async def _fake_archive_id(session, file_id):  # noqa: ANN001, ANN202
        return 1

    async def _fake_get_archive(session, archive_id, **kwargs):  # noqa: ANN001, ANN202
        return _FakeArchive()

    from app.services import archive_service as archive_service_module

    monkeypatch.setattr(preview_service.archive_file_repository, "get_file", _fake_get_file)
    monkeypatch.setattr(
        preview_service.archive_file_repository, "archive_id_for_file", _fake_archive_id
    )
    monkeypatch.setattr(archive_service_module, "_get_archive", _fake_get_archive)
    monkeypatch.setattr(
        preview_service,
        "_iter_partial",
        lambda key, offset, length: iter([b"0123456789"[offset : offset + length]]),
    )

    token, _ = issue_ticket(
        file_id=11,
        archive_id=1,
        version_id=1,
        user_id=1,
        action=TICKET_ACTION_PREVIEW,
        ttl_seconds=60,
    )
    c = client_as(_SUPER)
    c.cookies.clear()
    resp = c.get("/api/v1/files/11/content", params={"ticket": token})
    assert resp.status_code == 200
    assert resp.headers["content-disposition"].startswith("inline")
    assert resp.headers["etag"] == f'"{_FakeRecord.md5}"'
    assert resp.content == b"0123456789"

    ranged = c.get(
        "/api/v1/files/11/content", params={"ticket": token}, headers={"Range": "bytes=2-5"}
    )
    assert ranged.status_code == 206
    assert ranged.headers["content-range"] == "bytes 2-5/10"
    assert ranged.content == b"2345"

    bad = c.get(
        "/api/v1/files/11/content", params={"ticket": token}, headers={"Range": "bytes=99-"}
    )
    assert bad.status_code == 416


# --------------------------------------------------------------------------- #
# 集成：需 PostgreSQL
# --------------------------------------------------------------------------- #
def _db_available() -> bool:
    from app.core.config import get_settings

    try:
        parsed = urlparse(get_settings().DATABASE_URL)
        with socket.create_connection(
            (parsed.hostname or "127.0.0.1", parsed.port or 5432), timeout=0.4
        ):
            return True
    except OSError:
        return False


def _create_all(sync_session) -> None:  # noqa: ANN001
    from app.models.base import Base

    bind = sync_session.bind
    assert bind is not None
    Base.metadata.create_all(bind)


def _png_bytes(color: str = "green") -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(buffer, format="PNG")
    return buffer.getvalue()


class _FakeUpload:
    def __init__(self, filename: str, content: bytes) -> None:
        self.filename = filename
        self._data = content
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:  # noqa: ARG002
        chunk = self._data[self._offset : self._offset + 16]
        self._offset += len(chunk)
        return chunk


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行预览集成测试")
@pytest.mark.asyncio
async def test_preview_print_integration(tmp_path) -> None:
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.models.academic_year import AcademicYear
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.user import User
    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service, preview_service
    from sqlalchemy import text

    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        await session.commit()
    async with factory() as session:
        await session.run_sync(_create_all)
        await session.commit()

    async with factory() as session:
        college = Department(parent_id=None, type="COLLEGE", name="计算机学院", code="C1")
        session.add(college)
        await session.flush()
        room = Department(parent_id=college.id, type="ROOM", name="软件教研室", code="R1")
        session.add(room)
        await session.flush()
        teacher = User(
            username="t1",
            password_hash="x",
            employee_no="E1",
            real_name="师一",
            status=1,
            college_id=college.id,
            department_id=room.id,
        )
        category = ArchiveCategory(name="教学大纲", code="CAT", level=1, status=1)
        year = AcademicYear(start_year=2026, label="2026-2027", is_current=True)
        session.add_all([teacher, category, year])
        await session.commit()
        college_id, room_id = college.id, room.id
        teacher_id = teacher.id
        category_id, year_start = category.id, year.start_year

    payload = ArchiveCreate(
        name="图片档案",
        archive_no="DB2026-PNG",
        category_id=category_id,
        college_id=college_id,
        department_id=room_id,
        year=year_start,
        responsible_user_id=teacher_id,
    )
    async with factory() as session:
        created = await archive_service.create_archive(
            session,
            principal=_SUPER,
            payload=payload,
            file=_FakeUpload("photo.png", _png_bytes()),
            meta={},
        )
        await session.commit()
        archive_id = created.archive_id
        file_id = created.file_id

    # 预览票据（图片直接可预览）
    async with factory() as session:
        ticket_data = await preview_service.issue_preview_ticket(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()
    assert ticket_data["pending"] is False
    assert ticket_data["file_type"] == "png"
    token = ticket_data["ticket"]

    # 票据访问内容：整文件与 Range
    async with factory() as session:
        full = await preview_service.stream_content(
            session, file_id=file_id, ticket=token, principal=None, range_header=None
        )
        assert full.status_code == 200
        partial = await preview_service.stream_content(
            session, file_id=file_id, ticket=token, principal=None, range_header="bytes=0-9"
        )
        assert partial.status_code == 206
        unsatisfiable = await preview_service.stream_content(
            session, file_id=file_id, ticket=token, principal=None, range_header="bytes=999-"
        )
        assert unsatisfiable.status_code == 416

    # 打印审计
    async with factory() as session:
        print_data = await preview_service.issue_print_ticket(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()
    assert print_data["logged"] is True
    assert print_data["ticket"]

    # 档案删除后票据立即失效
    async with factory() as session:
        await archive_service.delete_archive(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()
    async with factory() as session:
        with pytest.raises(BusinessError):
            await preview_service.stream_content(
                session, file_id=file_id, ticket=token, principal=None, range_header=None
            )

    # 批量 ZIP 逐条鉴权：恢复档案后再测
    async with factory() as session:
        await archive_service.restore_archive(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()

    other_principal = Principal(
        user_id=999,
        username="t2",
        real_name="师二",
        college_id=college_id,
        department_id=room_id,
        roles=("TEACHER",),
        permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
        data_scope=DataScope.SELF,
    )
    async with factory() as session:
        content, summary = await preview_service.build_batch_zip(
            session, principal=other_principal, archive_ids=[archive_id]
        )
        assert summary["included"] == 0
        assert summary["skipped"] == 1

    async with factory() as session:
        content, summary = await preview_service.build_batch_zip(
            session, principal=_SUPER, archive_ids=[archive_id]
        )
        assert summary["included"] == 1
        assert content[:2] == b"PK"

    await dispose_engine()
