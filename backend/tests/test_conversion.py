"""PDF 转换测试（Phase 10）。

分层：
- 纯函数：退避、回收、投递判定、错误码解析。
- 转换引擎：PDF 校验、图片/文本转 PDF 真实生成（Pillow 本地可跑）、Office 用注入 runner。
- 队列：路由与 beat 排程。
- 端点：权限、503、409。
- 集成（需 PostgreSQL）：申领→成功建 PDF、幂等、失败保留原文件、超时回收、DB 失败删对象。
"""

from __future__ import annotations

import datetime as dt
import io
import socket
from pathlib import Path
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.core.errors import ErrorCode
from app.core.celery_app import (
    QUEUE_IMAGE,
    QUEUE_OFFICE,
    celery_app,
    queue_for_extension,
)
from app.models.enums import ConversionStatus, DataScope
from app.services import conversion_engine, conversion_service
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


# --------------------------------------------------------------------------- #
# 纯函数：退避、回收、投递、错误码
# --------------------------------------------------------------------------- #
def test_next_retry_delay_exponential_backoff() -> None:
    assert conversion_service.next_retry_delay(1) == 30
    assert conversion_service.next_retry_delay(2) == 60
    assert conversion_service.next_retry_delay(3) == 120
    assert conversion_service.next_retry_delay(10) == 1800  # 封顶


def test_should_reclaim_only_when_lease_expired() -> None:
    now = dt.datetime(2026, 9, 27, 12, 0, tzinfo=dt.UTC)
    assert conversion_service.should_reclaim(
        now - dt.timedelta(seconds=901), now=now, reclaim_seconds=900
    )
    assert not conversion_service.should_reclaim(
        now - dt.timedelta(seconds=899), now=now, reclaim_seconds=900
    )
    # 时间不可知时不回收（保守）
    assert not conversion_service.should_reclaim(None, now=now, reclaim_seconds=900)


def test_is_dispatchable_rules() -> None:
    now = dt.datetime(2026, 9, 27, 12, 0, tzinfo=dt.UTC)
    # pending 立即投递
    assert conversion_service.is_dispatchable(
        status="pending", attempt=0, max_retries=3, next_retry_at=None, now=now
    )
    # failed 在重试上限内、到达重试时间才投递
    assert conversion_service.is_dispatchable(
        status="failed", attempt=1, max_retries=3, next_retry_at=None, now=now
    )
    assert conversion_service.is_dispatchable(
        status="failed",
        attempt=1,
        max_retries=3,
        next_retry_at=now - dt.timedelta(seconds=1),
        now=now,
    )
    assert not conversion_service.is_dispatchable(
        status="failed",
        attempt=1,
        max_retries=3,
        next_retry_at=now + dt.timedelta(seconds=60),
        now=now,
    )
    # 达到重试上限不再投递
    assert not conversion_service.is_dispatchable(
        status="failed", attempt=3, max_retries=3, next_retry_at=None, now=now
    )
    # 非 pending/failed 不投递
    assert not conversion_service.is_dispatchable(
        status="processing", attempt=0, max_retries=3, next_retry_at=None, now=now
    )


def test_error_text_and_parse() -> None:
    text = conversion_service.build_error_text(ErrorCode.FILE_CONVERSION_FAILED, "转换失败")
    assert text.startswith("41008:")
    assert conversion_service.parse_error_code(text) == int(ErrorCode.FILE_CONVERSION_FAILED)
    assert conversion_service.parse_error_code(None) is None
    assert conversion_service.parse_error_code("garbage") is None


# --------------------------------------------------------------------------- #
# 转换引擎：校验与图片/文本
# --------------------------------------------------------------------------- #
def test_supports_conversion_matrix() -> None:
    assert conversion_engine.supports_conversion(".docx")
    assert conversion_engine.supports_conversion(".xlsx")
    assert conversion_engine.supports_conversion(".jpg")
    assert conversion_engine.supports_conversion(".txt")
    assert not conversion_engine.supports_conversion(".pdf")
    assert not conversion_engine.supports_conversion(".zip")


def test_validate_pdf_rejects_bad_outputs(tmp_path) -> None:
    not_pdf = tmp_path / "not.pdf"
    not_pdf.write_bytes(b"PK\x03\x04" + b"x" * 4096)
    with pytest.raises(conversion_engine.ConversionError):
        conversion_engine.validate_pdf(not_pdf, min_size=4)

    tiny = tmp_path / "tiny.pdf"
    tiny.write_bytes(b"%PDF-1.7")
    with pytest.raises(conversion_engine.ConversionError) as exc:
        conversion_engine.validate_pdf(tiny, min_size=1024)
    assert exc.value.code == int(ErrorCode.FILE_CONVERSION_FAILED)

    too_big = tmp_path / "big.pdf"
    too_big.write_bytes(b"%PDF-1.7" + b"0" * 4096)
    with pytest.raises(conversion_engine.ConversionError) as exc2:
        conversion_engine.validate_pdf(too_big, max_size=2048)
    assert exc2.value.code == int(ErrorCode.FILE_TOO_LARGE)


def test_image_to_pdf_creates_valid_pdf(tmp_path) -> None:
    from PIL import Image

    source = tmp_path / "a.png"
    Image.new("RGB", (80, 60), "red").save(source)

    target = tmp_path / "a.pdf"
    meta = conversion_engine.convert_image(source, target, max_pixels=10_000_000, max_edge=4000)
    assert meta.width == 80 and meta.height == 60
    assert target.read_bytes().startswith(b"%PDF-")
    pages = conversion_engine.validate_pdf(target)
    assert pages is None or pages >= 1


def test_text_to_pdf_creates_valid_pdf(tmp_path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("line one\nline two\n", encoding="utf-8")
    target = tmp_path / "notes.pdf"
    conversion_engine.convert_text(source, target)
    assert target.read_bytes().startswith(b"%PDF-")


def test_office_conversion_uses_injected_runner(tmp_path) -> None:
    """本地无 LibreOffice：用注入 runner 验证参数数组、独立 profile 与结果处理。"""
    source = tmp_path / "a.docx"
    source.write_bytes(b"placeholder")

    seen: dict[str, object] = {}

    def fake_runner(cmd, timeout, env):  # noqa: ANN001, ANN202
        seen["cmd"] = list(cmd)
        seen["timeout"] = timeout
        seen["env"] = env
        # 产出目标 PDF
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        src = Path(cmd[-1])
        (outdir / f"{src.stem}.pdf").write_bytes(b"%PDF-1.7\nfake")
        from app.services.conversion_engine import RunnerResult

        return RunnerResult(returncode=0)

    target = tmp_path / "out.pdf"
    binary = "soffice-fake"
    monkeypatch_find = conversion_engine.find_soffice
    try:
        conversion_engine.find_soffice = lambda b=None: binary  # type: ignore[assignment]
        result = conversion_engine.convert_office(
            source, target, timeout=30, binary=binary, runner=fake_runner
        )
    finally:
        conversion_engine.find_soffice = monkeypatch_find  # type: ignore[assignment]

    assert result == target and target.exists()
    cmd = seen["cmd"]
    assert cmd[0] == binary
    assert "--headless" in cmd
    assert any(str(arg).startswith("-env:UserInstallation=") for arg in cmd)
    assert "--convert-to" in cmd and "pdf" in cmd
    assert seen["timeout"] == 30
    # 无 shell 拼接：命令是纯列表
    assert all(" " not in str(arg) for arg in cmd)


def test_clean_path_strips_windows_mounts(monkeypatch) -> None:
    """Phase 249：soffice 的子进程 PATH 必须剔掉 `/mnt/*`。

    实测（2026-12-02）：LibreOffice 启动脚本里的 `javaldx` 会顺着 PATH 逐个找 JRE，
    而 WSL 里 PATH 混进了 80 多个 `/mnt/c`、`/mnt/e` 目录（9p 文件系统 stat 极慢）——
    单次 javaldx 59.6 秒，一次 docx→pdf 就要 60 秒。干净 PATH 下 javaldx 只要 23 毫秒。
    用户看到的现象是材料预览「无法在线预览 / timeout of 20000ms exceeded」。
    """
    monkeypatch.setenv("PATH", "/usr/local/bin:/mnt/c/Windows:/usr/bin:/mnt/h/tools:/bin")
    cleaned = conversion_engine._clean_path()
    assert cleaned == "/usr/local/bin:/usr/bin:/bin"
    assert "/mnt/" not in cleaned

    # PATH 全被剔光时给一个安全兜底（否则 soffice 连 ls 都找不到）
    monkeypatch.setenv("PATH", "/mnt/c/Windows")
    assert conversion_engine._clean_path() == "/usr/local/bin:/usr/bin:/bin"


def test_convert_office_passes_clean_path_to_subprocess(tmp_path, monkeypatch) -> None:
    """转换子进程拿到的 PATH 必须是清洗过的（回归：别再退回 os.environ['PATH']）。"""
    from app.services.conversion_engine import RunnerResult

    seen: dict[str, object] = {}

    def fake_runner(cmd, timeout, env):  # noqa: ANN001, ANN202
        seen["env"] = dict(env)
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        (outdir / f"{Path(cmd[-1]).stem}.pdf").write_bytes(b"%PDF-1.7\nfake")
        return RunnerResult(returncode=0)

    monkeypatch.setenv("PATH", "/usr/local/bin:/mnt/c/Windows:/usr/bin")
    source = tmp_path / "a.docx"
    source.write_bytes(b"x")
    original = conversion_engine.find_soffice
    try:
        conversion_engine.find_soffice = lambda b=None: "soffice"  # type: ignore[assignment]
        conversion_engine.convert_office(
            source, tmp_path / "out.pdf", timeout=30, runner=fake_runner
        )
    finally:
        conversion_engine.find_soffice = original  # type: ignore[assignment]

    env = seen["env"]
    assert env["PATH"] == "/usr/local/bin:/usr/bin"
    assert str(env["HOME"]).startswith(str(tmp_path.parent)) or "tams-lo-" in str(env["HOME"])


def test_office_conversion_nonzero_exit_raises(tmp_path) -> None:
    from app.services.conversion_engine import RunnerResult

    def failing_runner(cmd, timeout, env):  # noqa: ANN001, ANN202
        return RunnerResult(returncode=1, stderr="boom")

    source = tmp_path / "a.doc"
    source.write_bytes(b"x")
    try:
        conversion_engine.find_soffice = lambda b=None: "soffice"  # type: ignore[assignment]
        with pytest.raises(conversion_engine.ConversionError) as exc:
            conversion_engine.convert_office(
                source, tmp_path / "out.pdf", timeout=30, runner=failing_runner
            )
        assert exc.value.code == int(ErrorCode.FILE_CONVERSION_FAILED)
    finally:
        import importlib

        importlib.reload(conversion_engine)


# --------------------------------------------------------------------------- #
# 队列路由与排程
# --------------------------------------------------------------------------- #
def test_queue_routing_by_extension() -> None:
    assert queue_for_extension(".docx") == QUEUE_OFFICE
    assert queue_for_extension(".jpg") == QUEUE_IMAGE
    assert queue_for_extension(".txt") == QUEUE_IMAGE
    assert queue_for_extension(".pdf") == "document.default"


def test_beat_schedule_registered() -> None:
    schedule = celery_app.conf.beat_schedule
    assert "dispatch-pending-conversions" in schedule
    assert "reclaim-stale-processing" in schedule
    assert "cleanup-orphans-nightly" in schedule
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.worker_prefetch_multiplier == 1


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


def test_conversion_status_requires_permission(client_as, monkeypatch) -> None:
    from app.schemas.files import ConversionStatusRead

    async def _fake_status(session, *, principal, file_id):  # noqa: ANN001, ANN202
        return ConversionStatusRead(
            file_id=file_id,
            file_kind="original",
            file_type="docx",
            conversion_status=ConversionStatus.PENDING,
        )

    monkeypatch.setattr(conversion_service, "get_conversion_status", _fake_status)
    c = client_as(_VIEWER)
    resp = c.get("/api/v1/files/1/conversion")
    assert resp.status_code == 200
    assert resp.json()["data"]["conversion_status"] == "pending"


def test_retry_requires_update_permission(client_as) -> None:
    c = client_as(_VIEWER)
    resp = c.post("/api/v1/files/1/conversion/retry", headers=CSRF_HEADERS)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_retry_requires_csrf(client_as) -> None:
    c = client_as(_SUPER)
    c.cookies.clear()
    resp = c.post(
        "/api/v1/files/1/conversion/retry", headers={"Origin": "http://localhost:5173"}
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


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


def _png_bytes(color: str = "blue") -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行转换集成测试")
@pytest.mark.asyncio
async def test_conversion_lifecycle_integration(tmp_path, monkeypatch) -> None:
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.models.academic_year import AcademicYear
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.user import User
    from app.repositories import archive_file_repository
    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service
    from sqlalchemy import text

    monkeypatch.setattr("app.core.storage.storage_root", lambda: tmp_path)
    (tmp_path / "original").mkdir(parents=True, exist_ok=True)
    (tmp_path / "pdf").mkdir(parents=True, exist_ok=True)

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
        archive_no="DB2026-IMG",
        category_id=category_id,
        college_id=college_id,
        department_id=room_id,
        year=year_start,
        responsible_user_id=teacher_id,
    )

    class _FakeUpload:
        filename = "photo.png"

        def __init__(self) -> None:
            self._data = _png_bytes()
            self._offset = 0

        async def read(self, size: int = -1) -> bytes:  # noqa: ARG002
            chunk = self._data[self._offset : self._offset + 16]
            self._offset += len(chunk)
            return chunk

    async with factory() as session:
        created = await archive_service.create_archive(
            session, principal=_SUPER, payload=payload, file=_FakeUpload(), meta={}
        )
        await session.commit()
        file_id = created.file_id
        assert created.conversion_status == str(ConversionStatus.PENDING)

    # 上传后状态为 pending；worker 直接调用 run_conversion（eager，不依赖 Redis）
    result = conversion_service.run_conversion_sync(file_id, worker="test-worker")
    assert result.status == "success"
    assert result.pdf_file_id is not None
    assert result.pages is None or result.pages >= 1

    async with factory() as session:
        original = await archive_file_repository.get_file(session, file_id)
        pdf = await archive_file_repository.find_successful_pdf(session, file_id)
        assert original is not None and original.conversion_status == "success"
        assert pdf is not None and pdf.file_kind == "pdf"

    # 幂等：再次投递同一文件，直接确认成功，不新建 PDF
    async with factory() as session:
        count_before = await archive_file_repository.find_successful_pdf(session, file_id)
    again = conversion_service.run_conversion_sync(file_id, worker="test-worker")
    assert again.status == "already"
    async with factory() as session:
        pdfs = await archive_file_repository.find_successful_pdf(session, file_id)
        assert pdfs is not None and pdfs.id == count_before.id

    # 失败保留原文件：损坏图片无法解码 → failed 且原对象仍在
    class _BrokenUpload:
        filename = "broken.png"

        async def read(self, size: int = -1) -> bytes:  # noqa: ARG002
            return b"\x89PNG\r\n\x1a\n" + b"\x00" * 8

    payload2 = ArchiveCreate(
        name="坏图",
        archive_no="DB2026-BROKEN",
        category_id=category_id,
        college_id=college_id,
        department_id=room_id,
        year=year_start,
        responsible_user_id=teacher_id,
    )
    async with factory() as session:
        created2 = await archive_service.create_archive(
            session, principal=_SUPER, payload=payload2, file=_BrokenUpload(), meta={}
        )
        await session.commit()
        broken_id = created2.file_id
    broken_result = conversion_service.run_conversion_sync(broken_id, worker="test-worker")
    assert broken_result.status == "failed"
    assert broken_result.retryable is True
    async with factory() as session:
        broken = await archive_file_repository.get_file(session, broken_id)
        assert broken is not None and broken.conversion_status == "failed"
        assert broken.conversion_error is not None
        assert broken.storage_path  # 原对象仍保留
        # 失败无 PDF
        assert await archive_file_repository.find_successful_pdf(session, broken_id) is None

    # 超时 processing 回收
    async with factory() as session:
        config = await conversion_service.load_conversion_config(session)
        reclaim = int(config.get(conversion_service.CONFIG_RECLAIM_SECONDS) or 900)
        # 把 broken 强制置为 processing 且租约过期
        broken = await archive_file_repository.get_file(session, broken_id)
        assert broken is not None
        from app.services.conversion_service import with_conversion_meta

        broken.conversion_status = "processing"
        broken.metadata_json = with_conversion_meta(
            broken,
            attempt=1,
            started_at=(dt.datetime.now(tz=dt.UTC) - dt.timedelta(seconds=reclaim + 10)).isoformat(),
        )
        await session.commit()
    async with factory() as session:
        reclaimed = await conversion_service.reclaim_stale_processing(
            session, reclaim_seconds=reclaim
        )
        await session.commit()
        assert reclaimed == 1
        broken = await archive_file_repository.get_file(session, broken_id)
        assert broken is not None and broken.conversion_status == "pending"

    await dispose_engine()
