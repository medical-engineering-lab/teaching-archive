# -*- coding: utf-8 -*-
"""维护档案「能不能再配一份」的唯一判据 —— 纯函数部分（Phase 165A）。

## 为什么需要它

现场：同一教师、同一张表，已经提交并归档过一份维护档案；再点「新增维护档案」，
要么没反应、要么只回一条 `skipped`，说不清为什么。

根因是判据一直挂在**错误的维度**上：

| 位置 | 当时判的是什么 | 后果 |
|---|---|---|
| `assignment_find_self()` | `user_id + form_id`，取 `id desc` 最新一条 | 含已归档的旧周期；也不看组织 |
| `create_assignments()` | `user_id + form_id + department_task_id` | 不看组织、不看档案状态 |
| `uq_maintenance_assignment` | `(department_task_id, user_id, form_id)` | 任务通道三列非空 → 第二条插不进去 |

三条叠起来：新周期既建不出来，也说不出原因。

## 正确的判据

业务事实是「**这位教师在这张表、这个组织下，有没有一份还能用的档案**」——

```text
maintenance_scope = (teacher_id, form_id, college_id, department_id)
```

- `year` / `term` **不进** scope（跨学年草稿是另一单，见 `docs/phase162-...` §7）；
- `form_id = None`（仅附件）按 `0` 参与比较（交给调用方归一，见 `normalize_form_id`）；
- 只适用于 `archive_type = MAINTENANCE`；
- **以档案状态为准，不以某条 `assignment` 是否 `cancelled` 为准** ——
  撤销只改了配置行状态、档案还在 `draft` 时，那份档案仍然是「手上有一份」。

## 本模块的边界

只有**判断**：纯函数、不查库、不写日志、不提交。

- 查询（哪几行算候选）在 `maintenance_repository.list_scope_candidates()`；
- 裁决入口 `maintenance_chain_service.find_blocking_maintenance_scope()` 把两者接起来。

这样「判据」可以脱离数据库测透（Phase 165A 的 31 例），而 SQL 只出现在仓库层。
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, TypeGuard

# --------------------------------------------------------------------------- #
# 状态集合（口径就写在这里，别在调用方另抄一份）
# --------------------------------------------------------------------------- #
#: 档案还「开着」的状态 —— 有其中任意一个，就不该再配一份。
OPEN_ARCHIVE_STATUSES: frozenset[str] = frozenset(
    {"draft", "submitted", "reviewing", "rejected"}
)

#: 档案已经「结束」的状态 —— 允许再来一轮（新周期档案）。
CLOSED_ARCHIVE_STATUSES: frozenset[str] = frozenset({"archived", "void"})

#: 材料还「没做完」的状态。挂在已结束档案上属于异常组合（见 `blocking_scope_reason`）。
UNFINISHED_ITEM_STATUSES: frozenset[str] = frozenset({"draft", "pending", "rejected"})

#: 仅附件的归一值：`form_id IS NULL` 与 `form_id = 0` 视为同一张「表」。
NO_FORM_KEY = 0


# --------------------------------------------------------------------------- #
# 文案（前端直接透出；测试按字面钉住 —— 改文案必须同步改测试）
# --------------------------------------------------------------------------- #
REASON_NO_ARCHIVE = "该教师该表已有未完成的维护配置（尚未建档）"
REASON_OPEN_ARCHIVE = "该教师在当前学院/教研室下已有未完成的该表档案"
REASON_CLOSED_BUT_UNFINISHED = "档案已归档但仍有未完成材料，请先修复"
REASON_UNKNOWN_STATUS = "当前档案状态异常，不能重复配置"


def normalize_form_id(form_id: int | None) -> int:
    """仅附件档案（`form_id IS NULL`）与 `form_id=0` 归一 —— scope 比较必须稳定。"""
    return NO_FORM_KEY if form_id is None else int(form_id)


@dataclass(frozen=True)
class MaintenanceScopeHit:
    """命中的那一行「已有档案」。字段都是给提示文案 / 排障用的，不参与判断。

    例外是 `assignment_status`：它参与 `is_healthy_in_progress()` 的裁决 ——
    「配置已撤销但档案还开着」是历史遗留的坏账（Phase 163 之后撤销等于全删，
    不会再有这种组合），报 `blocked` 而不是 `skipped`，免得用户以为「它还在正常维护中」。
    """

    archive_id: int | None
    archive_status: str | None
    archive_no: str | None = None
    item_id: int | None = None
    item_status: str | None = None
    deadline: dt.date | None = None
    deleted: bool = False
    assignment_status: str | None = None


def blocking_scope_reason(
    *,
    archive_id: int | None,
    archive_status: str | None,
    item_status: str | None,
    archive_deleted: bool = False,
) -> str | None:
    """**唯一判据**：返回 `None` = 允许新建；返回字符串 = 拦住的原因。

    判断顺序（顺序本身就是口径，别调换）：

    1. 档案已软删 / 已物理删 → 放行（那份档案不算数了）；
    2. 有配置但**没档案**（`archive_id is None`）→ 拦住 —— 手上有一份还没建档的；
    3. 档案 `archived` / `void` →
       - 材料还没做完（`draft/pending/rejected`）→ 拦住（异常组合，先修复）；
       - 否则 → **放行**（上一轮结束了，可以开新周期）；
    4. 档案 `draft` / `submitted` / `reviewing` / `rejected` → 拦住；
    5. 其它（`completed` / 未知值）→ 拦住（不敢判就说不清，别放过去）。

    第 4 步为什么把 `rejected` 也算「开着」：被打回的材料人还在改，仍算「手上有一份」；
    这时再配一份，教师会同时看到两条同一张表的待办，谁也不知道该填哪个。
    """
    if archive_deleted:
        return None
    if archive_id is None:
        return REASON_NO_ARCHIVE

    status = str(archive_status or "")
    if status in CLOSED_ARCHIVE_STATUSES:
        if str(item_status or "") in UNFINISHED_ITEM_STATUSES:
            return REASON_CLOSED_BUT_UNFINISHED
        return None
    if status in OPEN_ARCHIVE_STATUSES:
        return REASON_OPEN_ARCHIVE
    return REASON_UNKNOWN_STATUS


def is_blocking(hit: MaintenanceScopeHit | None) -> TypeGuard[MaintenanceScopeHit]:
    """`find_blocking_maintenance_scope()` 直接返回 `hit | None` 时，用它判「要不要停」。

    注意 `hit is not None` **不等于**「拦住了」（可能命中一条已归档的档案 = 放行），
    所以调用方一律走这个函数，不要自己写 `if hit:`。

    返回类型是 `TypeGuard`：`if is_blocking(hit):` 之后 `hit` 就被收窄成非 `None`
    （拦住了必然命中了一条），调用方不必再补一句 `hit is not None` ——
    那句话读起来像是判据本身，正是本函数要避免的误解。
    """
    if hit is None:
        return False
    return (
        blocking_scope_reason(
            archive_id=hit.archive_id,
            archive_status=hit.archive_status,
            item_status=hit.item_status,
            archive_deleted=hit.deleted,
        )
        is not None
    )


def hit_reason(hit: MaintenanceScopeHit) -> str | None:
    """把 `hit` 翻译成拦截原因（`None` = 这条命中的其实放行）。"""
    return blocking_scope_reason(
        archive_id=hit.archive_id,
        archive_status=hit.archive_status,
        item_status=hit.item_status,
        archive_deleted=hit.deleted,
    )


def is_healthy_in_progress(hit: MaintenanceScopeHit | None) -> bool:
    """命中的是「**正常在办**」还是「旧账异常」。

    决定前端看到 `skipped`（已有待维护，别重复建）还是 `blocked`（旧账结束了/坏掉了，得另说）：

    - 档案 `draft` + 材料 `pending/draft/rejected` → 正常在办 → `skipped`；
    - 还没建档（`archive_id is None`）但材料在 `pending/draft/rejected` → 也算正常在办；
    - **配置已 `cancelled`** → 不算正常在办（历史坏账：撤销过但档案没删干净，Phase 163
      之后不会再产生这种组合）→ `blocked`；
    - 其余（`submitted` / `reviewing` / `rejected` 档案、已归档但材料没做完、未知状态）
      → `blocked`，因为「已经在路上」和「这单已经不能动了」对用户是两件事。
    """
    if hit is None:
        return False
    if str(hit.assignment_status or "") == "cancelled":
        return False
    if str(hit.item_status or "") not in UNFINISHED_ITEM_STATUSES:
        return False
    if hit.archive_id is None:
        return True
    return str(hit.archive_status or "") == "draft"


#: 命中项之间的优先级 —— 数值越小越优先被报出来。
#:
#: 顺序照 `blocking_scope_reason` 的判断顺序走：先「还开着的档案」（最像是用户以为的那一份），
#: 再看「有配置没建档」，然后才是「已归档但材料没做完」这种异常组合，最后是未知状态。
_PRIORITY = {"open": 0, "no_archive": 1, "closed_unfinished": 2, "unknown": 3}


def hit_priority(hit: MaintenanceScopeHit) -> int:
    """排序用：命中项越「该被优先报出来」，数值越小（同名档多次命中时取最小那条）。"""
    if hit.deleted:
        return 99
    if hit.archive_id is None:
        return _PRIORITY["no_archive"]
    status = str(hit.archive_status or "")
    if status in OPEN_ARCHIVE_STATUSES:
        return _PRIORITY["open"]
    if status in CLOSED_ARCHIVE_STATUSES:
        return _PRIORITY["closed_unfinished"]
    return _PRIORITY["unknown"]


def pick_blocking_hit(
    hits: Iterable[MaintenanceScopeHit],
) -> MaintenanceScopeHit | None:
    """从一批候选里挑「最该被报出来的挡路项」；一条都不挡就 `None`。

    Phase 171：`find_blocking_maintenance_scope()` 原本把这 8 行写在函数体里，
    批量配置器要一次算 80+ 张表，只能先把候选**按表分组**捞回来、再逐组问判据。
    为了不出现第二份判据，这里把它抽成纯函数，两处共用：

    - 单表入口（下发配置）→ `list_scope_candidates()` + 本函数；
    - 批量入口（配置器快照）→ `list_scope_candidates_by_org()` + 按 `form_id` 分组
      + 本函数。

    `hit_priority` 只对**真的挡路**的命中项有意义，所以先过 `hit_reason` 再比优先级。
    """
    best: tuple[int, MaintenanceScopeHit] | None = None
    for hit in hits:
        if hit_reason(hit) is None:
            continue
        rank = hit_priority(hit)
        if best is None or rank < best[0]:
            best = (rank, hit)
    return best[1] if best is not None else None


# --------------------------------------------------------------------------- #
# Phase 171：配置器快照的状态口径
# --------------------------------------------------------------------------- #
STATUS_UNCONFIGURED = "UNCONFIGURED"
STATUS_IN_PROGRESS = "IN_PROGRESS"
STATUS_FINALIZED_NOT_ARCHIVED = "FINALIZED_NOT_ARCHIVED"
STATUS_ARCHIVED = "ARCHIVED"
STATUS_VOID = "VOID"
STATUS_BLOCKED_DATA = "BLOCKED_DATA"

#: 已提交 / 审核中：材料不再由教师改，等归档。
_FINALIZED_ARCHIVE_STATUSES: frozenset[str] = frozenset({"submitted", "reviewing"})

_IN_PROGRESS_REASON = "该表已有在办维护档案，无需重复配置"
_FINALIZED_REASON = "该表已有未归档的维护档案，归档后再配置新周期"


@dataclass(frozen=True)
class ConfigOptionState:
    """配置器里一张表的可配置状态（Phase 171）。"""

    status: str
    can_select: bool
    blocked_reason: str | None


def config_option_state(
    *,
    blocking: MaintenanceScopeHit | None,
    latest: MaintenanceScopeHit | None = None,
) -> ConfigOptionState:
    """把「挡路项 + 最新一条档案」映射成配置器的六态（Phase 171）。

    参数口径：

    - `blocking`：`pick_blocking_hit()` 的结果（`None` = 这个 scope 可以再配一份）；
    - `latest`：该 scope 下**最新的一条**候选（只在没有挡路项时用来看上一轮是
      已归档还是已作废，让前端能显示「上一轮已归档」而不是「从未配置」）。

    映射表（`blocking` 非空时按 `blocking_scope_reason` 的原因分派，**不新增判据**）：

    | 原因 | 材料 / 档案 | 状态 |
    |---|---|---|
    | `NO_ARCHIVE` | 材料 draft/pending/rejected | `IN_PROGRESS` |
    | `NO_ARCHIVE` | 材料已定稿（finalized） | `FINALIZED_NOT_ARCHIVED` |
    | `NO_ARCHIVE` | 材料已取消 / 状态缺失 | `BLOCKED_DATA` |
    | `OPEN_ARCHIVE` | 档案 submitted/reviewing | `FINALIZED_NOT_ARCHIVED` |
    | `OPEN_ARCHIVE` | 档案 draft/rejected | `IN_PROGRESS` |
    | `CLOSED_BUT_UNFINISHED` / `UNKNOWN` | — | `BLOCKED_DATA`（原因原样透出） |

    `ARCHIVED` / `VOID` **可选** —— 与 `blocking_scope_reason`「上一轮结束了就可以开
    新周期」完全一致；前端据此允许勾选，提交时后端仍会再判一次。
    """
    if blocking is not None:
        reason = hit_reason(blocking)
        if reason is None:
            # 传进来的其实是「放行」的命中（已归档 / 软删）：按没有挡路项处理，
            # 不要落到下面的 OPEN_ARCHIVE 兜底分支里去（那是给 open 档案用的）。
            blocking = None
        elif reason in (REASON_CLOSED_BUT_UNFINISHED, REASON_UNKNOWN_STATUS):
            return ConfigOptionState(STATUS_BLOCKED_DATA, False, reason)
        elif reason == REASON_NO_ARCHIVE:
            item_status = str(blocking.item_status or "")
            if item_status in UNFINISHED_ITEM_STATUSES:
                return ConfigOptionState(STATUS_IN_PROGRESS, False, _IN_PROGRESS_REASON)
            if item_status == "finalized":
                # 材料定稿了但还没建档：等建档 / 归档，不能再配一份
                return ConfigOptionState(
                    STATUS_FINALIZED_NOT_ARCHIVED, False, _FINALIZED_REASON
                )
            # 材料已取消 / 状态缺失还没建档 —— 不是「在办」，也不是「待归档」，
            # 按数据异常报出来（与 `blocking_scope_reason` 的 NO_ARCHIVE 拦截一致）。
            return ConfigOptionState(STATUS_BLOCKED_DATA, False, reason)
        # 只剩 REASON_OPEN_ARCHIVE
        elif str(blocking.archive_status or "") in _FINALIZED_ARCHIVE_STATUSES:
            return ConfigOptionState(
                STATUS_FINALIZED_NOT_ARCHIVED, False, _FINALIZED_REASON
            )
        else:
            return ConfigOptionState(STATUS_IN_PROGRESS, False, _IN_PROGRESS_REASON)

    if latest is not None and not latest.deleted:
        status = str(latest.archive_status or "")
        if status == "archived":
            return ConfigOptionState(STATUS_ARCHIVED, True, None)
        if status == "void":
            return ConfigOptionState(STATUS_VOID, True, None)
    return ConfigOptionState(STATUS_UNCONFIGURED, True, None)


def blocking_detail(
    *, user_id: int, form_id: int | None, hit: MaintenanceScopeHit
) -> dict[str, Any]:
    """`blocked_details` 的一条 —— 文案 + 足够的排障字段（档案号 / 状态 / 截止）。

    `deadline` 是 `date`，序列化成 ISO 字符串交给前端直接显示（FastAPI 下游还有一层
    `jsonable_encoder`，但显式处理能保证「没截止时间」就是 `None` 而不是空串）。
    """
    return {
        "user_id": int(user_id),
        "form_id": form_id,
        "reason": hit_reason(hit),
        "archive_id": hit.archive_id,
        "archive_status": hit.archive_status,
        "archive_no": hit.archive_no,
        "deadline": hit.deadline.isoformat() if hit.deadline else None,
    }


__all__ = [
    "CLOSED_ARCHIVE_STATUSES",
    "STATUS_ARCHIVED",
    "STATUS_BLOCKED_DATA",
    "STATUS_FINALIZED_NOT_ARCHIVED",
    "STATUS_IN_PROGRESS",
    "STATUS_UNCONFIGURED",
    "STATUS_VOID",
    "ConfigOptionState",
    "MaintenanceScopeHit",
    "NO_FORM_KEY",
    "OPEN_ARCHIVE_STATUSES",
    "REASON_CLOSED_BUT_UNFINISHED",
    "REASON_NO_ARCHIVE",
    "REASON_OPEN_ARCHIVE",
    "REASON_UNKNOWN_STATUS",
    "UNFINISHED_ITEM_STATUSES",
    "blocking_detail",
    "blocking_scope_reason",
    "config_option_state",
    "hit_priority",
    "hit_reason",
    "is_blocking",
    "is_healthy_in_progress",
    "normalize_form_id",
    "pick_blocking_hit",
]
