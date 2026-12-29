"""表单字段的**取值约束**（Phase 230，2026-11-20 用户口径）。

用户原话（贴的是表 7 硕士生导师的填写区截图）：

> 系统中这些内容都需要做限定不然容易填错

截图里两行数据就是事故现场：`出生年月` 一行填 `1990-1-1`、另一行填 `1900000000`；
`性别` / `职称` / `最后学历` / `起止时间` 全是自由文本，谁都能写自己的方言。

为什么放在 `app/core`：这份定义要同时被**播种**（`scripts/seed_forms.py` 新建表时）、
**存量迁移**（`scripts/constrain_form_fields.py` 改已有表）和**校验**（`form_service`）
读到 —— 抄三份必然漂移，就像 Phase 229 的「填表人」那样。

约束按**字段名（label）**匹配，不按 key：同一张表在 v1 里叫 `col3`、v2 里叫 `gender`，
按 key 匹配等于给未来埋雷；而「性别」这个表头是业务语义，跨版本稳定。

只收敛**语义确定**的字段：枚举型（性别 / 学历 / 职称 / 是否X）、日期型（出生年月）、
带固定写法的（起止时间 / 起止年月）、计数型（毕业生数等）。姓名、单位、出版社这类不做限制
—— 限错了比不限更糟。
"""

from __future__ import annotations

import re
from typing import Any

# 期限写法：2026-至今 / 2020-09 至 2024-06 / 2020-09-01 至 2024-06-30 / 单写 2020-09
# 注意「至今」前面可能是「-」（`2026-至今` 是老师们最常写的形式），也可能空一格再写「至」。
# 月份/日期要卡在 1-12、1-31：`2020-13` 这种「格式对、语义错」的值照样得挡。
# 2026-12-23 用户口径（截图是表18-1 起止时间）：「表18-1 时间格式改为和上传文件一致」——
# 上传的 表18-1 PDF 里该列写作 `2025.08-2025.12` / `2026.02-2026.07`（点号分隔年月，起止用 `-`），
# 旧 pattern 只认 `-` 分隔 → 整表被拒。这里让年月分隔符同时接受 `.`（`-` 仍收，存量不变）。
_DATE_PART = r"\d{4}([-.](0?[1-9]|1[0-2])([-.](0?[1-9]|[12]\d|3[01]))?)?"
_PERIOD_PATTERN = rf"^{_DATE_PART}(\s*[-~—至]\s*({_DATE_PART}|至今))?$"
_PERIOD_HINT = "格式：2020-09 至 2024-06（在任填「至今」，可只写年月）"

# 考试时间（表 9 / T09 考试记录）：业务口径是**日期 + 起止时间**，不是只有日期。
# 2026-12-19 用户截图：在线填表弹的是纯月历（date），而归档件「时间」列写的是
# `2026-05-11 15:30-17:00`。date 控件逼不出「日」后面的时段，datetime 控件又表达不了
# 「起—止」，所以按「起止时间」同一套路走 text + pattern：能写时间段，又挡得住自由文本。
# 兼容三种写法：`2026-05-11`（存量 2 行）、`2026-05-11 15:30`、`2026-05-11 15:30-17:00`。
# 分隔符收 `-` / `~` / `—` / `至`，时段前后可有空格。
# 2026-12-22：用户反馈表52 报「格式不正确」。线上有老师写带秒的 `15:30:00-17:00:00`、
# 全角冒号/波浪线等，一律当「格式不正确」整表拒绝太苛刻。这里放宽：
# - 时间可带秒（`:SS` 可选）；
# - 全角 `：`、`～`、全角空格、中文括号说明（如 `（理论）`）也接受；
# - 尾随空白容忍。
_SEP = r"\s*[-~—至～]\s*"
_TIME_PART = r"(?:[01]?\d|2[0-3])[:：][0-5]\d(?:[:：][0-5]\d)?"
_EXAM_DATETIME_PATTERN = (
    r"^\s*\d{4}-(0?[1-9]|1[0-2])-(0?[1-9]|[12]\d|3[01])"
    rf"(?:\s*{_TIME_PART}(?:{_SEP}{_TIME_PART})?)?"
    r"\s*(?:[（(][^）)]*[）)])?\s*$"
)
_EXAM_DATETIME_HINT = "格式：2026-05-11 15:30-17:00（日期 + 起止时间）"

#: 表头 → 约束。`field_type` 为空表示沿用原类型（只补 options）。
FIELD_CONSTRAINTS: dict[str, dict[str, Any]] = {
    "性别": {
        "field_type": "select",
        "choices": ["男", "女"],
    },
    "最后学历": {
        "field_type": "select",
        # 2026-12-05：加「研究生」。表 12 教师人员简况的原始表头就写「研究生 / 本科」，
        # 只给 博士/硕士 会把填写人逼去「其他」，档案反而失真（研究生在中文语境里
        # 是学历层级的写法，硕士/博士是学位 —— 两者并存不是重复选项）。
        "choices": ["博士", "硕士", "研究生", "本科", "大专", "中专及以下", "其他"],
    },
    "职称": {
        "field_type": "select",
        "choices": [
            "教授",
            "副教授",
            "讲师",
            "助教",
            "研究员",
            "副研究员",
            "助理研究员",
            "高级实验师",
            "实验师",
            "其他",
        ],
    },
    # 出生年月：**只到「年月」**（2026-12-05 用户：「出生日期到月就可以」）。
    # 早先用 `date` 是因为当年引擎只有日期选择器；但 `date` 必然逼出「日」，
    # 渲染成 `1971-02-01`，与业务口径（只知道到月）不符，用户明确要求只到月。
    # 现按「起止时间」同一套路改成 text + pattern：能只写年月，又挡得住
    # `1900000000` 这类自由文本（那正是 Phase 230 事故现场的来源）。
    # 分隔符 `.` `-` `/` 都收（存量文档三种写法都有），存什么显示什么。
    "出生年月": {
        "field_type": "text",
        "pattern": r"^\d{4}[.\-/](0?[1-9]|1[0-2])$",
        "placeholder": "格式：1971.02（只到年月）",
    },
    "起止时间": {
        "field_type": "text",
        "pattern": _PERIOD_PATTERN,
        "placeholder": _PERIOD_HINT,
    },
    "起止年月": {
        "field_type": "text",
        "pattern": _PERIOD_PATTERN,
        "placeholder": _PERIOD_HINT,
    },
    # 考试时间：date → text + pattern（见上方常量注释）。存档时按内容原样保留，
    # 不做归一化，免得把老师写的 `15:30-17:00` 压成一个时间点。
    "考试时间": {
        "field_type": "text",
        "pattern": _EXAM_DATETIME_PATTERN,
        "placeholder": _EXAM_DATETIME_HINT,
    },
    "是否主持": {"field_type": "select", "choices": ["是", "否"]},
    "是否宣读": {"field_type": "select", "choices": ["是", "否"]},
    "是否开出": {"field_type": "select", "choices": ["是", "否"]},
}

#: 计数类表头：语义就是数字，但在 v1 里全是 `text`（表 7 的「毕业生数」存的就是字符串 `"2"`）。
#: 换成 `number` 后前端是数字框、后端走 `float()` 校验，省得有人填「十余人」。
#: 只收**明确是计数**的表头 —— 「数量」「分数」这类可能写「若干」「优秀」的留着不动。
COUNT_LABELS: tuple[str, ...] = (
    "毕业生数",
    "容纳人数",
    "应开数",
    "开出数",
    "学时数",
    "授课学时",
    "授课时数",
    "接待学生数",
)

for _label in COUNT_LABELS:
    FIELD_CONSTRAINTS[_label] = {"field_type": "number"}


def constraint_for(label: str | None) -> dict[str, Any] | None:
    """取某个表头对应的约束（去空白后匹配；没有就返回 None）。"""
    if not label:
        return None
    return FIELD_CONSTRAINTS.get(str(label).strip())


def apply_to_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """把约束套到「字段定义 dict」上（供播种脚本用；不改 key / required / sort）。

    `options` 是合并而不是覆盖：字段原有的 `source_column` / `editor` 等配置要留着，
    否则给「起止时间」加个 placeholder 会把富文本编辑器配置一起冲掉。
    """
    rule = constraint_for(spec.get("label"))
    if rule is None:
        return spec

    merged_options = dict(spec.get("options") or {})
    choices = rule.get("choices")
    if choices:
        merged_options["choices"] = list(choices)
    if rule.get("pattern"):
        merged_options["pattern"] = rule["pattern"]
    if rule.get("placeholder"):
        merged_options["placeholder"] = rule["placeholder"]

    return {
        **spec,
        "field_type": rule.get("field_type") or spec.get("field_type"),
        "options": merged_options or None,
    }


def apply_to_specs(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [apply_to_spec(spec) for spec in specs]


def apply_to_table(table: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """整表套约束，**保留「两张表共用同一份字段定义」的引用关系**。

    表 23/24 在 `seed_forms` 里是同一个列表对象（同一套表头，只差表名），
    `tests/test_form_docx_source.py::test_curated_fields_survive_batch_merge`
    用 `is` 钉着这层关系。逐表 `apply_to_specs` 会让它们变成两个值相等的列表，
    功能上没差、契约上算丢了东西 —— 这里按原对象的 `id` 记住结果，共享的仍旧共享。
    """
    memo: dict[int, list[dict[str, Any]]] = {}
    result: dict[str, list[dict[str, Any]]] = {}
    for form_no, specs in table.items():
        result[form_no] = memo.setdefault(id(specs), apply_to_specs(specs))
    return result


def normalize_date_text(value: str) -> str | None:
    """把 `1990-1-1` 这种「合法但非 ISO」的日期补零成 `1990-01-01`。

    返回 None 表示**改不成日期**（如 `1900000000`）—— 调用方应把它清空，
    让老师重新填，而不是带着一个假值继续跑。
    """
    text = str(value).strip()
    match = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", text)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    day = int(match.group(3) or 1)
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def normalize_number_text(value: Any) -> int | float | None:
    """把计数类字段的旧值转成数字（`"2"` → `2`、`"2,000"` → `2000`）。

    返回 None 表示**转不成数字**（如 `"十余人"`）—— 调用方应清空它。
    """
    text = str(value).strip().replace(",", "").replace("，", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


__all__ = [
    "COUNT_LABELS",
    "FIELD_CONSTRAINTS",
    "apply_to_spec",
    "apply_to_specs",
    "apply_to_table",
    "constraint_for",
    "normalize_date_text",
    "normalize_number_text",
]
