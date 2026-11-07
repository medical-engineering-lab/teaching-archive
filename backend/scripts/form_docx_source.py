"""权威 85 表 docx 的解析模块（Phase 22 模板库与字段抽取共用）。

纯函数、不依赖数据库；唯一的 docx 路径来自映射基准 `docs/archive-forms-mapping.md`。

## 事实基准（2026-10-23 复核，Phase 188 更正）

- docx 含 **82 个物理表格**；`19/21-1/38/77` 各有跨页延续表格 —— 但其中三处「延续」
  其实是**被并进来的下一张表**（表号写法异常，解析器没认出来），Phase 188 已拆开：

  | 物理表序号（0 基） | 原本误并入 | 真实归属 | 原文件写法 |
  |---|---|---|---|
  | 25 | 21-1 | **21-2** | `21-2  大学生创新基地科研项目一览`（缺「表」字） |
  | 42 | 38 | **40** | 上一段是「注：附教学任务书表39」，标题段是「同行专家评价制度」 |
  | 72 | 77 | **78** | 表号粘在「填表人：…… 日表78」段尾 |

- 拆分后唯一表号 **80 个**（含 `14`→`14-1` 别名），82 张物理表各归属一次：
  `19`(21,22) / `21-1`(24) / `21-2`(25) / `38`(41) / `40`(42) / `77`(70,71) / `78`(72)；
- 目录 81 项里 **只有 `39` 没有独立物理表**：38 的续页只用一句「注：附教学任务书表39」
  提到它，第 55 页那张物理表实为目录里的 40。39 继续作**逻辑表**（PDF 走合成版式）；
- docx 的「表14」经表头比对（姓名/职称/起止时间/培训和进修内容…）即目录的 **14-1**。

## 为什么不能只靠「段落开头正则」

前三处异常恰好各代表一种写法：缺「表」字、表号在正文句尾、**表号在备注里且是错的**。
正则放宽会把「注：附教学任务书表39」这种**正文引用**当成标签（Phase 22 的原始 bug 就是这么来的），
所以归属一律以 `SOURCE_TABLE_BINDINGS` 这份**可执行的真源**为准，正则只负责常规的 77 张。
`validate_physical_ownership()` 负责把「漏归属 / 重复归属 / 有表却算逻辑表」变成硬失败。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.table import Table

# 用户提供的权威 85 表 docx（原始模板源文件，永久保留、只读）
DEFAULT_SOURCE_DOCX = Path(r"D:\work\jaioxuedangan\教学档案纵表格式(85).docx")

# 段落开头的表号标签；正文句中引用（如「注：附教学任务书表39」）不匹配
_LABEL_RE = re.compile(r"^\s*表\s*(\d+(?:-\d+)?)\s*(?:[\s、.．_：（(]|$)")

# docx 表号 → 目录表号的显式别名（有表头比对依据，见模块 docstring）
DOCX_LABEL_ALIASES: dict[str, str] = {
    "14": "14-1",
}

#: **物理表归属真源**（Phase 188）。键 = 目录表号，值 = docx 物理表格序号（0 基）。
#:
#: 这三张表在原文里确实存在，只是表号写法异常、自动识别不到，因而被判成「无表格结构」；
#: 结果它们的物理表被并进了前一张表（21-1 / 38 / 77），导出的模板里夹带着别人的表。
#: 归属写在这里而不是靠正则，是因为「注：附教学任务书表39」这类**正文引用**一旦被当成标签，
#: 认错的是**整张表的身份**（把制度页当教学任务书），比漏认更糟。
SOURCE_TABLE_BINDINGS: dict[str, tuple[int, ...]] = {
    "21-2": (25,),
    "40": (42,),
    "78": (72,),
}

#: 归属迁移：这些物理表原属哪个表号（拆表时要**从宿主里摘掉**）。
#:
#: 只写「谁归谁」不够 —— 宿主那边仍留着同一个序号，一张物理表就同时进两个模板
#: （表 25 会既在 21-1 模板里又在 21-2 模板里）。这里显式登记「从谁那里摘」。
SOURCE_TABLE_EXCLUSIONS: dict[int, str] = {
    25: "21-1",
    42: "38",
    72: "77",
}

#: 只有逻辑表、源文件**确实没有独立物理表**的目录项。值 = 原因（必须写明，否则审计失败）。
LOGICAL_ONLY_FORMS: dict[str, str] = {
    "39": (
        "源文件没有独立物理表：表 38 的续页只用一句「注：附教学任务书表39」提到它，"
        "第 55 页那张物理表实为目录里的 40（同行专家评价制度）。"
        "39 保留为逻辑表 / 附件型表，PDF 走合成版式。"
    ),
}

#: 兼容旧名（Phase 22~187 用它表示「无表格结构的表」）。
#: Phase 188 起只剩 `39` —— 21-2 / 40 / 78 都有物理表，只是先前没认出来。
NO_TABLE_FORM_NOS = tuple(LOGICAL_ONLY_FORMS)


class OwnershipError(AssertionError):
    """物理表归属校验失败（漏归属 / 重复归属 / 逻辑表其实有表）。"""


@dataclass(frozen=True)
class OwnershipReport:
    """一次归属校验的结果（`ok=False` 时 `problems` 里逐条写明原因）。"""

    total_tables: int
    assigned: int
    by_form: dict[str, tuple[int, ...]]
    unassigned: tuple[int, ...]
    duplicated: tuple[int, ...]
    logical_only: dict[str, str] = field(default_factory=dict)
    problems: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems

    def describe(self) -> str:
        """一行摘要（审计脚本 / 构建日志用）。"""
        return (
            f"{self.total_tables} 张物理表 → {len(self.by_form)} 个表号"
            f"（已归属 {self.assigned} 张，逻辑表 {len(self.logical_only)} 个）"
        )


def normalize_form_no(raw: str) -> str:
    """表号归一化：主表号去前导零（`01`→`1`），子表号保留（`18-1`）。"""
    head, _, tail = raw.strip().partition("-")
    if not head.isdigit():
        return raw.strip()
    return f"{int(head)}{'-' + tail if tail else ''}"


def iter_tables(source: Path) -> list[tuple[str | None, Table]]:
    """顺序遍历 body，返回 (最近段落表号标签, 表格) 列表。

    **只认段落开头**的表号（`^表`）。正文句里的引用（「注：附教学任务书表39」）不算标签 ——
    这正是 40 当年被并进 38 的原因；40 的归属改由 `SOURCE_TABLE_BINDINGS` 钉死。
    """
    doc = Document(str(source))
    out: list[tuple[str | None, Table]] = []
    current: str | None = None
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            from docx.text.paragraph import Paragraph

            match = _LABEL_RE.match(Paragraph(child, doc).text.strip())
            if match:
                current = match.group(1)
        elif child.tag.endswith("}tbl"):
            out.append((current, Table(child, doc)))
    return out


def _positions_from_labels(source: Path) -> tuple[dict[str, list[int]], int]:
    """按段落标签聚合 -> (归一化表号 -> 物理序号列表, 物理表总数)。"""
    positions: dict[str, list[int]] = {}
    pairs = iter_tables(source)
    for pos, (label, _table) in enumerate(pairs):
        if label is None:
            continue
        form_no = DOCX_LABEL_ALIASES.get(label, normalize_form_no(label))
        positions.setdefault(form_no, []).append(pos)
    return positions, len(pairs)


def _drop_migrated(positions: dict[str, list[int]]) -> dict[str, list[int]]:
    """把已迁移的物理表从**原宿主**里摘掉（否则一张表会进两个模板）。"""
    out = {form_no: list(items) for form_no, items in positions.items()}
    for pos, host in SOURCE_TABLE_EXCLUSIONS.items():
        if host in out and pos in out[host]:
            out[host] = [item for item in out[host] if item != pos]
            if not out[host]:
                del out[host]
    return out


def _apply_bindings(positions: dict[str, list[int]], total: int) -> dict[str, list[int]]:
    """写入显式归属。物理序号越界说明「这份 docx 不是那份 82 表的源文件」→ 跳过该条。"""
    out = {form_no: list(items) for form_no, items in positions.items()}
    for form_no, pos_list in SOURCE_TABLE_BINDINGS.items():
        if any(pos >= total for pos in pos_list):
            continue
        out[form_no] = list(pos_list)
    return out


def build_positions(source: Path = DEFAULT_SOURCE_DOCX) -> dict[str, list[int]]:
    """归属计算（不做强校验，供 `physical_positions` 与审计共用）。"""
    positions, total = _positions_from_labels(source)
    return _apply_bindings(_drop_migrated(positions), total)


def physical_positions(source: Path = DEFAULT_SOURCE_DOCX) -> dict[str, list[int]]:
    """归一化表号 → 物理表格序号列表（首项为主表，其余为同表的跨页 / 多区块表）。

    返回值已含 Phase 188 的三处归属修正（21-2 / 40 / 78 各自独立，不再寄居在 21-1 / 38 / 77）。

    这里只做**结构性**校验（同一物理表不得归两个表号、绑定序号不得越界）——
    它必须对「现场构造的小 docx」也成立。整份源文件的完整性由
    `validate_physical_ownership()` 负责，构建 / 审计脚本启动时调用。
    """
    positions = build_positions(source)
    seen: dict[int, str] = {}
    for form_no, pos_list in positions.items():
        for pos in pos_list:
            if pos in seen:
                raise OwnershipError(
                    f"物理表 {pos} 同时归属 表{seen[pos]} 与 表{form_no}（一张表只能进一个模板）"
                )
            seen[pos] = form_no
    return positions


def validate_physical_ownership(source: Path = DEFAULT_SOURCE_DOCX) -> OwnershipReport:
    """整份源文件的归属校验：每张物理表恰好归属一次，逻辑表必须给出原因。

    失败条件（对应方案 §三 第 1 / 4 批）：

    - 有物理表没归属 → 它会静默消失在模板库之外；
    - 同一物理表被两个表号归属 → 两个模板夹带同一张表（本轮修的正是这类）；
    - 标为「逻辑表」却真有物理表 → 说明 `SOURCE_TABLE_BINDINGS` 漏了或字面算错了；
    - 逻辑表没写原因 → 下一个人只能猜「为什么它没有表」。
    """
    positions = build_positions(source)
    total = len(iter_tables(source))

    owners: dict[int, list[str]] = {}
    for form_no, pos_list in positions.items():
        for pos in pos_list:
            owners.setdefault(pos, []).append(form_no)

    unassigned = tuple(pos for pos in range(total) if pos not in owners)
    duplicated = tuple(sorted(pos for pos, forms in owners.items() if len(forms) > 1))

    problems: list[str] = []
    for pos in unassigned:
        problems.append(f"物理表 {pos} 没有归属任何表号")
    for pos in duplicated:
        problems.append(f"物理表 {pos} 被多个表号归属：{sorted(owners[pos])}")
    for form_no, reason in LOGICAL_ONLY_FORMS.items():
        if not reason.strip():
            problems.append(f"表{form_no} 标为逻辑表，但没写原因")
        if form_no in positions:
            problems.append(
                f"表{form_no} 标为「无独立物理表」，实际归属了 {positions[form_no]}"
            )
    return OwnershipReport(
        total_tables=total,
        assigned=len(owners),
        by_form={form_no: tuple(items) for form_no, items in positions.items()},
        unassigned=unassigned,
        duplicated=duplicated,
        logical_only=dict(LOGICAL_ONLY_FORMS),
        problems=tuple(problems),
    )


def assert_physical_ownership(source: Path = DEFAULT_SOURCE_DOCX) -> OwnershipReport:
    """`validate_physical_ownership` + 失败即抛（构建 / 审计脚本的启动闸门）。"""
    report = validate_physical_ownership(source)
    if not report.ok:
        raise OwnershipError("物理表归属校验失败：\n- " + "\n- ".join(report.problems))
    return report


def header_of(source: Path, position: int) -> list[str]:
    """取指定物理表格的表头行（清洗换行与多余空白）。"""
    table = Document(str(source)).tables[position]
    if not table.rows:
        return []
    return [
        re.sub(r"\s+", "", cell.text)
        for cell in table.rows[0].cells
    ]


__all__ = [
    "DEFAULT_SOURCE_DOCX",
    "DOCX_LABEL_ALIASES",
    "LOGICAL_ONLY_FORMS",
    "NO_TABLE_FORM_NOS",
    "OwnershipError",
    "OwnershipReport",
    "SOURCE_TABLE_BINDINGS",
    "SOURCE_TABLE_EXCLUSIONS",
    "assert_physical_ownership",
    "build_positions",
    "header_of",
    "iter_tables",
    "normalize_form_no",
    "physical_positions",
    "validate_physical_ownership",
]
