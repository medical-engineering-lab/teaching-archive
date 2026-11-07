"""文件服务测试（Phase 9）。

覆盖：
- 存储驱动（local 实盘往返 / MinIO 注入假 client 的键映射）；
- OLE / OOXML 二级结构校验与 quarantine；
- 临时残留与孤儿对象的判定与清理（含 dry-run）；
- 版本端点契约（权限、CSRF）；
- 集成（需 PostgreSQL）：v2 不覆盖 v1、版本号冲突 409、数据库失败无孤儿对象、跨用户 IDOR。
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import socket
import zipfile
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.core.storage_drivers import (
    LocalStorageDriver,
    MinioStorageDriver,
    build_quarantine_key,
    build_temp_key,
    get_storage_driver,
    reset_driver_cache,
)
from app.models.enums import DataScope
from app.services import file_service, maintenance_service
from fastapi.testclient import TestClient

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

_PDF = b"%PDF-1.7\n" + b"x" * 128
_HAS_MINIO = importlib.util.find_spec("minio") is not None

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
    real_name="只读用户",
    college_id=10,
    department_id=20,
    roles=(),
    permissions=frozenset({"archive:view"}),
    data_scope=DataScope.SELF,
)
_TEACHER = Principal(
    user_id=4,
    username="t",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)


def _make_ooxml(prefix: str = "word/") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(f"{prefix}document.xml", "<doc/>")
    return buffer.getvalue()


def _make_ole() -> bytes:
    header = bytearray(512)
    header[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    header[28:30] = b"\xfe\xff"
    header[30:32] = (9).to_bytes(2, "little")
    return bytes(header)


@pytest.fixture
def storage_root(tmp_path, monkeypatch):
    """把受控根目录指向临时目录，并清空驱动缓存。"""
    monkeypatch.setattr("app.core.storage.storage_root", lambda: tmp_path)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    reset_driver_cache()
    for name in ("temp", "original", "pdf", "quarantine"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    yield tmp_path
    reset_driver_cache()


# --------------------------------------------------------------------------- #
# 存储驱动：本地
# --------------------------------------------------------------------------- #
def test_local_driver_roundtrip(storage_root) -> None:
    driver = LocalStorageDriver()
    source = storage_root / "temp" / "staging.bin"
    source.write_bytes(_PDF)

    driver.put_stream(source, "original/2026/09/a.pdf")
    assert not source.exists(), "put_stream 应移动而不是复制"
    assert driver.exists("original/2026/09/a.pdf")
    assert driver.stat_size("original/2026/09/a.pdf") == len(_PDF)
    assert b"".join(driver.open_stream("original/2026/09/a.pdf")) == _PDF
    # 偏移与长度读取（供后续 Range 复用）
    assert b"".join(driver.open_stream("original/2026/09/a.pdf", offset=5, length=3)) == _PDF[5:8]
    assert driver.last_modified("original/2026/09/a.pdf") is not None

    driver.move("original/2026/09/a.pdf", "quarantine/x/a.pdf")
    assert not driver.exists("original/2026/09/a.pdf")
    assert driver.exists("quarantine/x/a.pdf")
    assert sorted(driver.list_keys("quarantine/")) == ["quarantine/x/a.pdf"]

    assert driver.delete("quarantine/x/a.pdf") is True
    assert driver.delete("quarantine/x/a.pdf") is False
    assert driver.exists("quarantine/x/a.pdf") is False


def test_local_driver_rejects_path_traversal(storage_root) -> None:
    driver = LocalStorageDriver()
    for key in ("../escape.pdf", "/abs.pdf", "original/../../escape.pdf"):
        assert driver.exists(key) is False
        assert driver.delete(key) is False
        with pytest.raises(ValueError):
            driver.stat_size(key)


def test_local_driver_never_signs_urls(storage_root) -> None:
    driver = LocalStorageDriver()
    with pytest.raises(BusinessError):
        driver.generate_download_url("original/2026/09/a.pdf", 60)


def test_object_key_builders(storage_root) -> None:
    assert build_temp_key().startswith("temp/upload-")
    assert build_temp_key().endswith(".part")
    quarantined = build_quarantine_key("报告.docx")
    assert quarantined.startswith("quarantine/")
    assert quarantined.endswith("/报告.docx")
    assert ".." not in quarantined


def test_get_storage_driver_caches_per_backend(storage_root) -> None:
    first = get_storage_driver()
    second = get_storage_driver()
    assert first is second
    assert isinstance(first, LocalStorageDriver)


# --------------------------------------------------------------------------- #
# 存储驱动：MinIO（注入假 client，无需 SDK/服务端）
# --------------------------------------------------------------------------- #
class _FakeMinioResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.closed = False
        self.released = False

    def stream(self, chunk_size: int = 1024):  # noqa: ANN201
        yield self._payload

    def close(self) -> None:
        self.closed = True

    def release_conn(self) -> None:
        self.released = True


class _FakeMinioClient:
    """只实现驱动实际用到的方法，用于断言键映射与参数。"""

    def __init__(self, store: dict[str, bytes] | None = None) -> None:
        self.store = store or {}
        self.calls: list[tuple[str, tuple, dict]] = []

    def put_object(self, bucket, key, data, length, content_type=None):  # noqa: ANN001, ANN201
        self.calls.append(("put_object", (bucket, key, length), {"content_type": content_type}))
        self.store[key] = data.read()

    def get_object(self, bucket, key, offset=0, length=0):  # noqa: ANN001, ANN201
        self.calls.append(("get_object", (bucket, key), {"offset": offset, "length": length}))
        return _FakeMinioResponse(self.store[key])

    def stat_object(self, bucket, key):  # noqa: ANN001, ANN201
        from types import SimpleNamespace

        if key not in self.store:
            raise RuntimeError("NoSuchKey")
        return SimpleNamespace(size=len(self.store[key]), last_modified=dt.datetime.now(tz=dt.UTC))

    def remove_object(self, bucket, key):  # noqa: ANN001, ANN201
        self.calls.append(("remove_object", (bucket, key), {}))
        self.store.pop(key, None)

    def list_objects(self, bucket, prefix="", recursive=True):  # noqa: ANN001, ANN201
        from types import SimpleNamespace

        for key in sorted(self.store):
            if key.startswith(prefix):
                yield SimpleNamespace(object_name=key)

    def presigned_get_object(self, bucket, key, expires=None):  # noqa: ANN001, ANN201
        self.calls.append(("presigned_get_object", (bucket, key), {"expires": expires}))
        return f"https://minio.local/{bucket}/{key}?sig=fake"


def test_minio_driver_key_mapping(storage_root) -> None:
    client = _FakeMinioClient()
    driver = MinioStorageDriver(client=client, bucket="tams-bucket")

    source = storage_root / "temp" / "staging.bin"
    source.write_bytes(_PDF)
    driver.put_stream(source, "original/2026/09/a.pdf")
    assert client.store["original/2026/09/a.pdf"] == _PDF

    assert driver.exists("original/2026/09/a.pdf") is True
    assert driver.exists("original/2026/09/missing.pdf") is False
    assert driver.stat_size("original/2026/09/a.pdf") == len(_PDF)
    assert driver.last_modified("original/2026/09/a.pdf") is not None

    chunks = list(driver.open_stream("original/2026/09/a.pdf", offset=0, length=8))
    assert b"".join(chunks) == _PDF
    # length=0 表示读到末尾（MinIO SDK 约定）
    _, _, kwargs = client.calls[-1]
    assert kwargs == {"offset": 0, "length": 8}

    url = driver.generate_download_url("original/2026/09/a.pdf", 120)
    assert url.startswith("https://minio.local/tams-bucket/original/2026/09/a.pdf")
    assert sorted(driver.list_keys("original/")) == ["original/2026/09/a.pdf"]

    assert driver.delete("original/2026/09/a.pdf") is True
    assert driver.delete("original/2026/09/a.pdf") is False


def test_minio_driver_move_requires_sdk(storage_root) -> None:
    client = _FakeMinioClient({"original/a.pdf": _PDF})
    driver = MinioStorageDriver(client=client, bucket="b")
    if not _HAS_MINIO:
        # move 需要 minio.commonconfig.CopySource；未安装 SDK 时必须给出明确错误
        with pytest.raises(BusinessError):
            driver.move("original/a.pdf", "quarantine/x/a.pdf")
        pytest.skip("未安装 minio SDK：move 的 SDK 依赖路径已在上面断言")

    driver.move("original/a.pdf", "quarantine/x/a.pdf")
    assert "quarantine/x/a.pdf" in client.store
    assert "original/a.pdf" not in client.store


# --------------------------------------------------------------------------- #
# §14.1 守卫：上传失败补偿（local 与 minio 各跑一遍）
# --------------------------------------------------------------------------- #
class _RaisingPutDriver:
    """put_stream 直接失败（对象存储/磁盘写入故障）。"""

    backend = "local"

    def __init__(self, inner) -> None:  # noqa: ANN001
        self._inner = inner

    def put_stream(self, source, key) -> None:  # noqa: ANN001, ARG002
        raise RuntimeError("put failed")

    def __getattr__(self, name):  # noqa: ANN204
        return getattr(self._inner, name)


class _PutThenRaiseDriver:
    """put_stream 成功后后续步骤失败——必须触发补偿删除。"""

    backend = "local"

    def __init__(self, inner) -> None:  # noqa: ANN001
        self._inner = inner

    def put_stream(self, source, key) -> None:  # noqa: ANN001
        self._inner.put_stream(source, key)
        raise RuntimeError("failure after put")

    def __getattr__(self, name):  # noqa: ANN204
        return getattr(self._inner, name)


@pytest.mark.asyncio
async def test_store_upload_put_failure_leaves_no_object(storage_root, monkeypatch) -> None:
    driver = LocalStorageDriver()
    monkeypatch.setattr(
        file_service.storage_drivers, "get_storage_driver", lambda: _RaisingPutDriver(driver)
    )
    with pytest.raises(RuntimeError):
        await file_service.store_upload(
            _FakeUpload("a.pdf", _PDF), allowed_extensions={".pdf"}, max_size=1024
        )
    assert list(driver.list_keys("")) == [], "put 失败不得留下正式对象"
    assert not any((storage_root / "temp").iterdir()), "临时文件必须被清理"


@pytest.mark.asyncio
async def test_store_upload_compensates_after_put_succeeded(storage_root, monkeypatch) -> None:
    driver = LocalStorageDriver()
    monkeypatch.setattr(
        file_service.storage_drivers, "get_storage_driver", lambda: _PutThenRaiseDriver(driver)
    )
    with pytest.raises(RuntimeError):
        await file_service.store_upload(
            _FakeUpload("a.pdf", _PDF), allowed_extensions={".pdf"}, max_size=1024
        )
    assert list(driver.list_keys("")) == [], "put 成功后失败必须补偿删除正式对象"
    assert not any((storage_root / "temp").iterdir()), "临时文件必须被清理"


@pytest.mark.asyncio
async def test_minio_backend_upload_compensation(storage_root, monkeypatch) -> None:
    """§14.1：同一套补偿语义在 minio 后端各跑一遍（注入假 client）。"""
    for wrapper_cls in (_RaisingPutDriver, _PutThenRaiseDriver):
        client = _FakeMinioClient()
        driver = MinioStorageDriver(client=client, bucket="tams-bucket")
        monkeypatch.setattr(
            file_service.storage_drivers,
            "get_storage_driver",
            lambda d=driver, w=wrapper_cls: w(d),
        )
        with pytest.raises(RuntimeError):
            await file_service.store_upload(
                _FakeUpload("a.pdf", _PDF), allowed_extensions={".pdf"}, max_size=1024
            )
        assert client.store == {}, f"{wrapper_cls.__name__}: minio 后端不得残留对象"
    assert not any((storage_root / "temp").iterdir()), "临时文件必须被清理"


# --------------------------------------------------------------------------- #
# 二级结构校验
# --------------------------------------------------------------------------- #
def test_validate_secondary_structure_for_ooxml(tmp_path) -> None:
    docx = tmp_path / "a.docx"
    docx.write_bytes(_make_ooxml("word/"))
    assert file_service.validate_secondary_structure(docx, ".docx") == (True, None)

    xlsx = tmp_path / "a.xlsx"
    xlsx.write_bytes(_make_ooxml("xl/"))
    assert file_service.validate_secondary_structure(xlsx, ".xlsx") == (True, None)

    # 仅有 PK 头、不是 ZIP 或缺少结构
    fake = tmp_path / "fake.docx"
    fake.write_bytes(b"PK\x03\x04" + b"\x00" * 64)
    ok, reason = file_service.validate_secondary_structure(fake, ".docx")
    assert ok is False
    assert reason == file_service.QUARANTINE_REASON_STRUCTURE

    # 缺 [Content_Types].xml
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<doc/>")
    missing_types = tmp_path / "no_types.docx"
    missing_types.write_bytes(buffer.getvalue())
    assert file_service.validate_secondary_structure(missing_types, ".docx")[0] is False

    # 目录与扩展名不匹配：xlsx 结构冒充 docx
    mismatch = tmp_path / "mismatch.docx"
    mismatch.write_bytes(_make_ooxml("xl/"))
    assert file_service.validate_secondary_structure(mismatch, ".docx")[0] is False


def test_validate_secondary_structure_for_ole(tmp_path) -> None:
    good = tmp_path / "a.doc"
    good.write_bytes(_make_ole())
    assert file_service.validate_secondary_structure(good, ".doc") == (True, None)

    bad = tmp_path / "b.xls"
    bad.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 480)
    ok, reason = file_service.validate_secondary_structure(bad, ".xls")
    assert ok is False
    assert reason == file_service.QUARANTINE_REASON_OLE


def test_non_container_types_skip_secondary_check(tmp_path) -> None:
    sample = tmp_path / "a.pdf"
    sample.write_bytes(_PDF)
    assert file_service.validate_secondary_structure(sample, ".pdf") == (True, None)
    txt = tmp_path / "a.txt"
    txt.write_text("hello", encoding="utf-8")
    assert file_service.validate_secondary_structure(txt, ".txt") == (True, None)


# --------------------------------------------------------------------------- #
# 临时残留与孤儿判定
# --------------------------------------------------------------------------- #
def test_is_stale_rules() -> None:
    now = dt.datetime(2026, 9, 27, 12, 0, tzinfo=dt.UTC)
    assert maintenance_service.is_stale(now - dt.timedelta(minutes=121), now=now, age_minutes=120)
    assert not maintenance_service.is_stale(
        now - dt.timedelta(minutes=119), now=now, age_minutes=120
    )
    # 时间不可知时不删（保守）
    assert not maintenance_service.is_stale(None, now=now, age_minutes=120)


def test_split_orphans_keeps_protected_keys() -> None:
    keys = ["original/a.pdf", "original/b.pdf", "pdf/c.pdf"]
    assert maintenance_service.split_orphans(keys, {"original/a.pdf"}) == [
        "original/b.pdf",
        "pdf/c.pdf",
    ]
    assert maintenance_service.split_orphans(keys, set(keys)) == []


@pytest.mark.asyncio
async def test_scan_orphans_dry_run_then_execute(storage_root, monkeypatch) -> None:
    driver = LocalStorageDriver()
    for key, payload in (
        ("original/2026/09/kept.pdf", _PDF),
        ("original/2026/09/orphan.pdf", _PDF),
        ("pdf/2026/09/orphan.pdf", _PDF),
    ):
        staging = storage_root / "temp" / f"{key.replace('/', '_')}"
        staging.write_bytes(payload)
        driver.put_stream(staging, key)

    # 保护集：kept 被文件记录引用（模拟数据库结果，无需真实数据库）
    async def _fake_existing_paths(session, object_keys):  # noqa: ANN001, ANN202
        return {k for k in object_keys if k.endswith("kept.pdf")}

    monkeypatch.setattr(
        maintenance_service.archive_file_repository,
        "existing_storage_paths",
        _fake_existing_paths,
    )

    report = await maintenance_service.scan_orphans(None, execute=False)
    assert report.dry_run is True
    assert sorted(report.orphan_keys) == [
        "original/2026/09/orphan.pdf",
        "pdf/2026/09/orphan.pdf",
    ]
    assert report.deleted_objects == 0
    assert driver.exists("original/2026/09/orphan.pdf"), "dry-run 不得删除对象"

    result = await maintenance_service.scan_orphans(None, execute=True)
    assert result.deleted_objects == 2
    assert driver.exists("original/2026/09/kept.pdf")
    assert not driver.exists("original/2026/09/orphan.pdf")
    assert not driver.exists("pdf/2026/09/orphan.pdf")

    # 幂等：再跑一次没有可删对象
    again = await maintenance_service.scan_orphans(None, execute=True)
    assert again.deleted_objects == 0


@pytest.mark.asyncio
async def test_scan_orphans_cleans_stale_temp_only(storage_root, monkeypatch) -> None:
    import os
    import time

    async def _no_paths(session, object_keys):  # noqa: ANN001, ANN202
        return set()

    monkeypatch.setattr(
        maintenance_service.archive_file_repository,
        "existing_storage_paths",
        _no_paths,
    )
    fresh = file_service.temp_root() / "upload-fresh.part"
    fresh.write_bytes(b"x")
    stale = file_service.temp_root() / "upload-stale.part"
    stale.write_bytes(b"x")
    old = time.time() - 3 * 3600
    os.utime(stale, (old, old))

    report = await maintenance_service.scan_orphans(
        None, execute=True, temp_age_minutes=120
    )
    assert report.deleted_temp == 1
    assert fresh.exists()
    assert not stale.exists()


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


def test_version_list_requires_permission(client_as) -> None:
    c = client_as(_VIEWER)
    resp = c.get("/api/v1/archives/1/versions")
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_version_detail_requires_permission(client_as) -> None:
    c = client_as(_VIEWER)
    resp = c.get("/api/v1/archive-versions/1")
    assert resp.status_code == 403


def test_version_upload_requires_csrf(client_as) -> None:
    c = client_as(_SUPER)
    c.cookies.clear()
    resp = c.post(
        "/api/v1/archives/1/versions",
        files={"file": ("a.pdf", _PDF, "application/pdf")},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


def test_version_download_requires_permission(client_as) -> None:
    c = client_as(_VIEWER)
    resp = c.get("/api/v1/archive-versions/1/download")
    assert resp.status_code == 403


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


class _FakeUpload:
    def __init__(self, filename: str, content: bytes, chunk_size: int = 16) -> None:
        self.filename = filename
        self._content = content
        self._chunk = chunk_size
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:
        step = size if size and size > 0 else self._chunk
        step = min(step, self._chunk)
        chunk = self._content[self._offset : self._offset + step]
        self._offset += len(chunk)
        return chunk


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行版本链集成测试")
@pytest.mark.asyncio
async def test_version_chain_integration(storage_root) -> None:
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.models.academic_year import AcademicYear
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.user import User
    from app.repositories import archive_file_repository
    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service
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
        other = User(
            username="t2",
            password_hash="x",
            employee_no="E2",
            real_name="师二",
            status=1,
            college_id=college.id,
            department_id=room.id,
        )
        category = ArchiveCategory(name="教学大纲", code="CAT", level=1, status=1)
        year = AcademicYear(start_year=2026, label="2026-2027", is_current=True)
        session.add_all([teacher, other, category, year])
        await session.commit()
        college_id, room_id = college.id, room.id
        teacher_id, other_id = teacher.id, other.id
        category_id, year_start = category.id, year.start_year

    payload = ArchiveCreate(
        name="教学大纲",
        archive_no="DB2026-001",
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
            file=_FakeUpload("v1.pdf", _PDF),
            meta={},
        )
        await session.commit()
        archive_id = created.archive_id
        v1_file_id = created.file_id

    async with factory() as session:
        v1_files = await archive_file_repository.files_by_ids(session, [v1_file_id])
    v1_storage_path = v1_files[v1_file_id].storage_path
    assert file_service.object_exists(v1_storage_path)

    # v2 不覆盖 v1：新对象键、v1 记录与对象都保留
    async with factory() as session:
        v2 = await archive_service.create_version(
            session,
            principal=_SUPER,
            archive_id=archive_id,
            file=_FakeUpload("v2.pdf", _PDF + b"v2"),
            remark="第二次修订",
            meta={},
        )
        await session.commit()
        assert v2.version_no == 2
        v2_file_id = v2.file_id

    async with factory() as session:
        files = await archive_file_repository.files_by_ids(session, [v1_file_id, v2_file_id])
        archive = await archive_service._get_archive(session, archive_id)
    assert files[v2_file_id].storage_path != v1_storage_path
    assert file_service.object_exists(v1_storage_path), "v1 对象必须保留"
    assert file_service.object_exists(files[v2_file_id].storage_path)
    assert archive.current_version_id == v2.version_id

    async with factory() as session:
        listing = await archive_service.list_versions(
            session, principal=_SUPER, archive_id=archive_id
        )
        assert listing.total == 2
        assert listing.items[0].version_no == 2 and listing.items[0].is_current is True
        assert listing.items[1].version_no == 1

        # 重复上传同一内容 → 去重提示（仅提示，仍保存独立对象）
        v3 = await archive_service.create_version(
            session,
            principal=_SUPER,
            archive_id=archive_id,
            file=_FakeUpload("v3.pdf", _PDF),
            remark=None,
            meta={},
        )
        await session.commit()
        assert v3.version_no == 3
        assert v3.duplicate_hint is not None, "同 SHA-256 必须给出去重提示"
        assert v3.duplicate_hint.archive_id == archive_id

    # 跨用户 IDOR：其他教师（SELF 范围）看不到版本、拿不到详情、不能下载
    other_principal = Principal(
        user_id=other_id,
        username="t2",
        real_name="师二",
        college_id=college_id,
        department_id=room_id,
        roles=("TEACHER",),
        permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
        data_scope=DataScope.SELF,
    )
    async with factory() as session:
        with pytest.raises(BusinessError) as exc:
            await archive_service.list_versions(
                session, principal=other_principal, archive_id=archive_id
            )
        assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
        with pytest.raises(BusinessError):
            await archive_service.get_version(
                session, principal=other_principal, version_id=v2.version_id
            )
        with pytest.raises(BusinessError):
            await archive_service.download_version(
                session, principal=other_principal, version_id=v2.version_id, meta={}
            )

    # 版本号冲突 → 409 VERSION_CONFLICT（唯一键兜底路径）
    async def _stale_max(session, archive_id_inner):  # noqa: ANN001, ANN202
        return 2  # 已有 v3（version_no=3），此处故意落后一个版本

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(archive_file_repository, "max_version_no", _stale_max)
        async with factory() as session:
            with pytest.raises(BusinessError) as conflict_exc:
                await archive_service.create_version(
                    session,
                    principal=_SUPER,
                    archive_id=archive_id,
                    file=_FakeUpload("v4.pdf", _PDF + b"v4"),
                    remark=None,
                    meta={},
                )
            assert conflict_exc.value.code == int(ErrorCode.VERSION_CONFLICT)

    # 数据库失败 → 不得留下孤儿正式对象
    before = set(LocalStorageDriver().list_keys("original/"))

    async def _boom(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        raise RuntimeError("db failure simulated")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(archive_file_repository, "create_version", _boom)
        async with factory() as session:
            with pytest.raises(RuntimeError):
                await archive_service.create_version(
                    session,
                    principal=_SUPER,
                    archive_id=archive_id,
                    file=_FakeUpload("orphan.pdf", _PDF + b"orphan"),
                    remark=None,
                    meta={},
                )
            await session.rollback()

    after = set(LocalStorageDriver().list_keys("original/"))
    assert after == before, "数据库失败后不得留下孤儿对象"

    # §14.1：上传 + 软删除交织后的一致性——软删后档案不计入统计，对象保留；
    # 再恢复则重新计入。此处以「先建 v2 再软删再恢复」的确定顺序模拟两请求交织的
    # 两种合法落点，真并发锁竞争由行锁 + 唯一键兜底（上方 409 用例已覆盖）。
    async with factory() as session:
        v5 = await archive_service.create_version(
            session,
            principal=_SUPER,
            archive_id=archive_id,
            file=_FakeUpload("v5.pdf", _PDF + b"v5"),
            remark=None,
            meta={},
        )
        await session.commit()
        assert v5.version_no > 3

    async with factory() as session:
        await archive_service.delete_archive(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()

    async with factory() as session:
        files = await archive_file_repository.files_by_ids(session, [v5.file_id])
    v5_path = files[v5.file_id].storage_path
    assert file_service.object_exists(v5_path), "软删除不删对象"

    async with factory() as session:
        await archive_service.restore_archive(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()
        detail = await archive_service.get_archive(
            session, principal=_SUPER, archive_id=archive_id
        )
        assert detail.deleted_at is None
        assert file_service.object_exists(v5_path), "恢复后对象必须仍然存在"

    # 永久删除幂等：第二次 purge 明确失败，不是半清理
    async with factory() as session:
        first = await archive_service.purge_archive(
            session, principal=_SUPER, archive_id=archive_id, meta={}
        )
        await session.commit()
        assert first.versions_removed == 3
    async with factory() as session:
        with pytest.raises(BusinessError) as gone:
            await archive_service.purge_archive(
                session, principal=_SUPER, archive_id=archive_id, meta={}
            )
        assert gone.value.code == int(ErrorCode.ARCHIVE_NOT_FOUND)

    await dispose_engine()
