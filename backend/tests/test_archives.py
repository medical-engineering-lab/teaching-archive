"""档案测试（Phase 8）。

分层：
- 纯函数：可见性/所有权/授权级别/状态标记/编号校验，无需数据库。
- SQL 一致性：可见性子句必须都有 SQL 映射，避免「查得出来但打不开」。
- 文件服务：扩展名、魔数、大小、对象键与失败补偿。
- 端点契约：权限、CSRF、静态路径顺序、下载流。
- 集成：仅在 PostgreSQL 可达时运行，验证软删不删对象、永久删除清理对象、
  任务重算链路与跨用户 IDOR 拒绝。
"""

from __future__ import annotations

import datetime as dt
import socket
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.models.enums import AccessLevel, ArchiveStatus, DataScope
from app.schemas.archives import (
    ArchiveCreate,
    ArchiveNoCheck,
    GrantsReplace,
)
from app.services import archive_service, file_service
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
_PDF = b"%PDF-1.7\n" + b"x" * 64
_ZIP = b"PK\x03\x04" + b"\x00" * 64


def _make_ooxml(prefix: str = "word/") -> bytes:
    """构造结构合法的 OOXML（含 [Content_Types].xml 与扩展名对应目录）。"""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(f"{prefix}document.xml", "<doc/>")
    return buffer.getvalue()


def _make_ole() -> bytes:
    """构造结构合法的 OLE 复合文档头（512B 扇区）。"""
    header = bytearray(512)
    header[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    header[28:30] = b"\xfe\xff"
    header[30:32] = (9).to_bytes(2, "little")
    return bytes(header)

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
_COLLEGE = Principal(
    user_id=2,
    username="ca",
    real_name="院管理员",
    college_id=10,
    department_id=10,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
)
_DEPT = Principal(
    user_id=3,
    username="da",
    real_name="室管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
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


def _ctx(
    *,
    college_id: int = 10,
    department_id: int = 20,
    uploader_id: int = 99,
    responsible_user_id: int = 99,
    status: str = str(ArchiveStatus.DRAFT),
    grant_level: str | None = None,
    item_responsible_id: int | None = None,
) -> archive_service.ArchiveAccessContext:
    return archive_service.ArchiveAccessContext(
        college_id=college_id,
        department_id=department_id,
        uploader_id=uploader_id,
        responsible_user_id=responsible_user_id,
        status=status,
        grant_level=grant_level,
        item_responsible_id=item_responsible_id,
    )


# --------------------------------------------------------------------------- #
# 可见性子句
# --------------------------------------------------------------------------- #
def test_visibility_clauses_by_scope() -> None:
    assert archive_service.visibility_clauses(_SUPER) == (
        archive_service.VisibilityClause("all"),
    )

    college_kinds = [c.kind for c in archive_service.visibility_clauses(_COLLEGE)]
    assert college_kinds[0] == "college"
    assert set(college_kinds[1:]) == {
        "uploader",
        "responsible",
        "grant",
        "task_item_responsible",
        "member",
    }

    dept_kinds = [c.kind for c in archive_service.visibility_clauses(_DEPT)]
    assert dept_kinds[0] == "department"

    # 教师：只有身份条款，没有组织条款
    teacher_kinds = [c.kind for c in archive_service.visibility_clauses(_TEACHER)]
    assert teacher_kinds == [
        "uploader",
        "responsible",
        "grant",
        "task_item_responsible",
        "member",
    ]


def test_every_clause_kind_has_sql_mapping() -> None:
    """每个子句种类都必须翻译成 SQL；未知种类不得静默放行。"""
    from app.repositories.archive_repository import (
        CLAUSE_KINDS,
        VisibilityClause,
        visibility_condition,
    )

    produced = set()
    for principal in (_SUPER, _COLLEGE, _DEPT, _TEACHER):
        produced |= {c.kind for c in archive_service.visibility_clauses(principal)}
    assert produced <= CLAUSE_KINDS

    dialect = postgresql.dialect()
    for kind in sorted(CLAUSE_KINDS):
        sql = str(
            visibility_condition((VisibilityClause(kind, 7),)).compile(
                dialect=dialect, compile_kwargs={"literal_binds": True}
            )
        )
        assert sql != "false", f"子句 {kind} 没有 SQL 映射"

    # 未声明的种类必须退化为 false，不允许默认放行
    unknown = str(
        visibility_condition((VisibilityClause("not_a_clause", 7),)).compile(
            dialect=dialect, compile_kwargs={"literal_binds": True}
        )
    )
    assert unknown == "false"


def test_self_scope_sql_contains_identity_clauses() -> None:
    from app.repositories.archive_repository import visibility_condition

    sql = str(
        visibility_condition(archive_service.visibility_clauses(_TEACHER)).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "archive.uploader_id = 4" in sql
    assert "archive.responsible_user_id = 4" in sql
    assert "archive_view_grant" in sql
    assert "archive_annual_task_item" in sql
    # Phase 70：项目档案协作人子句（archive_member）
    assert "archive_member" in sql


def test_grant_validity_predicate_is_shared_and_enforces_expiry() -> None:
    """授权有效期只有一处谓词：列表可见性与级别查询必须完全一致，不得漂移。

    过期或已删除的授权必须立即失效——这是「组织范围 ∪ 身份条款」模型的关键约束，
    因此 Phase 9/10 继续保留该回归测试。
    """
    from app.repositories.archive_grant_repository import valid_grant_condition
    from app.repositories.archive_repository import VisibilityClause, visibility_condition

    fixed_now = dt.datetime(2026, 9, 27, 12, 0, tzinfo=dt.UTC)
    dialect = postgresql.dialect()
    predicate = str(
        valid_grant_condition(user_id=7, now=fixed_now).compile(
            dialect=dialect, compile_kwargs={"literal_binds": True}
        )
    )
    clause_sql = str(
        visibility_condition((VisibilityClause("grant", 7),), now=fixed_now).compile(
            dialect=dialect, compile_kwargs={"literal_binds": True}
        )
    )

    assert "archive_view_grant.user_id = 7" in predicate
    assert "archive_view_grant.deleted_at IS NULL" in predicate
    assert "archive_view_grant.expires_at IS NULL" in predicate
    assert "archive_view_grant.expires_at >" in predicate
    # 可见性子句复用同一谓词 → 两处口径不可能分叉
    assert predicate in clause_sql


# --------------------------------------------------------------------------- #
# 可见性与所有权纯函数矩阵
# --------------------------------------------------------------------------- #
def test_super_admin_sees_everything() -> None:
    ctx = _ctx(college_id=777, department_id=888, uploader_id=555, responsible_user_id=556)
    assert archive_service.can_view(_SUPER, ctx)
    assert archive_service.can_edit(_SUPER, ctx)
    assert archive_service.can_delete(_SUPER, ctx)
    assert archive_service.can_restore(_SUPER, ctx)
    assert archive_service.can_purge(_SUPER, ctx)
    assert archive_service.can_download(_SUPER, ctx)


def test_other_user_archive_is_hidden_from_teacher() -> None:
    """IDOR：非本人上传/负责、无授权、任务项负责人也不是自己 → 一律不可见。"""
    ctx = _ctx(uploader_id=99, responsible_user_id=98)
    assert not archive_service.can_view(_TEACHER, ctx)
    assert not archive_service.can_edit(_TEACHER, ctx)
    assert not archive_service.can_delete(_TEACHER, ctx)
    assert not archive_service.can_download(_TEACHER, ctx)


def test_teacher_sees_collaborated_project_archive() -> None:
    """Phase 70：项目档案协作人（archive_member）也能看到自己协作的档案。

    背景见 `docs/phase70-*.md`：教师撤 `user:view` 后，`/archives` 列表与详情只按
    「组织范围 ∪ 身份条款」判可见；旧口径漏了 `archive_member`，导致协作人点「预览 /
    详情 / 下载」拿 403。这里锁死「成员命中即可见」。
    """
    ctx = archive_service.ArchiveAccessContext(
        college_id=10,
        department_id=21,
        uploader_id=99,
        responsible_user_id=98,
        status=str(ArchiveStatus.ARCHIVED),
        member_user_ids=frozenset({4}),
    )
    assert archive_service.can_view(_TEACHER, ctx)


def test_teacher_sees_own_upload_and_responsible() -> None:
    assert archive_service.can_view(_TEACHER, _ctx(uploader_id=4, responsible_user_id=99))
    assert archive_service.can_view(_TEACHER, _ctx(uploader_id=99, responsible_user_id=4))
    assert archive_service.can_download(_TEACHER, _ctx(uploader_id=4))


def test_teacher_deletes_only_own_draft() -> None:
    assert archive_service.can_delete(_TEACHER, _ctx(uploader_id=4))
    # 非草稿不可删
    assert not archive_service.can_delete(
        _TEACHER, _ctx(uploader_id=4, status=str(ArchiveStatus.SUBMITTED))
    )
    # 他人档案即使同组织也不可删
    assert not archive_service.can_delete(_TEACHER, _ctx(uploader_id=99))


def test_grant_levels_drive_permissions() -> None:
    view_only = _ctx(grant_level=str(AccessLevel.VIEW))
    assert archive_service.can_view(_TEACHER, view_only)
    assert not archive_service.can_edit(_TEACHER, view_only)
    assert not archive_service.can_download(_TEACHER, view_only)

    edit_grant = _ctx(grant_level=str(AccessLevel.EDIT))
    assert archive_service.can_edit(_TEACHER, edit_grant)
    assert not archive_service.can_download(_TEACHER, edit_grant)
    assert not archive_service.can_delete(_TEACHER, edit_grant)

    download_grant = _ctx(grant_level=str(AccessLevel.DOWNLOAD))
    assert archive_service.can_download(_TEACHER, download_grant)
    assert not archive_service.can_edit(_TEACHER, download_grant)


def test_task_item_responsible_can_view_and_download_only() -> None:
    """rbac.md 6.5 条件 7：同任务项下他人代传的档案，负责人可看/下载，但不可编辑删除。"""
    ctx = _ctx(uploader_id=99, responsible_user_id=98, item_responsible_id=4)
    assert archive_service.can_view(_TEACHER, ctx)
    assert archive_service.can_download(_TEACHER, ctx)
    assert not archive_service.can_edit(_TEACHER, ctx)
    assert not archive_service.can_delete(_TEACHER, ctx)


def test_org_scope_admins_manage_within_range() -> None:
    in_college = _ctx(college_id=10, department_id=77, uploader_id=99)
    assert archive_service.can_view(_COLLEGE, in_college)
    assert archive_service.can_edit(_COLLEGE, in_college)
    assert archive_service.can_delete(_COLLEGE, in_college)
    assert archive_service.can_restore(_COLLEGE, in_college)
    assert not archive_service.can_restore(_DEPT, _ctx(college_id=10, department_id=20))

    # 永久删除：docs/rbac.md「超管；或学院管理员删除本院内档案」——与 can_purge 一致。
    assert archive_service.can_purge(_COLLEGE, in_college)

    other_college = _ctx(college_id=11, department_id=77, uploader_id=99)
    assert not archive_service.can_view(_COLLEGE, other_college)
    assert not archive_service.can_edit(_COLLEGE, other_college)

    in_room = _ctx(college_id=10, department_id=20, uploader_id=99)
    assert archive_service.can_view(_DEPT, in_room)
    assert not archive_service.can_view(_DEPT, _ctx(college_id=10, department_id=21))


def test_void_archive_not_editable_by_non_super() -> None:
    void_ctx = _ctx(college_id=10, department_id=20, status=str(ArchiveStatus.VOID))
    assert not archive_service.can_edit(_COLLEGE, void_ctx)
    assert not archive_service.can_edit(_TEACHER, void_ctx)
    # 2026-10-05（需求）：已作废档案也允许删除 —— 本院范围内的学院管理员可删，
    # 普通教师仍不可删。
    assert archive_service.can_delete(_COLLEGE, void_ctx)
    assert not archive_service.can_delete(_TEACHER, void_ctx)
    assert archive_service.can_edit(_SUPER, void_ctx)


def test_grant_level_allows_matrix() -> None:
    assert archive_service.grant_level_allows(str(AccessLevel.VIEW), "view")
    assert not archive_service.grant_level_allows(str(AccessLevel.VIEW), "download")
    assert archive_service.grant_level_allows(str(AccessLevel.EDIT), "edit")
    assert archive_service.grant_level_allows(str(AccessLevel.DOWNLOAD), "download")
    assert not archive_service.grant_level_allows(None, "view")


def test_status_marker_requires_college_scope() -> None:
    assert archive_service.status_marker_allowed(_COLLEGE, str(ArchiveStatus.VOID))
    assert archive_service.status_marker_allowed(_SUPER, str(ArchiveStatus.ARCHIVED))
    assert not archive_service.status_marker_allowed(_DEPT, str(ArchiveStatus.VOID))
    assert not archive_service.status_marker_allowed(_TEACHER, str(ArchiveStatus.ARCHIVED))
    # 普通状态不受范围限制
    assert archive_service.status_marker_allowed(_TEACHER, str(ArchiveStatus.SUBMITTED))


def test_deleted_visibility_requires_college_scope() -> None:
    assert archive_service._deleted_visibility_allowed(_COLLEGE, True)
    assert not archive_service._deleted_visibility_allowed(_DEPT, True)
    assert not archive_service._deleted_visibility_allowed(_TEACHER, True)
    assert not archive_service._deleted_visibility_allowed(_SUPER, False)


def test_check_archive_no_format_rules() -> None:
    check = archive_service.check_archive_no_format
    assert check("DB2026-001") is None
    assert check("   ") == archive_service.REASON_EMPTY
    assert check(" DB2026-001") == archive_service.REASON_INVALID_FORMAT
    assert check("A" * 200, max_length=64) == archive_service.REASON_TOO_LONG
    assert check("DB2026-001", pattern=r"^DB\d{4}-\d{3}$") is None
    assert check("XX2026-001", pattern=r"^DB\d{4}-\d{3}$") == archive_service.REASON_INVALID_FORMAT
    assert check("DB\u00072026") == archive_service.REASON_INVALID_FORMAT


# --------------------------------------------------------------------------- #
# 文件服务：校验与对象键
# --------------------------------------------------------------------------- #
class _FakeUpload:
    """最小 AsyncByteReader 实现，按固定分块返回内容。"""

    def __init__(self, filename: str, content: bytes, chunk_size: int = 8) -> None:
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


@pytest.fixture
def storage_root(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.storage.storage_root", lambda: tmp_path)
    (tmp_path / "temp").mkdir(parents=True, exist_ok=True)
    (tmp_path / "original").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_normalize_extension_and_safe_name() -> None:
    assert file_service.normalize_extension("教学大纲.DOCX") == ".docx"
    assert file_service.normalize_extension("a.b.PDF") == ".pdf"
    assert file_service.normalize_extension("noext") == ""
    assert file_service.normalize_extension(".hidden") == ""
    assert file_service.normalize_extension("evil.sh.exe") == ".exe"

    assert file_service.safe_original_name("../../etc/passwd") == "passwd"
    assert file_service.safe_original_name("C:\\tmp\\a.docx") == "a.docx"
    assert file_service.safe_original_name("") == "upload"


def test_matches_magic_rejects_disguised_extension() -> None:
    assert file_service.matches_magic(_PDF, ".pdf")
    assert file_service.matches_magic(_PNG, ".png")
    assert file_service.matches_magic(b"GIF89a", ".gif")
    assert file_service.matches_magic(_ZIP, ".docx")
    # 伪装扩展名：PDF 内容冒充 docx
    assert not file_service.matches_magic(_PDF, ".docx")
    # OLE 与 OOXML 不能互相冒充
    assert not file_service.matches_magic(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", ".docx")
    assert not file_service.matches_magic(_PNG, ".txt")
    assert file_service.matches_magic("这是文本".encode(), ".txt")


def test_resolve_allowed_extensions_only_narrows() -> None:
    base = {".pdf", ".docx", ".txt"}
    assert file_service.resolve_allowed_extensions(
        global_extensions=list(base), category_extensions=[".pdf"]
    ) == {".pdf"}
    # 越界的栏目白名单不能扩大全局范围
    assert file_service.resolve_allowed_extensions(
        global_extensions=list(base), category_extensions=[".exe"]
    ) == base
    assert file_service.resolve_allowed_extensions(
        global_extensions=list(base), category_extensions=[]
    ) == base


def test_build_object_key_is_server_side_and_safe(storage_root) -> None:
    key = file_service.build_object_key(".pdf")
    assert key.startswith("original/")
    assert key.endswith(".pdf")
    assert ".." not in key
    # 解析出的路径必须落在受控根目录内
    assert str(file_service.storage.resolve_object_key(key)).startswith(str(storage_root))

    with pytest.raises(ValueError):
        file_service.storage.resolve_object_key("../escape.pdf")
    with pytest.raises(ValueError):
        file_service.storage.resolve_object_key("/abs/path.pdf")


@pytest.mark.asyncio
async def test_store_upload_happy_path(storage_root) -> None:
    stored = await file_service.store_upload(
        _FakeUpload("大纲.PDF", _PDF), allowed_extensions={".pdf"}, max_size=1024
    )
    assert stored.file_type == "pdf"
    assert stored.mime_type == "application/pdf"
    assert stored.file_size == len(_PDF)
    assert stored.conversion_status == str(file_service.ConversionStatus.NOT_REQUIRED)
    assert file_service.object_exists(stored.storage_path)
    assert file_service.read_object(stored.storage_path) == _PDF
    # 临时文件不残留
    assert list((storage_root / "temp").glob("*.part")) == []


@pytest.mark.asyncio
async def test_store_upload_rejects_bad_extensions_and_content(storage_root) -> None:
    from app.core.errors import BusinessError, ErrorCode

    with pytest.raises(BusinessError) as exc:
        await file_service.store_upload(
            _FakeUpload("evil.exe", b"MZ"), allowed_extensions={".pdf"}
        )
    assert exc.value.code == int(ErrorCode.FILE_TYPE_NOT_ALLOWED)

    with pytest.raises(BusinessError) as exc2:
        await file_service.store_upload(
            _FakeUpload("fake.pdf", _PNG), allowed_extensions={".pdf"}
        )
    assert exc2.value.code == int(ErrorCode.FILE_HEADER_INVALID)

    with pytest.raises(BusinessError) as exc3:
        await file_service.store_upload(
            _FakeUpload("big.pdf", b"%PDF-" + b"0" * 4096),
            allowed_extensions={".pdf"},
            max_size=128,
        )
    assert exc3.value.code == int(ErrorCode.FILE_TOO_LARGE)

    with pytest.raises(BusinessError):
        await file_service.store_upload(
            _FakeUpload("empty.pdf", b""), allowed_extensions={".pdf"}
        )
    # 失败后不留临时文件、不留正式对象
    assert list((storage_root / "temp").glob("*.part")) == []
    assert list((storage_root / "original").rglob("*.*")) == []


@pytest.mark.asyncio
async def test_office_file_needs_conversion(storage_root) -> None:
    stored = await file_service.store_upload(
        _FakeUpload("report.docx", _make_ooxml()),
        allowed_extensions={".docx"},
        max_size=8192,
    )
    assert stored.conversion_status == str(file_service.ConversionStatus.PENDING)
    assert stored.preview_kind == "pdf"
    assert file_service.delete_object(stored.storage_path) is True
    assert file_service.delete_object(stored.storage_path) is False


@pytest.mark.asyncio
async def test_fake_ooxml_header_is_rejected_and_quarantined(storage_root) -> None:
    """`file-storage.md` 验收用例 3：伪造 PK 头但无 OOXML 结构必须拒绝并隔离留证。"""
    from app.core.errors import BusinessError, ErrorCode

    with pytest.raises(BusinessError) as exc:
        await file_service.store_upload(
            _FakeUpload("fake.docx", _ZIP), allowed_extensions={".docx"}, max_size=8192
        )
    assert exc.value.code == int(ErrorCode.FILE_HEADER_INVALID)
    # 未入库、未留正式对象，但隔离区保留证据
    assert list((storage_root / "original").rglob("*.*")) == []
    quarantined = list((storage_root / "quarantine").rglob("*"))
    assert [p for p in quarantined if p.is_file()], "可疑文件必须进入 quarantine"


@pytest.mark.asyncio
async def test_ooxml_prefix_must_match_extension(storage_root) -> None:
    """docx 里必须存在 `word/`；用 xlsx 结构冒充 docx 也要拒绝。"""
    from app.core.errors import BusinessError

    with pytest.raises(BusinessError):
        await file_service.store_upload(
            _FakeUpload("fake.docx", _make_ooxml("xl/")),
            allowed_extensions={".docx"},
            max_size=8192,
        )


@pytest.mark.asyncio
async def test_ole_structure_checked_beyond_magic(storage_root) -> None:
    from app.core.errors import BusinessError

    ok = await file_service.store_upload(
        _FakeUpload("legacy.doc", _make_ole()),
        allowed_extensions={".doc"},
        max_size=8192,
    )
    assert ok.file_type == "doc"

    # 只有 OLE 魔数、缺少合法头字段 → 拒绝
    with pytest.raises(BusinessError):
        await file_service.store_upload(
            _FakeUpload("broken.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 480),
            allowed_extensions={".xls"},
            max_size=8192,
        )


def test_mime_compatibility_degrades_gracefully() -> None:
    assert file_service.mime_compatible("application/pdf", None) is True
    assert file_service.mime_compatible("application/pdf", "application/pdf") is True
    assert file_service.mime_compatible("application/pdf", "image/png") is False
    assert file_service.mime_compatible("application/pdf", "application/octet-stream") is True
    assert file_service.mime_compatible("text/plain", "text/x-c") is True
    assert (
        file_service.mime_compatible(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/zip",
        )
        is True
    )


def test_mime_sniff_disabled_never_imports_libmagic(tmp_path) -> None:
    """默认关闭：绝不 import libmagic。

    本机实测 `import magic` 会触发 libmagic 加载崩溃（access violation，不可捕获），
    因此必须以配置开关隔离；该回归测试防止有人「顺手」把导入挪到模块顶层。
    """
    import sys

    sample = tmp_path / "a.pdf"
    sample.write_bytes(_PDF)
    assert file_service.sniff_mime(sample) is None
    assert "magic" not in sys.modules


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


def test_teacher_cannot_purge_or_manage_grants(client_as) -> None:
    c = client_as(_TEACHER)
    resp = c.delete("/api/v1/archives/1/purge", headers=CSRF_HEADERS)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301

    resp2 = c.get("/api/v1/archives/1/grants")
    assert resp2.status_code == 403

    resp3 = c.put("/api/v1/archives/1/grants", json={"items": []}, headers=CSRF_HEADERS)
    assert resp3.status_code == 403


def test_teacher_cannot_restore(client_as) -> None:
    c = client_as(_TEACHER)
    resp = c.post("/api/v1/archives/1/restore", headers=CSRF_HEADERS)
    assert resp.status_code == 403


def test_write_requires_csrf(client_as) -> None:
    c = client_as(_SUPER)
    c.cookies.clear()
    resp = c.post("/api/v1/archives/1/restore", headers={"Origin": "http://localhost:5173"})
    assert resp.status_code == 403
    assert resp.json()["code"] == 40303


def test_static_paths_not_shadowed(client_as, monkeypatch) -> None:
    async def _fake_check(session, *, principal, archive_no, college_id, exclude_archive_id):  # noqa: ANN001, ANN202
        return ArchiveNoCheck(available=True)

    async def _fake_export(session, *, principal, **kwargs):  # noqa: ANN001, ANN202, ANN003
        return b"xlsx-bytes"

    monkeypatch.setattr(archive_service, "check_archive_no", _fake_check)
    monkeypatch.setattr(archive_service, "export_archives", _fake_export)

    c = client_as(_SUPER)
    check = c.get("/api/v1/archives/archive-no/check", params={"archive_no": "DB2026-001"})
    assert check.status_code == 200
    assert check.json()["data"]["available"] is True

    export = c.get("/api/v1/archives/export")
    assert export.status_code == 200
    assert export.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert export.content == b"xlsx-bytes"


def test_search_returns_paged_envelope(client_as, monkeypatch) -> None:
    async def _fake_search(session, **kwargs):  # noqa: ANN001, ANN003, ANN202
        return [], 0

    monkeypatch.setattr(archive_service, "search_archives", _fake_search)
    c = client_as(_TEACHER)
    resp = c.get("/api/v1/archives", params={"keyword": "大纲", "page": 1, "page_size": 10})
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    assert body["data"] == {"items": [], "total": 0, "page": 1, "page_size": 10}


def test_create_rejects_maintenance_type(client_as) -> None:
    """Phase 92 §A：维护档案只由维护链生成——手动建档传 archive_type=MAINTENANCE 直接 400。

    （原「不传文件也不传 form_id → 400」契约已被空档案建档取代，见
    tests/test_phase92_manual_upload.py。）
    """
    c = client_as(_SUPER)
    resp = c.post(
        "/api/v1/archives",
        data={
            "name": "教学大纲",
            "archive_no": "DB2026-001",
            "category_id": 1,
            "college_id": 1,
            "department_id": 2,
            "year": 2026,
            "responsible_user_id": 4,
            "archive_type": "MAINTENANCE",
        },
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["message"] == "维护档案请通过维护流程创建"


def test_download_streams_current_version(client_as, monkeypatch, tmp_path) -> None:
    from app.models.archive import ArchiveFile

    target = tmp_path / "a.pdf"
    target.write_bytes(_PDF)
    file_record = ArchiveFile(
        original_name="大纲.pdf",
        storage_name="a.pdf",
        storage_path="original/2026/09/a.pdf",
        storage_backend="local",
        file_kind="original",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=len(_PDF),
        md5="0" * 32,
        sha256="0" * 64,
        conversion_status="not_required",
        uploader_id=1,
    )

    async def _fake_target(session, *, principal, archive_id, meta):  # noqa: ANN001, ANN202
        return file_record, "大纲.pdf"

    monkeypatch.setattr(archive_service, "download_target", _fake_target)
    monkeypatch.setattr(file_service, "open_object_path", lambda key: target)

    c = client_as(_TEACHER)
    resp = c.get("/api/v1/archives/1/download")
    assert resp.status_code == 200
    assert resp.content == _PDF
    assert "attachment" in resp.headers["content-disposition"]


def test_grants_payload_rejects_duplicate_users() -> None:
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        GrantsReplace(
            items=[
                {"user_id": 5, "access_level": "VIEW"},
                {"user_id": 5, "access_level": "EDIT"},
            ]
        )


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


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行档案集成测试")
@pytest.mark.asyncio
async def test_archive_lifecycle_and_task_recalculation() -> None:
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.core.errors import BusinessError, ErrorCode
    from app.models.academic_year import AcademicYear
    from app.models.archive import Archive
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
    from app.models.user import User
    from app.repositories import archive_file_repository, archive_grant_repository
    from sqlalchemy import select, text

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

    async with factory() as session:
        task = ArchiveAnnualTask(
            year=year_start,
            category_id=category_id,
            college_id=college_id,
            department_id=room_id,
            required_count=1,
            submitted_count=0,
            pending_count=1,
            completion_rate=0,
            status="pending",
        )
        session.add(task)
        await session.flush()
        item = ArchiveAnnualTaskItem(
            task_id=task.id,
            item_no=1,
            title="教学大纲-师一",
            responsible_user_id=teacher_id,
            status="pending",
        )
        session.add(item)
        await session.commit()
        task_id, item_id = task.id, item.id

    super_principal = Principal(
        user_id=teacher_id,
        username="admin",
        real_name="管理员",
        college_id=college_id,
        department_id=room_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=DataScope.ALL,
        is_super=True,
    )
    payload = ArchiveCreate(
        name="教学大纲",
        archive_no="DB2026-001",
        category_id=category_id,
        college_id=college_id,
        department_id=room_id,
        year=year_start,
        responsible_user_id=teacher_id,
        task_item_id=item_id,
    )

    async with factory() as session:
        created = await archive_service.create_archive(
            session,
            principal=super_principal,
            payload=payload,
            file=_FakeUpload("大纲.pdf", _PDF),
            meta={},
        )
        await session.commit()
        archive_id = created.archive_id
        stored_no = (await archive_service._get_archive(session, archive_id)).archive_no

    assert stored_no == "DB2026-001"

    # 编号重复必须被拦截
    async with factory() as session:
        dup = await archive_service.check_archive_no(
            session, principal=super_principal, archive_no="DB2026-001"
        )
        assert dup.available is False
        assert dup.reason == archive_service.REASON_DUPLICATE

    # 新建档案驱动任务重算：任务项转为已提交，任务已提交数为 1
    async with factory() as session:
        refreshed_task = await session.get(ArchiveAnnualTask, task_id)
        refreshed_item = await session.get(ArchiveAnnualTaskItem, item_id)
        assert refreshed_task is not None and refreshed_item is not None
        assert refreshed_item.archive_count == 1
        assert refreshed_item.status == "submitted"
        assert refreshed_task.submitted_count == 1
        assert refreshed_task.status in {"partial", "completed"}

    # 跨用户 IDOR：其他教师（SELF 范围）看不到该档案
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
            await archive_service.get_archive(
                session, principal=other_principal, archive_id=archive_id
            )
        assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
        # 列表也只返回本人可见档案
        rows, total = await archive_service.search_archives(session, principal=other_principal)
        assert rows == [] and total == 0

    async with factory() as session:
        files = await archive_file_repository.files_by_ids(
            session, await archive_file_repository.file_ids_for_archive(session, archive_id)
        )
        object_paths = [f.storage_path for f in files.values()]

    # 软删除：不删对象，任务重算回退
    async with factory() as session:
        await archive_service.delete_archive(
            session, principal=super_principal, archive_id=archive_id, meta={}
        )
        await session.commit()
    for key in object_paths:
        assert file_service.object_exists(key)
    async with factory() as session:
        refreshed_task = await session.get(ArchiveAnnualTask, task_id)
        assert refreshed_task is not None
        assert refreshed_task.submitted_count == 0

    # 恢复
    async with factory() as session:
        restored = await archive_service.restore_archive(
            session, principal=super_principal, archive_id=archive_id, meta={}
        )
        await session.commit()
        assert restored.deleted_at is None

    # 授权生命周期：已过期不允许 → 未过期允许 → 撤销后立即失效
    expired = dt.datetime.now(tz=dt.UTC) - dt.timedelta(days=1)
    async with factory() as session:
        await archive_service.replace_grants(
            session,
            principal=super_principal,
            archive_id=archive_id,
            payload=GrantsReplace(
                items=[
                    {"user_id": other_id, "access_level": "DOWNLOAD", "expires_at": expired}
                ]
            ),
            meta={},
        )
        await session.commit()
    async with factory() as session:
        expired_levels = await archive_grant_repository.valid_levels_for_user(
            session, other_id, [archive_id]
        )
        assert expired_levels == {}
        with pytest.raises(BusinessError) as expired_exc:
            await archive_service.get_archive(
                session, principal=other_principal, archive_id=archive_id
            )
        assert expired_exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)

    async with factory() as session:
        grants = await archive_service.replace_grants(
            session,
            principal=super_principal,
            archive_id=archive_id,
            payload=GrantsReplace(items=[{"user_id": other_id, "access_level": "DOWNLOAD"}]),
            meta={},
        )
        await session.commit()
        assert len(grants) == 1
        assert grants[0].access_level == AccessLevel.DOWNLOAD

    async with factory() as session:
        levels_map = await archive_grant_repository.valid_levels_for_user(
            session, other_id, [archive_id]
        )
        assert levels_map[archive_id] == "DOWNLOAD"

    # 拿到授权后其他教师可见但不具备编辑权
    async with factory() as session:
        detail = await archive_service.get_archive(
            session, principal=other_principal, archive_id=archive_id
        )
        assert detail.id == archive_id
        ctx = await archive_service._context_for(
            session, other_principal, await archive_service._get_archive(session, archive_id)
        )
        assert not archive_service.can_edit(other_principal, ctx)
        assert archive_service.can_download(other_principal, ctx)

    # 撤销授权后立即失效
    async with factory() as session:
        await archive_service.replace_grants(
            session,
            principal=super_principal,
            archive_id=archive_id,
            payload=GrantsReplace(items=[]),
            meta={},
        )
        await session.commit()
    async with factory() as session:
        with pytest.raises(BusinessError) as revoked_exc:
            await archive_service.get_archive(
                session, principal=other_principal, archive_id=archive_id
            )
        assert revoked_exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)

    # 永久删除：元数据与物理对象全部清理
    async with factory() as session:
        result = await archive_service.purge_archive(
            session, principal=super_principal, archive_id=archive_id, meta={}
        )
        await session.commit()
        assert result.deleted_objects >= 1
        assert result.versions_removed == 1
    for key in object_paths:
        assert not file_service.object_exists(key)
    async with factory() as session:
        remaining = await session.scalar(select(Archive.id).where(Archive.id == archive_id))
        assert remaining is None

    await dispose_engine()
