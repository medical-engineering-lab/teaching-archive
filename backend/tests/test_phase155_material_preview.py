"""Phase 155：文件材料在线预览（B 方案 · Office → PDF）。

钉住的事情（对应 `docs/phase155-material-preview.md` §7）：

1. **端点契约**：`GET /archive-entries/{id}/material-preview` 返回 `application/pdf`
   + `inline; filename*=UTF-8''<材料名>.pdf`，`Cache-Control: private, no-store`；
   原下载端点 `material-file` **不变**（仍是 `octet-stream` + `attachment`）。
2. **不产持久化 PDF**：全程不碰 `archive_file` / `archive_version` / `archive_form_pdf`，
   也不写存储 —— 只进 Redis 缓存。
3. **按扩展名分流**：`.pdf` 直读不转换；Office / 图片 / 文本走 `conversion_engine`；
   其它（`.zip` / `.rar` / 宏格式）→ **415** + 「该文件类型不支持在线预览，请下载原件」。
4. **错误映射**：404 无文件 / 400 在线表格材料 / 415 不支持 / 422 转换失败 /
   422 页数过多 / 413 过大。
5. **缓存**：同一份文件第二次命中；key 覆盖 `attachment.id` + 内容快照；
   **替换文件（新 attachment id）→ 新 key**；转换失败**不得**写缓存。
6. **并发**：同一份文件被 N 个请求同时预览，`convert_office` **只跑一次**。
7. **`preview_available`** 由扩展名决定（`list_review_materials` 的能力位）。

写法：会话 / 存储 / 转换 / Redis 全部打桩，本文件**不需要** PostgreSQL、Redis、
LibreOffice，也不依赖 PyMuPDF。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope
from app.services import archive_entry_service, material_preview_service, pdf_render_cache
from app.services import conversion_engine

ENTRY_ID = 8801
ATTACHMENT_ID = 5501
STORAGE_PATH = "attachments/2026/10/abc.docx"

# 合法 PDF 头 + 足够大的填充（`validate_pdf` 的默认下限是 1KB，且 unreadable 只在
# 解析器存在时才报错 —— 本机没装 PyMuPDF，页数会降级成 None）。
PDF_BYTES = b"%PDF-1.7\n" + b"0" * 4096 + b"\n%%EOF\n"
DOCX_BYTES = b"PK\x03\x04fake-docx" + b"0" * 2048


# --------------------------------------------------------------------------- #
# 桩件
# --------------------------------------------------------------------------- #
class _Rows(list):
    """`ScalarResult` 的最小替身。"""

    def all(self) -> list[Any]:
        return list(self)

    def first(self) -> Any:
        return self[0] if self else None


class _Session:
    """最小会话桩：`get` / `scalars` / `execute`。

    `scalars()` 按 `Select` 的**首列实体**分派：查 `ArchiveMember` 返回空（本文件不涉及
    成员），其余返回 `items`（材料行）。`get()` 返回 `archive`（`_load_entry` 用它）。
    """

    def __init__(self, *, archive: Any = None, items: list[Any] | None = None) -> None:
        self.archive = archive
        self.items = items or []
        self.writes = 0

    async def get(self, model: Any, pk: Any, **kwargs: Any) -> Any:
        name = getattr(model, "__name__", "")
        if name == "Archive":
            return self.archive
        return None

    async def scalars(self, *args: Any, **kwargs: Any) -> _Rows:
        from app.models.archive import ArchiveMember

        entity = None
        stmt = args[0] if args else None
        try:
            desc = getattr(stmt, "column_descriptions", None) or []
            if desc:
                entity = desc[0].get("entity")
        except Exception:  # pragma: no cover - 桩的兜底
            entity = None
        if entity is ArchiveMember:
            return _Rows([])
        return _Rows(self.items)

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        return _Rows([])

    def add(self, obj: Any) -> None:  # pragma: no cover - 出现即说明写了库
        self.writes += 1
        raise AssertionError("预览端点不得写库（不产持久化 PDF）")

    async def flush(self) -> None:  # pragma: no cover
        self.writes += 1
        raise AssertionError("预览端点不得 flush")


def _principal(user_id: int = 41) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
        is_super=False,
        data_scope=DataScope.DEPARTMENT,
    )


def _item(
    *,
    form_id: int | None = None,
    form_instance_id: int | None = None,
    title: str = "结题报告",
    **overrides: Any,
) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": ENTRY_ID,
        "archive_id": 701,
        "user_id": 41,
        "form_id": form_id,
        "form_instance_id": form_instance_id,
        "status": "submitted",
        "submitted_at": None,
        "title": title,
        "year": 2026,
        "term": None,
        "college_id": 1,
        "department_id": 3,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _attachment(
    *,
    att_id: int = ATTACHMENT_ID,
    file_name: str = "结题报告.docx",
    file_size: int = 4096,
    storage_path: str = STORAGE_PATH,
    created_at: str = "2026-10-18 10:00:00",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=att_id,
        maintenance_item_id=ENTRY_ID,
        file_name=file_name,
        file_size=file_size,
        storage_path=storage_path,
        created_at=created_at,
        deleted_at=None,
    )


class _Storage:
    """存储驱动替身：只缓存、只读，`put_stream` 一律报错。"""

    def __init__(self, payload: bytes = PDF_BYTES) -> None:
        self.payload = payload
        self.opened: list[str] = []
        self.puts = 0
        #: 模拟「DB 有附件行、存储对象丢了」：`exists()` 返回 False
        self.exists_result = True

    def open_stream(
        self, key: str, offset: int = 0, length: int | None = None
    ) -> Any:
        self.opened.append(key)
        return iter([self.payload])

    def exists(self, key: str) -> bool:
        return self.exists_result

    def put_stream(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
        self.puts += 1
        raise AssertionError("预览不得写存储对象")


class _Redis:
    """假 Redis：`get` / `set(ex=)`，够 `pdf_render_cache` 用。"""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.sets = 0

    async def get(self, key: str) -> bytes | None:
        return self.data.get(key)

    async def set(self, key: str, value: bytes, ex: int | None = None) -> None:
        self.data[key] = value
        self.sets += 1


# --------------------------------------------------------------------------- #
# fixture：一次装好会话 / 存储 / Redis / 转换
# --------------------------------------------------------------------------- #
@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """把外部依赖全部换成桩，并把 `get_material_file` 换成直接返回附件。"""

    from app.core.storage_drivers import get_storage_driver

    session = _Session(archive=SimpleNamespace(id=701))
    storage = _Storage()
    redis = _Redis()
    calls: dict[str, int] = {"office": 0, "image": 0, "text": 0, "validate": 0, "pages": 0}
    state: dict[str, Any] = {"row": _attachment(), "pages": 3, "convert_error": None}

    async def fake_get_material_file(
        session_: Any, *, principal: Any, entry_id: int
    ) -> Any:
        row = state["row"]
        if state.get("deny"):
            raise BusinessError(
                ErrorCode.DATA_SCOPE_DENIED, "超出数据范围，无法查看该材料", status_code=403
            )
        if state.get("missing"):
            raise BusinessError(ErrorCode.FILE_NOT_FOUND, "该材料还没有上传文件", status_code=404)
        if getattr(row, "online_form", False):
            raise BusinessError(
                ErrorCode.INVALID_PARAMETER,
                "在线表格材料没有正文文件，请在填报页查看内容",
                status_code=400,
            )
        return row

    def fake_validate_pdf(path: Path, **kwargs: Any) -> int | None:
        calls["validate"] += 1
        if not path.is_file():
            raise conversion_engine.ConversionError(
                ErrorCode.FILE_CONVERSION_FAILED, "转换输出不存在"
            )
        return state["pages"]

    def _maybe_fail() -> None:
        err = state["convert_error"]
        if err is not None:
            raise err

    def fake_convert_office(source: Path, target: Path, *, timeout: int) -> None:
        calls["office"] += 1
        _maybe_fail()
        target.write_bytes(PDF_BYTES)

    def fake_convert_image(source: Path, target: Path, **kwargs: Any) -> Any:
        calls["image"] += 1
        _maybe_fail()
        target.write_bytes(PDF_BYTES)
        return conversion_engine.ImageMeta(width=10, height=10, frames=1)

    def fake_convert_text(source: Path, target: Path) -> None:
        calls["text"] += 1
        _maybe_fail()
        target.write_bytes(PDF_BYTES)

    def fake_count_pages(path: Path) -> tuple[int | None, str | None]:
        calls["pages"] += 1
        return state["pages"], None

    assert get_storage_driver is not None  # 仅为保持导入不被 ruff 判为无用
    monkeypatch.setattr(archive_entry_service, "get_material_file", fake_get_material_file)
    # 服务模块里 `from ... import get_storage_driver` 是值导入 → 打本模块的名字
    monkeypatch.setattr(
        material_preview_service, "get_storage_driver", lambda *a, **k: storage, raising=False
    )
    monkeypatch.setattr(pdf_render_cache, "get_redis_bytes", lambda *a, **k: redis)
    monkeypatch.setattr(conversion_engine, "convert_office", fake_convert_office)
    monkeypatch.setattr(conversion_engine, "convert_image", fake_convert_image)
    monkeypatch.setattr(conversion_engine, "convert_text", fake_convert_text)
    monkeypatch.setattr(conversion_engine, "validate_pdf", fake_validate_pdf)
    monkeypatch.setattr(conversion_engine, "count_pages", fake_count_pages)
    pdf_render_cache.reset_render_state()

    return SimpleNamespace(
        session=session,
        storage=storage,
        redis=redis,
        calls=calls,
        state=state,
        principal=_principal(),
    )


async def _render(env: SimpleNamespace, entry_id: int = ENTRY_ID) -> tuple[bytes, str, bool]:
    return await material_preview_service.render_material_preview_pdf(
        env.session, principal=env.principal, entry_id=entry_id
    )


# --------------------------------------------------------------------------- #
# 1) 原始 PDF：直读，不调任何转换器
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_direct_pdf_is_returned_without_conversion(env: SimpleNamespace) -> None:
    env.state["row"] = _attachment(file_name="扫描件.pdf", storage_path="a/b.pdf")
    env.storage.payload = PDF_BYTES

    data, name, hit = await _render(env)

    assert data == PDF_BYTES, "原始 PDF 必须原样返回（不做无谓往返）"
    assert name == "扫描件.pdf"
    assert hit is False
    assert env.calls["office"] == env.calls["image"] == env.calls["text"] == 0


# --------------------------------------------------------------------------- #
# 2) DOCX：转换一次；第二次命中缓存
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_docx_converts_once_then_hits_cache(env: SimpleNamespace) -> None:
    _, name, hit1 = await _render(env)
    assert name == "结题报告.pdf", "下载名用材料名换扩展名"
    assert env.calls["office"] == 1
    assert hit1 is False

    data2, _, hit2 = await _render(env)
    assert data2 == PDF_BYTES
    assert hit2 is True, "同一份文件第二次必须命中缓存"
    assert env.calls["office"] == 1, "命中缓存不得再跑 soffice"
    assert len(env.redis.data) == 1


# --------------------------------------------------------------------------- #
# 3) XLSX / PPTX 与 DOCX 同一条 Office 通路
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("file_name", "expected_name"),
    [
        ("成绩单.xlsx", "成绩单.pdf"),
        ("答辩汇报.pptx", "答辩汇报.pdf"),
        ("旧版说明.doc", "旧版说明.pdf"),
        ("老模板.xls", "老模板.pdf"),
        ("老幻灯片.ppt", "老幻灯片.pdf"),
    ],
)
async def test_office_family_goes_through_convert_office(
    env: SimpleNamespace, file_name: str, expected_name: str
) -> None:
    env.state["row"] = _attachment(file_name=file_name)
    _, name, _ = await _render(env)
    assert env.calls["office"] == 1
    assert name == expected_name


# --------------------------------------------------------------------------- #
# 4) 图片 / 文本：走各自的转换入口
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize("file_name", ["照片.JPG", "截图.png", "动图.gif"])
async def test_image_goes_through_convert_image(env: SimpleNamespace, file_name: str) -> None:
    env.state["row"] = _attachment(file_name=file_name)
    await _render(env)
    assert env.calls["image"] == 1
    assert env.calls["office"] == 0


@pytest.mark.asyncio
async def test_text_goes_through_convert_text(env: SimpleNamespace) -> None:
    env.state["row"] = _attachment(file_name="说明.txt")
    await _render(env)
    assert env.calls["text"] == 1
    assert env.calls["office"] == 0


# --------------------------------------------------------------------------- #
# 5) 不支持的类型：415，且**不读存储**
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "file_name",
    ["材料包.zip", "归档.rar", "旧版.xlsm", "宏.docm", "宏.pptm", "无扩展名"],
)
async def test_unsupported_type_returns_415(env: SimpleNamespace, file_name: str) -> None:
    env.state["row"] = _attachment(file_name=file_name)

    with pytest.raises(BusinessError) as caught:
        await _render(env)

    assert caught.value.status_code == 415
    assert int(caught.value.code) == int(ErrorCode.FILE_TYPE_NOT_ALLOWED)
    assert caught.value.message == "该文件类型不支持在线预览，请下载原件"
    assert env.calls["office"] == 0
    assert env.storage.opened == [], "不支持的类型不该去读文件"
    assert env.redis.data == {}, "失败不写缓存"


# --------------------------------------------------------------------------- #
# 6) 在线表格材料：400（沿用 get_material_file 的判定）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_online_form_material_returns_400(env: SimpleNamespace) -> None:
    env.state["row"] = _attachment()
    env.state["row"].online_form = True

    with pytest.raises(BusinessError) as caught:
        await _render(env)

    assert caught.value.status_code == 400
    assert int(caught.value.code) == int(ErrorCode.INVALID_PARAMETER)


# --------------------------------------------------------------------------- #
# 7) 权限 / 不存在：403 / 404
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_out_of_scope_is_403(env: SimpleNamespace) -> None:
    env.state["deny"] = True
    with pytest.raises(BusinessError) as caught:
        await _render(env)
    assert caught.value.status_code == 403
    assert int(caught.value.code) == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_missing_file_is_404(env: SimpleNamespace) -> None:
    env.state["missing"] = True
    with pytest.raises(BusinessError) as caught:
        await _render(env)
    assert caught.value.status_code == 404
    assert int(caught.value.code) == int(ErrorCode.FILE_NOT_FOUND)


@pytest.mark.asyncio
async def test_storage_object_lost_is_404_not_422(env: SimpleNamespace) -> None:
    """**DB 有附件行、存储对象丢了** → 必须 404，而不是掉进通用 catch 变 422。

    这条与上面的 `test_missing_file_is_404` **不同**：那条测的是 service 层
    `get_material_file` 判定「还没有上传文件」，根本没读到存储；本条是行在、对象没了。
    """
    env.storage.exists_result = False

    with pytest.raises(BusinessError) as caught:
        await _render(env)

    assert caught.value.status_code == 404, "存储对象丢失必须是 404（与 material-file 同口径）"
    assert int(caught.value.code) == int(ErrorCode.FILE_NOT_FOUND)
    assert caught.value.message == "材料文件不存在"
    assert env.storage.opened == [], "对象不存在就不该去 open_stream"
    assert env.redis.data == {}, "失败不写缓存"


@pytest.mark.asyncio
async def test_storage_object_lost_does_not_run_soffice(env: SimpleNamespace) -> None:
    env.storage.exists_result = False
    with pytest.raises(BusinessError):
        await _render(env)
    assert env.calls["office"] == 0, "文件都没了，不该再起 soffice"
    assert env.calls["validate"] == 0


# --------------------------------------------------------------------------- #
# 8) 转换失败：422，**不写缓存**
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_conversion_failure_is_422_and_not_cached(env: SimpleNamespace) -> None:
    env.state["convert_error"] = conversion_engine.ConversionError(
        ErrorCode.FILE_CONVERSION_FAILED, "转换失败，请重试或改用更小的文件"
    )

    with pytest.raises(BusinessError) as caught:
        await _render(env)

    assert caught.value.status_code == 422
    assert int(caught.value.code) == int(ErrorCode.FILE_CONVERSION_FAILED)
    assert caught.value.message == "转换失败，请重试或改用更小的文件"
    assert env.redis.data == {}, "失败结果绝不能进缓存（否则用户永远看到失败）"

    # 修好之后再请求：能正常出图（说明上一次失败没留下坏缓存）
    env.state["convert_error"] = None
    data, _, hit = await _render(env)
    assert data == PDF_BYTES
    assert hit is False


@pytest.mark.asyncio
async def test_too_large_conversion_is_413(env: SimpleNamespace) -> None:
    env.state["convert_error"] = conversion_engine.ConversionError(
        ErrorCode.FILE_TOO_LARGE, "转换输出超过大小上限"
    )
    with pytest.raises(BusinessError) as caught:
        await _render(env)
    assert caught.value.status_code == 413
    assert int(caught.value.code) == int(ErrorCode.FILE_TOO_LARGE)


# --------------------------------------------------------------------------- #
# 9) 页数上限：超过 MATERIAL_PREVIEW_MAX_PAGES → 422
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_too_many_pages_is_422(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "MATERIAL_PREVIEW_MAX_PAGES", 5, raising=False)
    env.state["pages"] = 6

    with pytest.raises(BusinessError) as caught:
        await _render(env)

    assert caught.value.status_code == 422
    assert int(caught.value.code) == int(ErrorCode.PREVIEW_TOO_MANY_PAGES)
    assert caught.value.message == "文件页数过多，请下载原件"
    assert env.redis.data == {}, "超页数的结果不该进缓存"


@pytest.mark.asyncio
async def test_pages_unknown_does_not_block(env: SimpleNamespace) -> None:
    """解析器缺失（页数 None）必须放行 —— 不能把所有预览都拦死。"""
    env.state["pages"] = None
    data, _, _ = await _render(env)
    assert data == PDF_BYTES


# --------------------------------------------------------------------------- #
# 10) 并发：同一份文件只跑一次 soffice
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_concurrent_previews_convert_once(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """5 个请求同时预览同一份文件：`convert_office` 只允许跑一次。

    `get_or_render` 的「等闸 → 再查一次」保证这一点 —— 本用例是那条不变式的**行为**证据。
    """

    def blocking_office(source: Path, target: Path, *, timeout: int) -> None:
        env.calls["office"] += 1
        time.sleep(0.05)
        target.write_bytes(PDF_BYTES)

    monkeypatch.setattr(conversion_engine, "convert_office", blocking_office)

    results = await asyncio.gather(*[_render(env) for _ in range(5)])

    assert env.calls["office"] == 1, "并发 5 个请求只允许跑一次 soffice"
    assert all(data == PDF_BYTES for data, _, _ in results)
    assert [hit for _, _, hit in results].count(True) == 4, "后到者应命中缓存"


# --------------------------------------------------------------------------- #
# 11) 缓存 key：覆盖 attachment.id + 内容快照
# --------------------------------------------------------------------------- #
def test_cache_key_covers_all_render_inputs() -> None:
    base = material_preview_service.build_preview_key(_attachment())

    assert material_preview_service.build_preview_key(_attachment()) == base
    assert base.startswith(pdf_render_cache.CACHE_PREFIX)

    # 任一输入变化都必须换 key
    variants = [
        _attachment(att_id=ATTACHMENT_ID + 1),  # 换了文件（新附件行）
        _attachment(storage_path="attachments/2026/10/other.docx"),
        _attachment(file_size=9999),
        _attachment(created_at="2026-10-18 11:00:00"),
        _attachment(file_name="结题报告.pdf"),  # 扩展名进了 key
    ]
    keys = {material_preview_service.build_preview_key(v) for v in variants}
    assert len(keys) == len(variants)
    assert base not in keys


def test_cache_key_kind_is_material_preview() -> None:
    from app.services import pdf_render_cache as cache

    key = material_preview_service.build_preview_key(_attachment())
    expected = cache.build_render_key(
        kind="material-preview",
        scope_id=ATTACHMENT_ID,
        version_id=None,
        content={
            "storage_path": STORAGE_PATH,
            "file_size": 4096,
            "uploaded_at": "2026-10-18 10:00:00",
            "ext": ".docx",
        },
        meta={"converter": "libreoffice", "version": 1},
    )
    assert key == expected


# --------------------------------------------------------------------------- #
# 12) 替换文件后预览跟着变（新 attachment id → 新 key → 重新渲染）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_replacing_file_changes_key_and_rerenders(env: SimpleNamespace) -> None:
    _, _, hit1 = await _render(env)
    assert hit1 is False
    assert env.calls["office"] == 1

    # 用户替换了正文文件：新附件行（id 变）、新存储路径、新大小
    env.state["row"] = _attachment(
        att_id=ATTACHMENT_ID + 100,
        storage_path="attachments/2026/10/replaced.docx",
        file_size=8192,
        created_at="2026-10-18 12:00:00",
    )
    _, _, hit2 = await _render(env)

    assert hit2 is False, "换了文件必须重新渲染，不能命中旧缓存"
    assert env.calls["office"] == 2


# --------------------------------------------------------------------------- #
# 13) 不产持久化 PDF / 不留临时文件
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_preview_writes_nothing_persistent(
    env: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """整个渲染过程中：不写库、不写存储、临时目录用完即删。"""

    import tempfile as _tempfile

    created: list[str] = []
    real_temporary_directory = _tempfile.TemporaryDirectory

    class _Tracking(_tempfile.TemporaryDirectory):  # type: ignore[misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["dir"] = str(tmp_path)
            super().__init__(*args, **kwargs)
            created.append(self.name)

        def cleanup(self) -> None:
            super().cleanup()

    monkeypatch.setattr(
        material_preview_service.tempfile, "TemporaryDirectory", _Tracking, raising=False
    )
    assert real_temporary_directory is not None

    await _render(env)

    assert created, "转换必须在临时目录里做"
    assert all(not Path(p).exists() for p in created), "临时目录必须随请求销毁"
    assert env.storage.puts == 0, "不得写存储对象"
    assert env.session.writes == 0, "不得写库"


def test_service_never_references_persistent_pdf_tables() -> None:
    """源码级守卫：服务里**不许**出现持久化 PDF 的三张表。

    只看代码（去掉注释与 docstring），避免「文档里提到表名」被误判。
    """
    import ast
    import inspect

    source = inspect.getsource(material_preview_service)
    tree = ast.parse(source)
    # 剥掉 docstring，只留可执行代码的字符串常量
    code_strings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                node.body = body[1:]
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            code_strings.append(node.value.lower())

    blob = "\n".join(code_strings)
    for forbidden in ("archive_file", "archive_version", "archive_form_pdf"):
        assert forbidden not in blob, f"预览不得涉及持久化 PDF（出现 {forbidden}）"


# --------------------------------------------------------------------------- #
# 14) 下载名
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("file_name", "expected"),
    [
        ("结题报告.docx", "结题报告.pdf"),
        ("报告 v2 .PDF", "报告 v2.pdf"),
        ("无扩展名", "无扩展名.pdf"),
        ("", f"材料 #{ENTRY_ID}.pdf"),
    ],
)
def test_download_name(file_name: str, expected: str) -> None:
    assert material_preview_service._pdf_download_name(
        file_name, entry_id=ENTRY_ID
    ) == expected


# --------------------------------------------------------------------------- #
# 15) preview_available：按扩展名判（不是「有没有文件」）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("file_name", "expected"),
    [
        ("报告.pdf", True),
        ("报告.PDF", True),
        ("报告.docx", True),
        ("成绩单.xlsx", True),
        ("汇报.pptx", True),
        ("照片.png", True),
        ("说明.txt", True),
        ("材料包.zip", False),
        ("归档.rar", False),
        ("宏.xlsm", False),
        (None, False),
        ("", False),
    ],
)
def test_preview_available_follows_extension(file_name: str | None, expected: bool) -> None:
    assert material_preview_service.preview_available_for(file_name) is expected


def test_list_review_materials_uses_extension_check() -> None:
    """`list_review_materials` 的能力位必须调 `preview_available_for`，不能只看有文件。"""
    import inspect

    raw = inspect.getsource(archive_entry_service.list_review_materials)
    assert "material_preview_service.preview_available_for(" in raw
    assert "attachment.file_name" in raw


# --------------------------------------------------------------------------- #
# 16) 端点契约（源码级 + 路由级）
# --------------------------------------------------------------------------- #
def test_route_is_registered() -> None:
    from app.api.v1.endpoints import archive_entries

    registered = {getattr(r, "path", "") for r in archive_entries.router.routes}
    assert "/archive-entries/{entry_id}/material-preview" in registered
    assert "/archive-entries/{entry_id}/material-file" in registered, "原下载端点必须保留"


def test_preview_endpoint_contract() -> None:
    import inspect

    from app.api.v1.endpoints import archive_entries

    raw = inspect.getsource(archive_entries.get_material_preview)
    assert "application/pdf" in raw
    assert "Content-Disposition" in raw
    assert "filename*=UTF-8''" in raw
    assert "inline" in raw
    assert "quote(" in raw, "中文文件名必须 URL 编码"
    assert "_view_checker" in raw, "权限必须与 get_material_file 同源（can_read_entry）"
    assert "render_material_preview_pdf" in raw


def test_download_endpoint_is_unchanged() -> None:
    """原下载端点保持不变：`octet-stream` + `attachment` + 原文件名。"""
    import inspect

    from app.api.v1.endpoints import archive_entries

    raw = inspect.getsource(archive_entries.get_material_file)
    assert "application/octet-stream" in raw
    assert "attachment" in raw
    assert "material-preview" not in raw, "下载端点不得掺入预览逻辑"
