"""短期预览/打印票据：HMAC-SHA256 签名的紧凑令牌。

载荷字段（与 `docs/file-storage.md` §7.3 一致）：

`file_id + archive_id + version_id + user_id + action + exp + nonce`

- TTL 取系统配置 `security.preview_ticket_ttl`（默认 120 秒），签发即固定，使用后不延长。
- 票据**绑定单文件与单动作**：跨文件、跨动作、过期、篡改一律拒绝。
- 撤销依赖短 TTL 自然失效；nonce 字段预留后续黑名单方案。
- 密钥复用 `JWT_SECRET`（仅服务端持有，绝不返回给客户端）。
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Any

from app.core.config import get_settings
from app.core.errors import BusinessError, ErrorCode

TICKET_ACTION_PREVIEW = "preview"
TICKET_ACTION_PRINT = "print"
VALID_ACTIONS = frozenset({TICKET_ACTION_PREVIEW, TICKET_ACTION_PRINT})

_MAX_CLOCK_SKEW_SECONDS = 0  # 票据 exp 由服务端签发，不做时钟偏移宽限


@dataclass(frozen=True)
class TicketPayload:
    """票据载荷。`version_id` 可为 None（绑定当前版本语义时由签发方决定）。"""

    file_id: int
    archive_id: int
    version_id: int | None
    user_id: int
    action: str
    expires_at: int
    nonce: str


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _secret() -> bytes:
    return get_settings().JWT_SECRET.encode("utf-8")


def _sign(body: str) -> str:
    digest = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(digest)


def issue_ticket(
    *,
    file_id: int,
    archive_id: int,
    version_id: int | None,
    user_id: int,
    action: str,
    ttl_seconds: int,
    now: dt.datetime | None = None,
) -> tuple[str, TicketPayload]:
    """签发票据，返回 (令牌, 载荷)。TTL 由调用方从系统配置读取。"""
    if action not in VALID_ACTIONS:
        raise BusinessError(ErrorCode.BAD_REQUEST, "未知的票据动作", status_code=400)
    moment = now or dt.datetime.now(tz=dt.UTC)
    expires_at = int(moment.timestamp()) + max(int(ttl_seconds), 1)
    payload = TicketPayload(
        file_id=int(file_id),
        archive_id=int(archive_id),
        version_id=None if version_id is None else int(version_id),
        user_id=int(user_id),
        action=action,
        expires_at=expires_at,
        nonce=secrets.token_urlsafe(8),
    )
    body = _b64encode(
        _canonical(
            {
                "act": payload.action,
                "aid": payload.archive_id,
                "exp": payload.expires_at,
                "fid": payload.file_id,
                "n": payload.nonce,
                "uid": payload.user_id,
                "vid": payload.version_id,
            }
        )
    )
    return f"{body}.{_sign(body)}", payload


def _decode(token: str) -> TicketPayload:
    if not token or token.count(".") != 1:
        raise ValueError("票据格式不合法")
    body, signature = token.split(".", 1)
    expected = _sign(body)
    if not hmac.compare_digest(signature, expected):
        raise ValueError("票据签名不匹配")
    data = json.loads(_b64decode(body))
    return TicketPayload(
        file_id=int(data["fid"]),
        archive_id=int(data["aid"]),
        version_id=None if data.get("vid") is None else int(data["vid"]),
        user_id=int(data["uid"]),
        action=str(data["act"]),
        expires_at=int(data["exp"]),
        nonce=str(data["n"]),
    )


def verify_ticket(
    token: str,
    *,
    file_id: int,
    action: str | None = None,
    now: dt.datetime | None = None,
) -> TicketPayload:
    """校验票据：签名、过期、动作与文件绑定；失败统一 403 `PREVIEW_TICKET_INVALID_OR_EXPIRED`。

    `action=None` 表示接受任意已知动作（内容接口同时服务预览与打印票据）。
    """
    invalid = BusinessError(
        ErrorCode.PREVIEW_TICKET_INVALID_OR_EXPIRED,
        "预览票据无效或已过期",
        status_code=403,
    )
    try:
        payload = _decode(token)
    except Exception as exc:  # noqa: BLE001 - 任何解析失败都视为无效票据
        raise invalid from exc

    moment = now or dt.datetime.now(tz=dt.UTC)
    if payload.expires_at < int(moment.timestamp()) - _MAX_CLOCK_SKEW_SECONDS:
        raise invalid
    if payload.action not in VALID_ACTIONS:
        raise invalid
    if action is not None and payload.action != action:
        raise invalid
    if payload.file_id != int(file_id):
        raise invalid
    return payload


def ttl_from_config(value: Any, *, default: int = 120) -> int:
    """把系统配置值转为票据 TTL 秒数，钳制在 [30, 300]。"""
    try:
        ttl = int(value)
    except (TypeError, ValueError):
        ttl = default
    return max(30, min(ttl, 300))
