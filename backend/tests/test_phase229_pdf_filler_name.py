# -*- coding: utf-8 -*-
"""Phase 229（2026-11-20 用户反馈）：**教师填完表，「填表人」要落上这位老师的姓名**。

用户贴的是归档件预览截图：表 T07 硕士生导师、学年 2027-2028、教研室 信息系统教研室，
内容已填（张三 / 1990-1-1 / 副教授 …），但页脚落款是 `填表人：—`。

根因不是「没查人」，而是**同一份 meta 组装被写了两遍、已经漂移**：

- `generate_pdf`（审核后落归档件）那条带档案级回落（`archive.responsible_user_id or uploader_id`）；
- `assemble_render_inputs`（**预览 / 下载 / 历史版本**全走这条）只认
  `instance.member_user_id` 与维护项负责人；
- 项目档案两者都为空（`member_user_id` 常为 NULL、`item` 为 None）→ `responsible_id = 0`
  → 姓名空 → 落款「—」。

修法：抽出 `resolve_filler()` 作为**唯一回落链**，两条路径都调它。

本文件锁两件事：
1. 回落链的顺序（越靠前越接近「真正把表填出来的人」）与各档兜底；
2. 两条渲染路径**不得再各写一套** meta 组装。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.services import form_pdf_service as fps

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


SERVICE = _read("backend/app/services/form_pdf_service.py")


def _func(text: str, name: str) -> str:
    """按缩进取出一个顶层函数（含函数体）；多行签名的收尾 `)` 一并放行。"""
    head = text.index(f"async def {name}(") if f"async def {name}(" in text else text.index(
        f"def {name}("
    )
    body: list[str] = []
    for index, line in enumerate(text[head:].splitlines()):
        if index > 0 and line.strip() and not line.startswith((" ", "\t", ")")):
            break
        body.append(line)
    return "\n".join(body)


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
class _StubSession:
    """只实现 `session.get(Archive, id)` —— `resolve_filler` 只用这一个会话能力。"""

    def __init__(self, archive: Any | None = None) -> None:
        self._archive = archive

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002 - 桩不需要真表
        return self._archive


USERS: dict[int, tuple[str, str | None]] = {
    179: ("079054", "邢开原"),
    180: ("079055", None),  # 账号没填真名 → 应回落到 username
    35: ("院系管理员", "院系管理员A"),
}


@pytest.fixture(autouse=True)
def _stub_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_labels(session: Any, ids: list[int]) -> dict[int, tuple[str, str | None]]:
        return {int(i): USERS[int(i)] for i in ids if int(i) in USERS}

    monkeypatch.setattr(fps.user_repository, "user_labels", fake_labels)


def _instance(**kwargs: Any) -> SimpleNamespace:
    base = {
        "id": 146,
        "archive_id": 1061,
        "member_user_id": None,
        "created_by": 35,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- #
# 1) 回落链
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_updated_by_wins_over_everything() -> None:
    """最后一次保存内容的人 = 真正填表的人，优先级最高。"""
    instance = _instance(member_user_id=180)
    item = SimpleNamespace(responsible_user_id=35)
    data = SimpleNamespace(updated_by=179)
    archive = SimpleNamespace(responsible_user_id=35, uploader_id=35)

    uid, name = await fps.resolve_filler(
        _StubSession(archive), instance=instance, item=item, data=data
    )
    assert uid == 179
    assert name == "邢开原"


@pytest.mark.asyncio
async def test_project_archive_falls_back_to_responsible_user() -> None:
    """**用户报的那个场景**：项目档案没有维护项、`member_user_id` 为空、内容还没落库。

    修之前这条链在第 2 步就断了 → 落款「—」；现在要落到档案负责人（= 分配到的老师）。
    """
    instance = _instance(member_user_id=None)
    archive = SimpleNamespace(responsible_user_id=179, uploader_id=35)

    uid, name = await fps.resolve_filler(_StubSession(archive), instance=instance)
    assert (uid, name) == (179, "邢开原")


@pytest.mark.asyncio
async def test_member_user_id_beats_archive_owner() -> None:
    """协作人那份不能被负责人顶掉（2026-10-05 的老口径，别在重构里丢掉）。"""
    instance = _instance(member_user_id=180)
    archive = SimpleNamespace(responsible_user_id=179, uploader_id=35)

    uid, _name = await fps.resolve_filler(_StubSession(archive), instance=instance)
    assert uid == 180


@pytest.mark.asyncio
async def test_missing_real_name_falls_back_to_username() -> None:
    """账号没填真名时用登录名，不要又变成空。"""
    instance = _instance()
    archive = SimpleNamespace(responsible_user_id=180, uploader_id=35)

    uid, name = await fps.resolve_filler(_StubSession(archive), instance=instance)
    assert (uid, name) == (180, "079055")


@pytest.mark.asyncio
async def test_uploader_then_created_by_are_last_resorts() -> None:
    """负责人空 → 建档人；建档人也空 → 实例创建人（至少不打出「—」）。"""
    archive = SimpleNamespace(responsible_user_id=None, uploader_id=35)
    uid, name = await fps.resolve_filler(_StubSession(archive), instance=_instance())
    assert (uid, name) == (35, "院系管理员A")

    archive_none = SimpleNamespace(responsible_user_id=None, uploader_id=None)
    uid2, name2 = await fps.resolve_filler(
        _StubSession(archive_none), instance=_instance(created_by=179)
    )
    assert (uid2, name2) == (179, "邢开原")


@pytest.mark.asyncio
async def test_returns_empty_only_when_nobody_is_known() -> None:
    """全都取不到才返回空 —— 调用方据此渲染「—」。"""
    instance = SimpleNamespace(id=1, archive_id=None, member_user_id=None, created_by=None)
    uid, name = await fps.resolve_filler(_StubSession(None), instance=instance)
    assert (uid, name) == (0, "")


# --------------------------------------------------------------------------- #
# 2) 两条渲染路径都调它（不许再各写一套）
# --------------------------------------------------------------------------- #
def test_preview_path_uses_the_shared_resolver() -> None:
    body = _func(SERVICE, "assemble_render_inputs")
    assert "await resolve_filler(" in body
    assert "data=data" in body  # 必须把 data 传进去，否则 updated_by 用不上
    # 不许再自己拼回落链
    assert "member_user_id" not in body
    assert "responsible_user_id" not in body


def test_archive_pdf_path_uses_the_shared_resolver() -> None:
    body = _func(SERVICE, "generate_pdf")
    assert "await resolve_filler(" in body
    # 还是那条「落归档件」的路（`_insert_form_pdf`），没被误改成只渲染不落盘
    assert "_insert_form_pdf(" in body
    # 旧的那套三元回落链要彻底消失（否则又开始漂移）
    assert "archive.responsible_user_id or archive.uploader_id" not in body


def test_loader_passes_data_through() -> None:
    """`load_instance_render_inputs` 拿到 data 却忘记传，是这次 bug 的同类错误。"""
    body = _func(SERVICE, "load_instance_render_inputs")
    assert "data=data" in body


def test_revision_path_does_not_claim_latest_editor() -> None:
    """历史版本渲染不传 data —— `updated_by` 是"最后一次编辑者"，对旧版本是错的人。"""
    body = _func(SERVICE, "render_revision_pdf")
    assert "data=" not in body
