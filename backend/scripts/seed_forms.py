"""85 张纵表目录 + 表18-1 v1 字段种子（Phase 17，幂等）。

方案见 `docs/archive-forms.md`。设计要点：

- **目录来源**：`scripts/seed_demo.py` 的 `CHILDREN`（T01…T85-2，81 张子表 + 名称 + 周期），
  `form_no` = 栏目 code 去掉 `T` 前缀（如 `T18-1` → `18-1`）。
- **结构类型**：按 `docs/archive-forms.md` §2 的 A-F 六类；用户点名的表按点名分类，
  其余默认 `repeating`，允许管理员后续在目录中校正（不参与任何自动逻辑）。
- **字段**：本脚本只配置 **表18-1 v1**（Phase 19 再做表1/表11 试点）。字段以权威 docx
  表头为准（表18-1：序号/姓名/课程/职称/对象/起止时间/学时（理论/实验）/授课形式）；
  网页表单把「学时（理论/实验）」拆为理论/实验两个数字列（网页负责好用，PDF 负责规范，
  PDF 渲染时再合并回原版式）。**原表示例数据（74（48/26） 等）是历史填报，严禁当默认值。**
- **不在生产 `init_db` 内执行**：在线表单属可选能力，按需运行 `python scripts/seed_forms.py`。
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.category import ArchiveCategory
from app.models.enums import FormFieldType, FormType
from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion
from app.core.form_field_constraints import apply_to_specs, apply_to_table
from app.services.form_field_layout import (
    DOC_HINT_FIELDS,
    V2_FIELD_SETS,
    V2_FORM_NOS,
    V2_LAYOUT_OPTIONS,
    apply_field_bindings,
    doc_hint_options,
)
from scripts.seed_demo import CHILDREN

DEFAULT_FORM_TYPE = str(FormType.REPEATING)

# 用户点名的结构分类（表号 → 类型）；其余默认 repeating，允许后续在目录中校正
# Phase 22.4 实测修正：35/41/45 原文为普通重复表（此前误归矩阵）；
# 19 为真矩阵（人数版 + 学时版双矩阵）；42 空白记录框、21-2 原文缺表格 → repeating 草案；
# 39（附教学任务书）/43（检查总结）→ 文字类。
FORM_TYPE_OVERRIDES: dict[str, str] = {
    # A 文字/制度类
    # Phase 208：55 加入本组 —— 源表是 1×1 文档框（框内「制度、措施」），
    # 之前误归 repeating，走「按表头匹配」的行式表路径，1×1 框没有表头 → 恒回退合成版。
    **{no: str(FormType.DOC) for no in (
        "1", "13", "16", "22", "25", "27", "29", "30", "31", "33",
        "36", "38", "39", "40", "42", "43", "44", "46", "51", "55", "78", "84",
    )},
    # C 固定信息 + 富文本记录
    **{no: str(FormType.RICH) for no in ("23", "24", "26", "28")},
    # D 学期业务表（21-2 原文缺表格，22.4 改 repeating 草案，不在此组）
    **{no: str(FormType.SEMESTER_TABLE) for no in (
        "18-1", "18-2", "18-3", "18-4", "21-1",
    )},
    # E 统计/矩阵类（35/41/45 实测为重复表，已移出）
    **{no: str(FormType.MATRIX) for no in ("11", "19")},
    # F 综合型
    **{no: str(FormType.COMPOSITE) for no in ("77", "79-1", "79-2")},
}

# 表18-1 v1 字段（权威 docx 表头；序号由行号生成，不设字段）
FORM_18_1_FIELDS: list[dict[str, Any]] = [
    {"key": "name", "label": "姓名", "field_type": str(FormFieldType.TEXT), "required": False},
    {"key": "course", "label": "课程", "field_type": str(FormFieldType.TEXT), "required": False},
    {"key": "title", "label": "职称", "field_type": str(FormFieldType.TEXT), "required": False},
    {"key": "audience", "label": "对象", "field_type": str(FormFieldType.TEXT), "required": False},
    {
        "key": "period",
        "label": "起止时间",
        "field_type": str(FormFieldType.TEXT),
        "required": False,
        # 原表为文本区间（如 2010.09—2011.01），不用 date 以免格式失真
    },
    {
        "key": "theory_hours",
        "label": "理论学时",
        "field_type": str(FormFieldType.NUMBER),
        "required": False,
        # PDF 合并回原版式「学时（理论/实验）」，如 74（48/26）——网页仍拆两列便于填写
        "options": {
            "pdf_merge_with": "lab_hours",
            "pdf_label": "学时（理论/实验）",
            "pdf_format": "{theory_hours}（{lab_hours}）",
        },
    },
    {
        "key": "lab_hours",
        "label": "实验学时",
        "field_type": str(FormFieldType.NUMBER),
        "required": False,
        # 已并入上一列的 PDF 渲染，隐藏独立列
        "options": {"pdf_hide": True},
    },
    {
        "key": "teaching_mode",
        "label": "授课形式",
        "field_type": str(FormFieldType.TEXT),
        "required": False,
        # 原文示例出现「理论/实验」等用法，但无穷尽选项清单 → 不配 choices（22.A-2 复核）
    },
]

SEED_FORM_FIELDS: dict[str, list[dict[str, Any]]] = {
    "18-1": FORM_18_1_FIELDS,
}

# Phase 22.3：批量抽取字段（69 张表 / 320 字段，来自权威 docx 表头）。
# 合并顺序：批量打底、精配覆盖——精配的 18-1/01/11 永远以本文件的 CURATED 版本为准。
# 留待人工：矩阵 19/35/41/45（行列语义）、空白框 42/43、无独立物理表 39
# （21-2/40/78 已有物理表，Phase 188 起正常建模板；见 docs/form-catalog-checklist.md
#  与 scripts/extract_form_fields.py）。
try:
    from scripts.form_fields_generated import FORM_FIELDS_GENERATED
except ImportError:  # 生成文件缺失时（如未跑抽取脚本）仅用精配字段
    FORM_FIELDS_GENERATED = {}


def _t(key: str, label: str) -> dict[str, Any]:
    """复核批次字段的文本列（label=权威 docx 表头去空白；一律非必填）。"""
    return {"key": key, "label": label, "field_type": str(FormFieldType.TEXT), "required": False}


def _n(key: str, label: str) -> dict[str, Any]:
    return {"key": key, "label": label, "field_type": str(FormFieldType.NUMBER), "required": False}


def _ta(key: str, label: str) -> dict[str, Any]:
    return {"key": key, "label": label, "field_type": str(FormFieldType.TEXTAREA), "required": False}


# --------------------------------------------------------------------------- #
# Phase 63：结构化富文本字段（`options.editor = "markdown"`）
# --------------------------------------------------------------------------- #
# 方案见 `docs/phase63-rich-text-fields.md`。内容仍存**字符串**（Markdown 源文本），
# 不新增 `field_type=rich`、不改数据库字段类型约束 —— 只加配置，逐表启用、风险可控。
#
# 范围铁律：**只给平铺字段启用**（doc / rich / composite 的非矩阵、非附件字段）；
# 重复表行内单元格、矩阵单元格、姓名/日期/编号/数字/下拉、审核退回原因、项目说明
# 等一律不启用（单元格里放富文本编辑器既没必要也不合适）。
RICH_OPTIONS: dict[str, str] = {"editor": "markdown"}


def _rich(spec: dict[str, Any]) -> dict[str, Any]:
    """给字段加富文本配置（保留原有 options，如 `source_column`）。"""
    options = dict(spec.get("options") or {})
    options.update(RICH_OPTIONS)
    return {**spec, "options": options}


# 第一批（12 张）：本来就是长文本字段，**必须**启用富文本。
# ── 「表号 → 字段 key」精确到列：key 在跨表重复（c1/record/content/plan_effect 等），
#     迁移绝不能只按 key 更新，必须带表号。
RICH_FIELDS_BATCH_1: dict[str, str] = {
    "1": "history",           # S1-1 发展史
    "13": "plan_effect",      # S2-10 教师培养情况
    "16": "plan_effect",      # S3-2 课程建设规划
    "23": "record",           # S4-2 新教师试讲记录
    "24": "record",           # S4-3 新内容试讲记录
    "26": "content",          # S4-5 集体备课记录
    "28": "content",          # S4-7 教学法活动记录
    "39": "task_book",        # S4-17 教学任务书
    "40": "content_text",     # S4-18 同行专家评价制度
    "42": "record",           # S4-20 教学检查记录
    "43": "summary",          # S4-21 教学检查总结
    "78": "content_text",     # S8-1 教学改革规划
}

# 第二批（14 张）：当前是单行 text，但内容属「制度、措施、规划、总结」。
# 代码上**不改字段类型**（仍是 text），只加 `editor` 配置让渲染器走富文本。
# 这些表的字段 key 均为 `c1`（批量抽取的「制度、措施」单列）。
RICH_FIELDS_BATCH_2: dict[str, str] = {
    "22": "c1",  # S4-1 试讲制度
    "25": "c1",  # S4-4 集体备课制度
    "27": "c1",  # S4-6 教学法制度
    "29": "c1",  # S4-8 教案书写制度及教案
    "30": "c1",  # S4-9 实习教案制度与实习教案
    "31": "c1",  # S4-10 教师授课通知制度
    "33": "c1",  # S4-12 教师授课质量评价制度
    "36": "c1",  # S4-14 听课制度
    "38": "c1",  # S4-16 教学任务书管理制度与任务书
    "44": "c1",  # S4-22 教学秩序检查制度
    "46": "c1",  # S4-24 毕业生评价制度
    "51": "c1",  # S4-25 考教分离制度
    "55": "c1",  # T55 毕业实习制度与实习情况（Phase 173 审计补入，原提示语「制度、措施」）
    "84": "c1",  # S9-1 教师奖惩制度
}

# 「表号 → 需启用富文本的字段 key 集合」（两批合并，供种子与迁移共用同一真源）。
RICH_FIELD_KEYS: dict[str, set[str]] = {}
for _table, _key in {**RICH_FIELDS_BATCH_1, **RICH_FIELDS_BATCH_2}.items():
    RICH_FIELD_KEYS.setdefault(_table, set()).add(_key)


def with_rich_editor(form_no: str, fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 `RICH_FIELD_KEYS` 给指定表的字段补富文本配置（纯函数，便于测试）。"""
    keys = RICH_FIELD_KEYS.get(form_no)
    if not keys:
        return fields
    return [_rich(spec) if spec["key"] in keys else spec for spec in fields]


# 表4/5/6 共用表头（历届学术带头人/学科带头人/学术骨干）：9 列去序号。
_LEADER_FIELDS: list[dict[str, Any]] = [
    _t("name", "姓名"),
    _t("gender", "性别"),
    _t("tenure", "起止年月"),
    _t("education", "最后学历"),
    _t("graduate_school", "毕业学校"),
    _t("title", "职称"),
    _t("social_post", "社会职务"),
    _t("academic_standing", "省及国家学术地位"),
]

# 表9/10 共用表头（培养硕士研究生/博士研究生）：8 列去序号。
_GRADUATE_FIELDS: list[dict[str, Any]] = [
    _t("student_name", "研究生姓名"),
    _t("gender", "性别"),
    _t("discipline", "学科"),
    _t("research_area", "研究方向"),
    _t("graduation_date", "毕业时间"),
    _t("destination", "分配去向"),
    _t("supervisor", "导师姓名"),
]

# 表23/24 共用结构（新教师试讲记录/新内容试讲记录）：固定信息 + 大段记录。
# 原文表尾注「可加附页」→ Phase 154 起附件字段退役，附页改用「上传文件建材料」。
_RICH_TRIAL_FIELDS: list[dict[str, Any]] = [
    _t("name", "姓名"),
    _t("title", "职称"),
    _t("education", "学历"),
    _t("graduate_school", "毕业学校"),
    _ta("record", "试讲内容与记录"),
]

CURATED_FORM_FIELDS: dict[str, list[dict[str, Any]]] = {
    "18-1": FORM_18_1_FIELDS,
    # 表1 发展史（doc 文字类）：原文为整页文字叙述（"从建院、建室写起，每年补充一次"），
    # 无表格列——单富文本字段承载，表尾「填表人/日期」由 PDF 引擎统一渲染。
    "1": [
        {
            "key": "history",
            "label": "创建、发展、主要大事迹",
            "field_type": str(FormFieldType.TEXTAREA),
            "required": False,
        },
    ],
    # 表11 教师情况统计（matrix 矩阵类）：列 = 合计 + 三个年龄段（各含 人数/%），
    # 行项目从权威 docx 逐行抽取（共 11 项）。content 存 {"cells": {"<行>__<列>": value}}。
    "11": [
        {
            "key": "stats",
            "label": "教师情况统计",
            "field_type": str(FormFieldType.MATRIX),
            "required": False,
            "options": {
                "auto_compute": True,
                "columns": ["合计", "50岁以上", "35-50岁", "35岁以下"],
                "rows": [
                    "年龄构成",
                    "初级职称",
                    "中级职称",
                    "副高职称",
                    "高级职称",
                    "学士学位",
                    "硕士学位",
                    "博士学位",
                    "博士后",
                    "硕士生导师",
                    "博士生导师",
                ],
            },
        },
    ],
    # ------------------------------------------------------------------
    # Phase 22.A-1/A-2~A-5 人工复核纪律（2026-09-29 全批统一）：
    # required 一律 False（原表均无必填标注；提交完整性由 has_content + 至少一行兜底）；
    # 原文无固定选项清单 → 不配 select choices（35/41/45/21-2 的等级/级别此前为发明，已改 text）；
    # 仅「是否××」列配 select[是,否]（原文二选一语义）；历史示例数据严禁进 default。
    # ------------------------------------------------------------------
    # 表2 学院、教研室历届负责人（on_change）：重复表，7 列去序号。
    "2": [
        _t("name", "姓名"),
        _t("gender", "性别"),
        _t("birth", "出生年月"),
        _t("title", "职称"),
        _t("duty", "职责"),
        _t("tenure", "任职起止时间"),
    ],
    # 表3 教学管理人员（on_change）：重复表，8 列去序号。
    "3": [
        _t("name", "姓名"),
        _t("gender", "性别"),
        _t("birth", "出生年月"),
        _t("title", "职称"),
        _t("post", "职务"),
        _t("duty", "职责"),
        _t("tenure", "起止时间"),
    ],
    # 表4/5/6（历届学术带头人/学科带头人/学术骨干）：表头完全一致，重复表 9 列去序号。
    "4": _LEADER_FIELDS,
    "5": _LEADER_FIELDS,
    "6": _LEADER_FIELDS,
    # 表7 硕士生导师（毕业生情况）：重复表，8 列去序号；「毕业生数」为数字。
    "7": [
        _t("name", "姓名"),
        _t("gender", "性别"),
        _t("birth", "出生年月"),
        _t("title", "职称"),
        _t("education", "最后学历"),
        _t("tenure", "起止时间"),
        _n("graduates", "毕业生数"),
    ],
    # 表8 博士生导师：表头同 7（职 称），重复表。
    "8": [
        _t("name", "姓名"),
        _t("gender", "性别"),
        _t("birth", "出生年月"),
        _t("title", "职称"),
        _t("education", "最后学历"),
        _t("tenure", "起止时间"),
        _n("graduates", "毕业生数"),
    ],
    # 表9/10 培养硕士研究生/博士研究生：表头一致，重复表 8 列去序号。
    "9": _GRADUATE_FIELDS,
    "10": _GRADUATE_FIELDS,
    # 表11 已精配（矩阵），本批复核确认无需修改。
    # 表12 教研室（学科）负责人简况：重复表，9 列去序号。
    "12": [
        _t("name", "姓名"),
        _t("gender", "性别"),
        _t("birth", "出生年月"),
        _t("education", "最后学历"),
        _t("graduate_school", "毕业学校"),
        _t("title", "职称"),
        _t("tenure", "任职时间"),
        _t("social_post", "社会职务"),
    ],
    # 表13 教师培养情况（doc）：原表 1×1 框「规划、措施、效果」。
    "13": [_ta("plan_effect", "规划、措施、效果")],
    # 表14-1 教师在岗培训和进修情况：重复表，6 列去序号。
    "14-1": [
        _t("name", "姓名"),
        _t("title", "职称"),
        _t("tenure", "起止时间"),
        _t("content", "培训和进修内容"),
        _t("unit", "培训和进修单位"),
    ],
    # 表15 课程开设情况：重复表；「开设时间/授课对象」原表示例为自由文本
    # （2010.09 / 2010级药物制剂本科——示例数据不进 default）。
    "15": [
        _t("course", "课程名称"),
        _t("open_time", "开设时间"),
        _n("hours", "授课时数"),
        _t("audience", "授课对象"),
        _t("office", "开课教研室"),
    ],
    # 表16 课程建设规划（doc）：原表 1×1 框「规划、措施、效果」。
    "16": [_ta("plan_effect", "规划、措施、效果")],
    # 表17 课程建设与评估：重复表；「课程类型/等级」原文无固定选项 → text（不得发明选项）。
    "17": [
        _t("course", "课程名称"),
        _t("office", "教研室"),
        _t("course_type", "课程类型"),
        _t("grade", "等级"),
        _t("time", "时间"),
    ],
    # ------------------------------------------------------------------
    # Phase 22.4：原「待人工」10 张，全部按权威 docx 实测结构配置闭合
    # ------------------------------------------------------------------
    # 表19 教师授课情况汇总（semester）：docx 为两张双层表头矩阵——人数版 + 学时版；
    # 列 = 类别（正高职/副高职/中级/初级/合计）× 子列（人数/% 或 学时/%），行 = 理论课/实验实习/合计。
    # 双层子列扁平化为 `<类别>-<子列>`（单元格键 `<行>__<列>`，引擎直接支持）。
    "19": [
        {
            "key": "stats_persons",
            "label": "教师授课人数统计",
            "field_type": str(FormFieldType.MATRIX),
            "required": False,
            "options": {
                "auto_compute": True,
                "columns": [
                    "正高职-人数", "正高职-%", "副高职-人数", "副高职-%",
                    "中级-人数", "中级-%", "初级-人数", "初级-%", "合计",
                ],
                "rows": ["理论课", "实验实习", "合计"],
            },
        },
        {
            "key": "stats_hours",
            "label": "教师授课学时统计",
            "field_type": str(FormFieldType.MATRIX),
            "required": False,
            "options": {
                "auto_compute": True,
                "columns": [
                    "正高职-学时", "正高职-%", "副高职-学时", "副高职-%",
                    "中级-学时", "中级-%", "初级-学时", "初级-%", "合计-学时",
                ],
                "rows": ["理论课", "实验实习", "合计"],
            },
        },
    ],
    # 表35 教师授课质量评价统计分析（semester）：docx 实测为普通重复表
    # （序号/姓名/课程/学时数/授课对象/时间/分数/等级；序号由行号生成）。
    "35": [
        {"key": "name", "label": "姓名", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "course", "label": "课程", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "hours", "label": "学时数", "field_type": str(FormFieldType.NUMBER), "required": False},
        {"key": "audience", "label": "授课对象", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "time", "label": "时间", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "score", "label": "分数", "field_type": str(FormFieldType.NUMBER), "required": False},
        {"key": "grade", "label": "等级", "field_type": str(FormFieldType.TEXT), "required": False},
    ],
    # 表41 同行专家评价统计表（semester）：docx 实测为普通重复表
    # （序号/姓名/职称/课程/授课对象/评价者/分数/等级）。
    "41": [
        {"key": "name", "label": "姓名", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "title", "label": "职称", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "course", "label": "课程", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "audience", "label": "授课对象", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "evaluator", "label": "评价者", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "score", "label": "分数", "field_type": str(FormFieldType.NUMBER), "required": False},
        {"key": "grade", "label": "等级", "field_type": str(FormFieldType.TEXT), "required": False},
    ],
    # 表45 教学秩序检查记录（semester）：docx 双层表头扁平化——
    # 时间/地点/检查人/检查对象 + 检查情况（迟到/早退/旷课/纪律）。
    "45": [
        {"key": "time", "label": "时间", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "place", "label": "地点", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "inspector", "label": "检查人", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "target", "label": "检查对象", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "late", "label": "迟到", "field_type": str(FormFieldType.NUMBER), "required": False},
        {"key": "leave_early", "label": "早退", "field_type": str(FormFieldType.NUMBER), "required": False},
        {"key": "absent", "label": "旷课", "field_type": str(FormFieldType.NUMBER), "required": False},
        {"key": "discipline", "label": "纪律", "field_type": str(FormFieldType.TEXTAREA), "required": False},
    ],
    # 表42 教学检查记录（na）：docx 为 1×1 空白书写框 → doc 单字段（草案，可调）。
    "42": [_ta("record", "检查记录")],
    # 表43 教学检查总结（na）：docx 为 1×1 空白书写框 → doc 单字段（草案，可调）。
    "43": [_ta("summary", "检查总结")],
    # 表55 毕业实习制度与实习情况（doc，Phase 208 由 repeating 更正）：
    # 源表 `table[50]` 是 1×1 书写框（框内「制度、措施」）→ 单字段写进 (0,0)；
    # 正式字段名与 `ui_hint` 由 `DOC_HINT_FIELDS["55"]` 统一给（种子/迁移/审计同源）。
    "55": [_ta("c1", "毕业实习制度内容")],
    # 表39 教学任务书（semester）：原文为表38 的附属件（「注：附教学任务书表39」），
    # 无固定表格——任务书正文填报；正式任务书原件改用文件材料上传（Phase 154 起）。
    "39": [
        {"key": "task_book", "label": "教学任务书内容", "field_type": str(FormFieldType.TEXTAREA), "required": False},
    ],
    # 表40 同行专家评价制度（na）：制度页纯文字（docx 无表格）。
    "40": [
        {"key": "content_text", "label": "制度内容", "field_type": str(FormFieldType.TEXTAREA), "required": False},
    ],
    # 表78 教学改革规划（na）：制度页纯文字（docx 无表格）。
    "78": [
        {"key": "content_text", "label": "规划内容", "field_type": str(FormFieldType.TEXTAREA), "required": False},
    ],
    # 表21-2 大学生创新基地科研项目（annual）：repeating。
    # Phase 208：原配置的 label（项目名称/项目负责人/项目成员/级别/备注）与源表表头
    # **一个都对不上** → `fill_template` 恒失败、填值 PDF 一直退回合成版。
    # 现按源表 `table[25]` 首行原文逐字对齐：序号 / 科研项目名称 / 指导教师 / 学生名单 /
    # （第 5 列无表头）/ 起止时间。第 5 列无表头 → 不猜成「级别」，不配字段。
    # 已填 rows 里的 level / remark 值**不动**（只删字段定义，不删历史数据）。
    "21-2": [
        {"key": "project", "label": "科研项目名称", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "leader", "label": "指导教师", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "members", "label": "学生名单", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "period", "label": "起止时间", "field_type": str(FormFieldType.TEXT), "required": False},
    ],
    # ------------------------------------------------------------------
    # Phase 22.A-2~A-5（2026-09-29 合并复核）：docx 实测结构精配
    # ------------------------------------------------------------------
    # 表23/24 新教师试讲记录/新内容试讲记录（rich）：docx 为合并格布局
    # （姓名/职称/学历/毕业学校 + 大段记录区），固定信息 + 富文本。
    # ⚠ 合并格布局复杂，列以管理员按实际表式样微调。
    "23": _RICH_TRIAL_FIELDS,
    "24": _RICH_TRIAL_FIELDS,
    # 表26 集体备课记录（rich）：docx 实测 教研室/主持人/内容 + 记录落款。
    "26": [
        _t("office", "教研室"),
        _t("host", "主持人"),
        _ta("content", "备课内容与记录"),
    ],
    # 表28 教学法活动记录（rich）：docx 实测 教研室/主持人/内容，正文含 主讲人/地点/参加人数。
    "28": [
        _t("office", "教研室"),
        _t("host", "主持人"),
        _t("lecturer", "主讲人"),
        _t("place", "地点"),
        _n("attendees", "参加人数"),
        _ta("content", "活动内容与记录"),
    ],
    # 表77 图书资料（composite）：源表**只有两张物理表** —— ① 图书矩阵（种类 5 列 × 册数）；
    # ② 期刊矩阵（中文/外文 × 种类/册数）。Phase 208 起 `plan` 字段下线：
    # 「图书资料建设计划」在源表里不存在（那是表 78 的内容），保留它既打印不出东西，
    # 又会把 `plan` 的 1×1 框绑定落到表 0 的 (0,0) —— 那里是表头「种类」。
    # `archive_form_data.content.plan` 的历史值不删（只停止展示与打印，可审计）。
    "77": [
        {
            "key": "books",
            "label": "图书资料统计（册数）",
            "field_type": str(FormFieldType.MATRIX),
            "required": False,
            "options": {
                "columns": ["公共图书", "专业图书", "工具书", "中文图书", "外文图书"],
                "rows": ["册数"],
            },
        },
        {
            "key": "periodicals",
            "label": "期刊订阅统计",
            "field_type": str(FormFieldType.MATRIX),
            "required": False,
            "options": {
                "columns": ["中文-种类", "中文-册数", "外文-种类", "外文-册数"],
                "rows": ["合计"],
            },
        },
    ],
    # ------------------------------------------------------------------
    # Phase 22.6 的附件字段已在 Phase 154 全部退役；原文「附××」的表改用文件材料上传。
    # ------------------------------------------------------------------
    # 表79-1 教学改革立项：原文要求附「教育教学改革立项申报书」→ repeating（附件改用文件材料）。
    "79-1": [
        {"key": "name", "label": "名称", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "leader", "label": "立项人", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "period", "label": "起止时间", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "level", "label": "级别", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "remark", "label": "备注", "field_type": str(FormFieldType.TEXT), "required": False},
    ],
    # 表79-2 教学成果奖（composite→精配，Phase 22.8）：列同批量抽取（成果名称/作者/
    # 名次/时间/获奖级别），原文表尾注「附成果鉴定书」→ 改用文件材料上传。
    "79-2": [
        {"key": "name", "label": "成果名称", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "author", "label": "作者", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "rank", "label": "名次", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "time", "label": "时间", "field_type": str(FormFieldType.TEXT), "required": False},
        {"key": "level", "label": "获奖级别", "field_type": str(FormFieldType.TEXT), "required": False},
    ],
}

SEED_FORM_FIELDS.update({**FORM_FIELDS_GENERATED, **CURATED_FORM_FIELDS})

# Phase 63：按表号给指定字段补 `options.editor = "markdown"`（两批 26 张；不影响其余字段）。
# 注意：多张表**共享同一个字段列表对象**（如表23/24 共用 `_RICH_TRIAL_FIELDS`）；
# 按对象身份缓存结果，避免打散别名（否则 `SEED_FORM_FIELDS["23"] is SEED_FORM_FIELDS["24"]` 会失效）。
_patched_by_identity: dict[int, list[dict[str, Any]]] = {}
for _form_no, _fields in list(SEED_FORM_FIELDS.items()):
    _cache_key = id(_fields)
    if _cache_key not in _patched_by_identity:
        _patched_by_identity[_cache_key] = with_rich_editor(_form_no, _fields)
    SEED_FORM_FIELDS[_form_no] = _patched_by_identity[_cache_key]
del _patched_by_identity, _form_no, _fields, _cache_key


# --------------------------------------------------------------------------- #
# Phase 173：提示语字段修正（表 13/16/22/25/27/29/30/31/33/36/38/40/44/46/51/78/84）
# Phase 208：表 77 从本清单移出（`plan` 字段整体下线，见 `CURATED_FORM_FIELDS["77"]`）
# --------------------------------------------------------------------------- #
# 原表的 `label` 其实就是框内的填写提示（「制度、措施」「规划、措施、效果」），
# 于是 PDF 里长出两个标题、还印着提示语。这里换成正式字段名，提示语搬进
# `options.ui_hint`（只进填写页），并打上 `pdf_label_mode=hidden` + 1×1 框绑定。
# 表 1 的新文案由 v2 承载 —— v1 保留历史 label，历史归档件显示不变。
def apply_doc_hint_fields(form_no: str, fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """纯函数：按表号把提示语字段换成「正式名 + ui_hint + 绑定」。"""
    if form_no in V2_FORM_NOS:
        return fields
    spec = DOC_HINT_FIELDS.get(form_no)
    options = doc_hint_options(form_no)
    if spec is None or options is None:
        return fields
    key, label, _hint = spec
    patched: list[dict[str, Any]] = []
    for field in fields:
        if field.get("key") != key:
            patched.append(field)
            continue
        patched.append(
            {
                **field,
                "label": label,
                "options": {**(field.get("options") or {}), **options},
            }
        )
    return patched


SEED_FORM_FIELDS.update(
    {
        form_no: apply_doc_hint_fields(form_no, fields)
        for form_no, fields in SEED_FORM_FIELDS.items()
    }
)

# --------------------------------------------------------------------------- #
# Phase 188 第 5 批：补充单元格绑定（表 11/19/42/43/79-1/79-2）
# --------------------------------------------------------------------------- #
# 这 6 张表的文案与结构都没问题，缺的只是 `pdf_binding` —— 于是
# `fill_template_by_bindings` 里 `bound=0`、永远 `ok=False`，填值 PDF 一直退回合成版
# （空白预览是原表、填完不是）。绑定坐标的真源在 `form_field_layout.FIELD_BINDINGS`。
# v2 样板表跳过：它们的绑定由 `V2_FIELD_SETS` 承载，v1 一个字节都不能动。
SEED_FORM_FIELDS.update(
    {
        form_no: apply_field_bindings(form_no, fields)
        for form_no, fields in SEED_FORM_FIELDS.items()
        if form_no not in V2_FORM_NOS
    }
)

# --------------------------------------------------------------------------- #
# Phase 230（2026-11-20 用户口径）：给语义确定的表头收紧取值
# --------------------------------------------------------------------------- #
# 用户原话：「系统中这些内容都需要做限定不然容易填错」——截图里 `出生年月` 一行
# 填 `1990-1-1`、一行填 `1900000000`，`性别`/`职称`/`最后学历`/`起止时间` 全是自由文本。
# 约束定义在 `app.core.form_field_constraints`，**播种与存量迁移共用同一份**，
# 免得再出现"新库有下拉、老库还是输入框"。
SEED_FORM_FIELDS.update(apply_to_table(SEED_FORM_FIELDS))


def form_no_of(code: str) -> str:
    """栏目 code（T01 / T18-1）→ 归一化表号（1 / 18-1；主表号去前导零）。"""
    raw = code[1:] if code.startswith("T") else code
    head, _, tail = raw.partition("-")
    if head.isdigit():
        return f"{int(head)}{'-' + tail if tail else ''}"
    return raw


def form_type_for(form_no: str) -> str:
    """表号 → 结构类型；未点名的默认 repeating（允许后续在目录中校正）。"""
    return FORM_TYPE_OVERRIDES.get(form_no, DEFAULT_FORM_TYPE)


def catalog_entries() -> list[dict[str, Any]]:
    """85 张表目录条目（纯函数，便于测试）：表号/名称/类型/周期/栏目 code。"""
    entries: list[dict[str, Any]] = []
    for item in CHILDREN:
        if not item.code.startswith("T"):
            continue
        entries.append(
            {
                "form_no": form_no_of(item.code),
                "name": item.name,
                "form_type": form_type_for(form_no_of(item.code)),
                "form_frequency": item.frequency or "na",
                "category_code": item.code,
                "remark": item.remark or None,
            }
        )
    return entries


async def _seed_v2_version(
    session: AsyncSession,
    *,
    form: ArchiveForm,
    versions: dict[int, ArchiveFormVersion],
    form_no: str,
) -> int:
    """建 v2 版本 + v2 字段集（幂等）。返回新建的版本数（0/1）。

    v2 的 `template_path` **复制 v1**：v1 对象一定在，不会出现「v2 指向不存在的对象、
    一渲染就 500」；跑 `scripts/build_form_template_v2.py --register` 后才换成
    带 `{{field:key}}` 占位符的规范化模板。
    """
    if 2 in versions:
        return 0
    v1 = versions.get(1)
    version = ArchiveFormVersion(
        form_id=form.id,
        version_no=2,
        status=1,
        template_path=v1.template_path if v1 is not None else None,
        remark="Phase 173 v2：字段结构对齐源表 / PDF 单元格绑定",
        layout_options=V2_LAYOUT_OPTIONS.get(form_no),
    )
    session.add(version)
    await session.flush()
    for order, spec in enumerate(apply_to_specs(V2_FIELD_SETS.get(form_no, [])), start=1):
        session.add(
            ArchiveFormField(
                version_id=version.id,
                key=spec["key"],
                label=spec["label"],
                field_type=spec["field_type"],
                required=spec.get("required", False),
                options=spec.get("options"),
                sort_order=order,
            )
        )
    return 1


async def seed_forms(session: AsyncSession) -> dict[str, int]:
    """幂等写入：85 张目录 + 各自 v1 版本 + 已配置表的字段。返回统计。"""
    codes = [item.code for item in CHILDREN]
    categories = {
        row.code: row.id
        for row in (await session.execute(select(ArchiveCategory).where(ArchiveCategory.code.in_(codes)))).scalars()
    }
    existing_forms = {
        row.form_no: row
        for row in (await session.execute(select(ArchiveForm))).scalars()
    }

    created_forms = 0
    created_versions = 0
    created_fields = 0

    for entry in catalog_entries():
        form = existing_forms.get(entry["form_no"])
        if form is None:
            form = ArchiveForm(
                form_no=entry["form_no"],
                name=entry["name"],
                form_type=entry["form_type"],
                form_frequency=entry["form_frequency"],
                category_id=categories.get(entry["category_code"]),
                status=1,
                remark=entry["remark"],
            )
            session.add(form)
            await session.flush()
            created_forms += 1
        else:
            # 目录可校正：仅补空值，不覆盖管理员修改
            if form.category_id is None:
                form.category_id = categories.get(entry["category_code"])
            if not form.remark and entry["remark"]:
                form.remark = entry["remark"]

        versions = {
            row.version_no: row
            for row in (
                await session.execute(
                    select(ArchiveFormVersion).where(ArchiveFormVersion.form_id == form.id)
                )
            ).scalars()
        }
        version = versions.get(1)
        if version is None:
            version = ArchiveFormVersion(form_id=form.id, version_no=1, status=1)
            session.add(version)
            await session.flush()
            created_versions += 1

        fields = SEED_FORM_FIELDS.get(entry["form_no"], [])
        if fields:
            existing_rows = {
                row.key: row
                for row in (
                    await session.execute(
                        select(ArchiveFormField).where(ArchiveFormField.version_id == version.id)
                    )
                ).scalars()
            }
            for order, spec in enumerate(fields, start=1):
                if spec["key"] in existing_rows:
                    # Phase 63：已存在的字段**跳过新增**，但幂等补 `editor` 配置
                    # （种子重跑即可收敛；线上靠迁移 0050 一次性补齐）。
                    row = existing_rows[spec["key"]]
                    wanted = (spec.get("options") or {}).get("editor")
                    if wanted and (row.options or {}).get("editor") != wanted:
                        row.options = {**(row.options or {}), "editor": wanted}
                    continue
                session.add(
                    ArchiveFormField(
                        version_id=version.id,
                        key=spec["key"],
                        label=spec["label"],
                        field_type=spec["field_type"],
                        required=spec.get("required", False),
                        options=spec.get("options"),
                        sort_order=order,
                    )
                )
                created_fields += 1

        # Phase 173：样板表再建一份 v2（新实例自动用它，历史实例仍绑 v1）
        if entry["form_no"] in V2_FORM_NOS:
            created_versions += await _seed_v2_version(
                session, form=form, versions=versions, form_no=entry["form_no"]
            )

    await session.flush()
    return {
        "forms": created_forms,
        "versions": created_versions,
        "fields": created_fields,
    }


async def main() -> None:
    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        report = await seed_forms(session)
        await session.commit()
    print(f"seed_forms 完成: {report}")


if __name__ == "__main__":
    asyncio.run(main())
