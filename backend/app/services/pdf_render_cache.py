"""渲染产物缓存 + 并发闸（Phase 129）。

背景（实测）：`docx` 生成 0.04s ｜ `soffice` 转换 5.14s ｜ 单次峰值 **221MB**；
生产可用内存约 **505MB** → **不能"每次现算"**，必须缓存 + 限并发。

本模块只做两件事，**不**知道"表单/材料"语义（那是 `form_pdf_service` 的事）：

1. **缓存**：key 由调用方按"全部渲染输入"构造（见 `build_render_key`）；
   值 = 原始 PDF 字节，存 Redis，TTL 默认 24h。命中/未命中都打日志（便于观察命中率）。
2. **并发闸**：进程内 `asyncio.Semaphore`。`MAX_CONCURRENT_SOFFICE` 默认 **1**
   （221MB × 1 + 后端常驻内存，安全落在 505MB 内；取 2 需 442MB，余量过小）。

⚠️ 不变式（写进 DR-008）：
- **key 必须覆盖全部渲染输入**（尤其 `content` 哈希）。漏掉任一输入 = "内容改了预览不变"，
  那是本批最严重的错。
- 若将来 uvicorn 加 `--workers` / replicas，本闸按**进程数**倍增（每进程各一份），
  届时应换跨进程闸（Redis 信号量）。

⚠️ Redis 必须用 **bytes 模式**客户端（`core.redis.get_redis_bytes`）——
默认客户端 `decode_responses=True` 会把 PDF 字节按 utf-8 解码后损坏。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.logging import get_logger
from app.core.redis import get_redis_bytes

logger = get_logger(__name__)

# 缓存命名空间带版本号：渲染口径变化（如模板规则调整）时**只需改这一处**即可整体失效。
# v2（Phase 174）：全文字体统一为宋体 —— 旧 key 下的 PDF 是旧字体，必须整体作废。
# v3（Phase 176）：富文本按块渲染（PDF 里不再有 `<h1>` 源码）+ 模板版面改为源 A4 page setup、
#   超高固定行高被收紧 —— 同一份 content 的产出版式变了，旧 PDF 必须整体作废。
# v4（Phase 177）：内容行改按**逐表总预算**收紧（表 38/77 这类多表叠加不再溢出），
#   表格宽度归一（不再出纸）—— 模板对象已重建，旧 key 下是旧版面。
CACHE_PREFIX = "tams:pdfrender:v4:"
# 建议 24h（用户裁决）。TTL 到点自动回收，不需要清理任务。
CACHE_TTL_SECONDS = 24 * 60 * 60
# 同时最多几个 soffice。实测单次峰值 221MB、可用 ~505MB → 1 最稳。
MAX_CONCURRENT_SOFFICE = 1

# 每个事件循环一份信号量：pytest 每个用例一个 loop，跨 loop 复用会误判。
_semaphores: dict[int, asyncio.Semaphore] = {}


def _get_semaphore() -> asyncio.Semaphore:
    """当前事件循环专属的信号量（懒建）。"""
    loop = asyncio.get_running_loop()
    semaphore = _semaphores.get(id(loop))
    if semaphore is None:
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_SOFFICE)
        _semaphores[id(loop)] = semaphore
    return semaphore


def reset_render_state() -> None:
    """测试用：丢弃全部信号量（含并发计数）。"""
    _semaphores.clear()


def _digest(payload: Any) -> str:
    """对任意 JSON 可序列化输入取稳定摘要（排序键，忽略 dict 顺序）。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_render_key(
    *,
    kind: str,
    scope_id: int,
    version_id: int | None,
    content: Any,
    meta: Any = None,
    manifest: Any = None,
) -> str:
    """构造缓存 key —— **覆盖全部影响渲染的输入**。

    参数：
    - `kind`：渲染种类（`form-instance` / `entry-attachment` …），防止不同渲染串味；
    - `scope_id`：主体标识（实例 id / 材料 id）；
    - `version_id`：表版本 id（附件清单无表则为 `None`）；
    - `content`：**内容快照**（必传）—— 其摘要进 key，是"内容改了预览跟着变"的根据；
    - `meta`：渲染用元信息（学年 / 学期 / 组织 / 填表人）；
    - `manifest`：附件清单（文件名 / 大小 / 上传人 / 时间）。

    ⚠️ 新增任何影响渲染的输入，**必须**同时加进来。
    """
    return CACHE_PREFIX + _digest(
        {
            "kind": kind,
            "scope_id": int(scope_id),
            "version_id": int(version_id) if version_id else None,
            "content": _digest(content if content is not None else {}),
            "meta": _digest(meta if meta is not None else {}),
            "manifest": _digest(manifest if manifest is not None else []),
        }
    )


async def cache_get(key: str) -> bytes | None:
    """读缓存；Redis 不可用时返回 None（降级为直接渲染，不阻断业务）。"""
    try:
        raw = await get_redis_bytes().get(key)
    except Exception as exc:  # noqa: BLE001 - 缓存故障不得阻断"看归档件"
        logger.warning("pdf_render_cache_get_failed", extra={"error": type(exc).__name__})
        return None
    if not raw:
        return None
    return bytes(raw)


async def cache_set(key: str, data: bytes) -> None:
    """写缓存；失败只记日志。"""
    try:
        await get_redis_bytes().set(key, data, ex=CACHE_TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pdf_render_cache_set_failed", extra={"error": type(exc).__name__})


async def render_guarded(render: Callable[[], Awaitable[bytes]]) -> bytes:
    """在并发闸内执行渲染（闸外调用会被排队）。"""
    async with _get_semaphore():
        return await render()


async def get_or_render(
    *,
    key: str,
    render: Callable[[], Awaitable[bytes]],
    log_extra: dict[str, Any] | None = None,
) -> tuple[bytes, bool]:
    """命中缓存直接返回；否则过闸渲染并回写缓存。

    返回 `(pdf_bytes, cache_hit)`。命中/未命中都打日志（观察命中率）。
    """
    extra = dict(log_extra or {})
    cached = await cache_get(key)
    if cached is not None:
        logger.info("pdf_render_cache_hit", extra={**extra, "key": key})
        return cached, True

    logger.info("pdf_render_cache_miss", extra={**extra, "key": key})
    async with _get_semaphore():
        # 等闸期间可能已被并发请求渲染并写入 → 再查一次，避免重复跑 soffice。
        cached = await cache_get(key)
        if cached is not None:
            logger.info("pdf_render_cache_hit", extra={**extra, "key": key, "after_wait": True})
            return cached, True
        data = await render()
        # ⚠️ 回写必须在**闸内**：否则「等闸 → 再查一次」有窗口期看不到刚渲染好的结果，
        # 同 key 的并发请求会各跑一遍 soffice（实测 5s / 221MB 一次，代价不可接受）。
        await cache_set(key, data)
    return data, False


__all__ = [
    "CACHE_PREFIX",
    "CACHE_TTL_SECONDS",
    "MAX_CONCURRENT_SOFFICE",
    "build_render_key",
    "cache_get",
    "cache_set",
    "get_or_render",
    "render_guarded",
    "reset_render_state",
]
