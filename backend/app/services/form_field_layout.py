"""表单字段的**版面约定**（Phase 173）：提示语 / PDF 标题模式 / 单元格绑定。

设计见 `docs/phase173-form-preview-and-pdf-binding.md`。三条约定：

- **`ui_hint`**：给填写人看的提示（「从创建、发展、主要大事迹等方面填写」）。
  **只进填写页与预览页，永不进 PDF** —— 它以前被当成了 `label`，于是 PDF 里
  一张表出现两个标题，提示语还排在最上面像正文；
- **`pdf_label_mode`**：`show`（默认，正式字段标题）/ `hidden`（提示语，PDF 不打印标题）。
  只在**合成版**（无模板/填充失败）生效 —— 模板填充时标题来自原表格子，不另印；
- **`pdf_binding`**：字段写到模板的哪个格子。带 `replace_cell_content` 的绑定会
  **先清空格子**，这正是原表框内提示语被清掉的地方（不需要另建 v2 模板）。

本模块是**纯函数 + 纯数据**：不 import ORM、不碰数据库，因此迁移、种子脚本、
渲染器与测试可以共用同一份配置，不会各抄一份然后悄悄漂移。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
PDF_LABEL_SHOW = "show"
PDF_LABEL_HIDDEN = "hidden"
PDF_LABEL_MODES = (PDF_LABEL_SHOW, PDF_LABEL_HIDDEN)

MODE_REPLACE = "replace_cell_content"
MODE_APPEND = "append_cell_content"
MODE_MATRIX = "matrix_cell"
MODE_ROW_TABLE = "row_table"
BINDING_MODES = (MODE_REPLACE, MODE_APPEND, MODE_MATRIX, MODE_ROW_TABLE)

RENDER_MODE_TEMPLATE_FILL = "template_fill"
FALLBACK_SYNTHETIC_ONLY = "synthetic_only"

EDITOR_MARKDOWN = "markdown"


# --------------------------------------------------------------------------- #
# 绑定
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PdfBinding:
    """字段 → 模板单元格的绑定。

    `row` / `column` 是**网格坐标**（合并格用其左上角；`table.cell(r, c)` 会自动
    归到合并后的那个真实格子）。`prefix` / `suffix` 用于把数字字段拼成人话
    （表 23 的「等共 N 人」），`columns` 仅 `row_table` 模式使用。
    """

    table_index: int
    row: int
    column: int
    mode: str = MODE_REPLACE
    prefix: str = ""
    suffix: str = ""
    columns: tuple[int, ...] = ()

    @property
    def is_append(self) -> bool:
        return self.mode == MODE_APPEND


def _as_index(value: Any) -> int | None:
    """非负整数索引；其余（含 bool、浮点、字符串数字）一律视为配置错误。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def options_mapping(options: Any) -> dict[str, Any]:
    """历史脏数据可能是 JSON 数组/标量；字段 options 只接受对象，其余按空配置处理。"""
    return options if isinstance(options, dict) else {}


def binding_error_of(options: dict[str, Any] | None) -> str | None:
    """绑定配置是否可用；返回**人话原因**，`None` 表示没配（或配置正常）。"""
    label_mode = options_mapping(options).get("pdf_label_mode")
    if label_mode is not None and label_mode not in PDF_LABEL_MODES:
        return f"pdf_label_mode 不支持：{label_mode}"
    raw = options_mapping(options).get("pdf_binding")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return "pdf_binding 必须是对象"
    for key in ("table_index", "row", "column"):
        if _as_index(raw.get(key)) is None:
            return f"pdf_binding.{key} 必须是非负整数"
    mode = raw.get("mode", MODE_REPLACE)
    if mode not in BINDING_MODES:
        return f"pdf_binding.mode 不支持：{mode}"
    columns = raw.get("columns")
    if columns is not None:
        if not isinstance(columns, (list, tuple)) or any(
            _as_index(item) is None for item in columns
        ):
            return "pdf_binding.columns 必须是非负整数数组"
    return None


def pdf_binding_of(options: dict[str, Any] | None) -> PdfBinding | None:
    """解析绑定；没配或配错都返回 `None`（配错由审计脚本单独报）。"""
    if binding_error_of(options) is not None:
        return None
    raw = options_mapping(options).get("pdf_binding")
    if not isinstance(raw, dict):
        return None
    columns = raw.get("columns")
    return PdfBinding(
        table_index=int(raw["table_index"]),
        row=int(raw["row"]),
        column=int(raw["column"]),
        mode=str(raw.get("mode") or MODE_REPLACE),
        prefix=str(raw.get("prefix") or ""),
        suffix=str(raw.get("suffix") or ""),
        columns=tuple(int(item) for item in columns) if isinstance(columns, list) else (),
    )


def has_pdf_binding(options: dict[str, Any] | None) -> bool:
    return pdf_binding_of(options) is not None


# --------------------------------------------------------------------------- #
# 标签 / 提示
# --------------------------------------------------------------------------- #
def ui_hint_of(options: dict[str, Any] | None) -> str:
    """填写页提示；空字符串表示没配。"""
    value = options_mapping(options).get("ui_hint")
    return value.strip() if isinstance(value, str) else ""


def pdf_label_mode_of(options: dict[str, Any] | None) -> str:
    value = options_mapping(options).get("pdf_label_mode")
    return value if value in PDF_LABEL_MODES else PDF_LABEL_SHOW


def pdf_label_hidden(options: dict[str, Any] | None) -> bool:
    return pdf_label_mode_of(options) == PDF_LABEL_HIDDEN


def is_markdown_options(options: dict[str, Any] | None) -> bool:
    return options_mapping(options).get("editor") == EDITOR_MARKDOWN


def build_options(
    *,
    editor: str | None = None,
    ui_hint: str | None = None,
    pdf_label_mode: str | None = None,
    binding: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """拼 `archive_form_field.options`（跳过空值，避免写入一堆 null）。"""
    options: dict[str, Any] = dict(extra or {})
    if editor:
        options["editor"] = editor
    if ui_hint:
        options["ui_hint"] = ui_hint
    if pdf_label_mode:
        options["pdf_label_mode"] = pdf_label_mode
    if binding:
        options["pdf_binding"] = binding
    return options


# --------------------------------------------------------------------------- #
# 版本布局
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class LayoutOptions:
    """`archive_form_version.layout_options` 的解析结果（NULL 时全取默认值）。"""

    render_mode: str = RENDER_MODE_TEMPLATE_FILL
    fallback: str = FALLBACK_SYNTHETIC_ONLY
    meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    footer: dict[str, Any] = field(default_factory=dict)


def resolve_layout_options(raw: dict[str, Any] | None) -> LayoutOptions:
    data = raw if isinstance(raw, dict) else {}
    meta = data.get("meta")
    footer = data.get("footer")
    return LayoutOptions(
        render_mode=str(data.get("render_mode") or RENDER_MODE_TEMPLATE_FILL),
        # 唯一支持的回退策略：丢掉模板重画。写别的值也不允许拼页。
        fallback=FALLBACK_SYNTHETIC_ONLY,
        meta=meta if isinstance(meta, dict) else {},
        footer=footer if isinstance(footer, dict) else {},
    )


# --------------------------------------------------------------------------- #
# 配置真源：文档型表的提示语字段（批次 3）
# --------------------------------------------------------------------------- #
# 表号 → (字段 key, 正式 label, 填写提示)。原表框内那行提示语**原样**搬进 ui_hint。
DOC_HINT_FIELDS: dict[str, tuple[str, str, str]] = {
    "1": ("history", "发展史内容", "从创建、发展、主要大事迹等方面填写"),
    "13": ("plan_effect", "教师培养规划与效果", "填写规划、措施、效果"),
    "16": ("plan_effect", "课程建设规划与效果", "填写规划、措施、效果"),
    "22": ("c1", "试讲制度内容", "填写制度、措施及相关要求"),
    "25": ("c1", "集体备课制度内容", "填写制度、措施及相关要求"),
    "27": ("c1", "教学法活动制度内容", "填写制度、措施及相关要求"),
    "29": ("c1", "教案书写制度内容", "填写制度、措施及相关要求"),
    "30": ("c1", "实习教案制度内容", "填写制度、措施及相关要求"),
    "31": ("c1", "授课通知制度内容", "填写制度、措施及相关要求"),
    "33": ("c1", "授课质量评价制度内容", "填写制度、措施及相关要求"),
    "36": ("c1", "听课制度内容", "填写制度、措施及相关要求"),
    "38": ("c1", "教学任务书管理制度内容", "填写制度、措施及相关要求"),
    "40": ("content_text", "制度内容", "填写制度、措施及相关要求"),
    "44": ("c1", "教学秩序检查制度内容", "填写制度、措施及相关要求"),
    "46": ("c1", "毕业生评价制度内容", "填写制度、措施、效果"),
    "51": ("c1", "考教分离制度内容", "填写制度、措施及相关要求"),
    # 表 55 不在原始清单里，是 Phase 173 的全量审计扫出来的同一毛病（1×1 框、
    # 单字段、label 就是「制度、措施」），一并修正 —— 留一张不改，审计就永远红着。
    "55": ("c1", "毕业实习制度内容", "填写制度、措施及相关要求"),
    # 表 77 已于 Phase 208 移出本清单：源表只有「图书」「期刊」两张物理表，
    # 框内那行提示语属于表 78 的内容，`plan` 是 Phase 177 归属修正后遗留的误归属字段。
    "78": ("content_text", "规划内容", "填写思路、目标、措施"),
    "84": ("c1", "教师奖惩制度内容", "填写制度、措施及相关要求"),
}

# 这批表原文都是「一张 1×1 的书写框」：正文写进第 0 张表的 (0,0)，
# `replace_cell_content` 顺手把框内的提示语清掉 —— 表 16 框里的「2007-2010年 系课程建设」
# 属于历史示例数据，同样不该出现在新生成的 PDF 里。
TEXT_BOX_BINDING: dict[str, Any] = {
    "table_index": 0,
    "row": 0,
    "column": 0,
    "mode": MODE_REPLACE,
}


def doc_hint_options(form_no: str) -> dict[str, Any] | None:
    """按表号取文档型字段的 options（未列入的表返回 None）。"""
    spec = DOC_HINT_FIELDS.get(form_no)
    if spec is None:
        return None
    _key, _label, hint = spec
    return build_options(
        editor=EDITOR_MARKDOWN,
        ui_hint=hint,
        pdf_label_mode=PDF_LABEL_HIDDEN,
        binding=TEXT_BOX_BINDING,
    )


# --------------------------------------------------------------------------- #
# 配置真源：补充单元格绑定（Phase 188 第 5 批）
# --------------------------------------------------------------------------- #
# **为什么还需要这张表**（`DOC_HINT_FIELDS` 已经覆盖了一批 1×1 框）：
#
# `DOC_HINT_FIELDS` 解决的是「框里的提示语被当成了字段名」，顺手补了绑定；
# 但下面这 6 张表的毛病是**只有绑定缺失**，文案与结构都不用动：
#
# - 表 42/43：1×1 框本来就是空的（没有提示语可清），label 也已经是正式名，
#   可它们**没有任何 pdf_binding** → `fill_template_by_bindings` 里 `bound=0`，
#   永远 `ok=False` → 填值 PDF 一直退回合成版（空白预览是原表、填完不是，用户报的就是这个）；
# - 表 11/19：矩阵表，数据在 `content.cells`（`行__列` 为键），必须走 `matrix_cell`
#   才能按原表的行列坐标铺格；
# - 表 79-1/79-2：`composite` 型，但源表是「序号 + 5 列」的 20 行清单，
#   5 个扁平字段要落到**表体第一行**的对应列，而不是另起一段。
#
# 坐标全部按源 docx 实测（`physical_positions` 的物理表索引 → 模板内 0 起）：
#
# | 表 | 源表尺寸 | 表体起点 | 说明 |
# |----|---------|---------|------|
# | 11 | 22×8 | r2,c1 | 列 1=合计，2/3、4/5、6/7 = 三档年龄的（人数,%）|
# | 19 | 5×10 ×2 | r2,c1 | 第 0 张=人数版、第 1 张=学时版，9 列密排 |
# | 79-1 / 79-2 | 20×6 | r1,c1 | 序号在列 0，数据 5 列 |
FIELD_BINDINGS: dict[str, dict[str, dict[str, Any]]] = {
    # 表 42/43：空书写框，补绑定即可（label / 提示语都正确，不动）
    "42": {"record": TEXT_BOX_BINDING},
    "43": {"summary": TEXT_BOX_BINDING},
    # 表 11：源表 8 列 = 合计 + 三档年龄 ×（人数/%）。数据模型只有 4 列
    # （合计 + 三档人数），故显式指定物理列 1/2/4/6 —— 不能靠「顺序密排」，
    # 否则「50岁以上」会写进「%」列。三个 % 列留空（数据模型里没有这一列）。
    "11": {
        "stats": {
            "table_index": 0,
            "row": 2,
            "column": 1,
            "mode": MODE_MATRIX,
            "columns": [1, 2, 4, 6],
        }
    },
    # 表 19：两张同构表 —— 表 0 是人数版、表 1 是学时版；9 个逻辑列 = 物理列 1..9。
    "19": {
        "stats_persons": {
            "table_index": 0,
            "row": 2,
            "column": 1,
            "mode": MODE_MATRIX,
        },
        "stats_hours": {
            "table_index": 1,
            "row": 2,
            "column": 1,
            "mode": MODE_MATRIX,
        },
    },
    # 表 77（Phase 208）：源表两张物理表 —— 表 0 是图书（r0 表头「种类/公共图书/…」，
    # r1 才是「册数」数据行）、表 1 是期刊（r0/r1 两层表头，r2 才是数据行）。
    # 之前两个矩阵**一个绑定都没有**（数字全丢），`plan` 却绑到表 0 的 (0,0) ——
    # 那里是表头「种类」，`replace_cell_content` 一清格就把表头抹掉。
    # 矩阵按 options.columns 顺序铺格：books 5 列 → 物理列 1..5；periodicals 4 列 → 1..4。
    "77": {
        "books": {"table_index": 0, "row": 1, "column": 1, "mode": MODE_MATRIX},
        "periodicals": {"table_index": 1, "row": 2, "column": 1, "mode": MODE_MATRIX},
    },
    # 表 79-1/79-2：5 个扁平字段各落一格（源表列 0 是「序号」，由表自身留空）
    "79-1": {
        "name": {"table_index": 0, "row": 1, "column": 1, "mode": MODE_REPLACE},
        "leader": {"table_index": 0, "row": 1, "column": 2, "mode": MODE_REPLACE},
        "period": {"table_index": 0, "row": 1, "column": 3, "mode": MODE_REPLACE},
        "level": {"table_index": 0, "row": 1, "column": 4, "mode": MODE_REPLACE},
        "remark": {"table_index": 0, "row": 1, "column": 5, "mode": MODE_REPLACE},
    },
    "79-2": {
        "name": {"table_index": 0, "row": 1, "column": 1, "mode": MODE_REPLACE},
        "author": {"table_index": 0, "row": 1, "column": 2, "mode": MODE_REPLACE},
        "rank": {"table_index": 0, "row": 1, "column": 3, "mode": MODE_REPLACE},
        "time": {"table_index": 0, "row": 1, "column": 4, "mode": MODE_REPLACE},
        "level": {"table_index": 0, "row": 1, "column": 5, "mode": MODE_REPLACE},
    },
}


def field_bindings(form_no: str) -> dict[str, dict[str, Any]]:
    """表号 → `{字段 key: pdf_binding}`：1×1 框（`DOC_HINT_FIELDS`）+ 补充绑定。

    两处配置合成**一张视图**，调用方（种子 / 迁移 / 审计 / 测试）只认这个函数，
    不会出现「种子配了、迁移漏了」这种各写一份的漂移。
    """
    bindings: dict[str, dict[str, Any]] = {}
    spec = DOC_HINT_FIELDS.get(form_no)
    if spec is not None:
        bindings[spec[0]] = TEXT_BOX_BINDING
    bindings.update(FIELD_BINDINGS.get(form_no) or {})
    return bindings


def apply_field_bindings(
    form_no: str, fields: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """把 `field_bindings(form_no)` 合进字段 `options`（纯函数，浅拷贝）。

    只在真的命中时才新建列表：`SEED_FORM_FIELDS` 里多张表**共享同一个字段列表对象**
    （表 23/24 共用一份），无脑重建会打散别名。
    """
    bindings = field_bindings(form_no)
    if not bindings:
        return fields
    patched = [
        (
            {
                **spec,
                "options": {**(spec.get("options") or {}), "pdf_binding": bindings[key]},
            }
            if (key := str(spec.get("key", ""))) in bindings
            else spec
        )
        for spec in fields
    ]
    return patched


# --------------------------------------------------------------------------- #
# 配置真源：v2 字段集（批次 4，表 1 / 23 / 24 / 26 / 28）
# --------------------------------------------------------------------------- #
def _b(table: int, row: int, column: int, mode: str = MODE_REPLACE, **extra: Any) -> dict:
    binding: dict[str, Any] = {"table_index": table, "row": row, "column": column, "mode": mode}
    binding.update(extra)
    return binding


_TEXT = "text"
_NUMBER = "number"
_TEXTAREA = "textarea"


def _field(
    key: str,
    label: str,
    field_type: str,
    *,
    binding: dict[str, Any] | None = None,
    ui_hint: str | None = None,
    label_hidden: bool = False,
    editor: str | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "field_type": field_type,
        "required": False,
        "options": build_options(
            editor=editor,
            ui_hint=ui_hint,
            pdf_label_mode=PDF_LABEL_HIDDEN if label_hidden else None,
            binding=binding,
        ),
    }


# 表 23/24：源表 5 行 × 9 列（合并格），坐标见方案 §6.1
_TRIAL_FIELDS: list[dict[str, Any]] = [
    _field("name", "姓名", _TEXT, binding=_b(0, 0, 1)),
    _field("title", "职称", _TEXT, binding=_b(0, 0, 3)),
    _field("education", "学历", _TEXT, binding=_b(0, 0, 5)),
    _field("graduate_school", "毕业学校", _TEXT, binding=_b(0, 0, 8)),
    _field("graduation_date", "毕业日期", _TEXT, binding=_b(0, 1, 8)),
    _field("host", "主持人", _TEXT, binding=_b(0, 2, 1)),
    _field("time", "时间", _TEXT, binding=_b(0, 2, 3)),
    _field("place", "地点", _TEXT, binding=_b(0, 2, 7)),
    _field("attendees", "参加人员", _TEXT, binding=_b(0, 3, 1)),
    _field(
        "attendee_count",
        "参加人数",
        _NUMBER,
        # 源表是「＿＿等共＿＿人」一个长格：人数接在参加人员后面，拼成「张三，共 5 人」
        binding=_b(0, 3, 1, MODE_APPEND, prefix="，共 ", suffix=" 人"),
    ),
    _field(
        "record",
        "试讲内容与记录",
        _TEXTAREA,
        binding=_b(0, 1, 1),
        editor=EDITOR_MARKDOWN,
        label_hidden=True,
    ),
    # 「讲评：」是源表格子里的正式小标题，保留它、把正文接在后面
    _field(
        "comments",
        "讲评",
        _TEXTAREA,
        binding=_b(0, 4, 0, MODE_APPEND),
        editor=EDITOR_MARKDOWN,
        label_hidden=True,
    ),
]

_FORM_26_FIELDS: list[dict[str, Any]] = [
    _field("office", "教研室", _TEXT, binding=_b(0, 0, 1)),
    _field("host", "主持人", _TEXT, binding=_b(0, 0, 3)),
    # 「记 录：」是源表格子里的小标题 → 追加在它后面
    _field(
        "content",
        "备课内容与记录",
        _TEXTAREA,
        binding=_b(0, 1, 0, MODE_APPEND),
        editor=EDITOR_MARKDOWN,
        label_hidden=True,
    ),
    _field("recorder", "记录人", _TEXT),
    _field("record_date", "记录日期", _TEXT),
]

_FORM_28_FIELDS: list[dict[str, Any]] = [
    _field("office", "教研室", _TEXT, binding=_b(0, 0, 1)),
    _field("host", "主持人", _TEXT, binding=_b(0, 0, 5)),
    _field("lecturer", "主讲人", _TEXT, binding=_b(0, 1, 1)),
    _field("place", "地点", _TEXT, binding=_b(0, 1, 4)),
    _field("attendees", "参加人数", _NUMBER, binding=_b(0, 1, 8)),
    _field(
        "content",
        "活动内容与记录",
        _TEXTAREA,
        binding=_b(0, 2, 0),
        editor=EDITOR_MARKDOWN,
        label_hidden=True,
    ),
    _field("recorder", "记录人", _TEXT),
    _field("record_date", "记录日期", _TEXT),
]

# 表 26/28 原文没有记录人/日期格子 → 由版式配置统一补在文末（见 layout_options.footer）
_RECORD_FOOTER: dict[str, Any] = {
    "fields": ["recorder", "record_date"],
    "separator": "　　",
}

V2_FIELD_SETS: dict[str, list[dict[str, Any]]] = {
    "1": [_field("history", "发展史内容", _TEXTAREA, binding=TEXT_BOX_BINDING, ui_hint=DOC_HINT_FIELDS["1"][2], label_hidden=True, editor=EDITOR_MARKDOWN)],
    "23": _TRIAL_FIELDS,
    "24": _TRIAL_FIELDS,
    "26": _FORM_26_FIELDS,
    "28": _FORM_28_FIELDS,
}

V2_LAYOUT_OPTIONS: dict[str, dict[str, Any]] = {
    # 26 的 v2 模板把记录人/日期钉进了原表内嵌行（占位符已填），footer 只在
    # 退回 v1 模板时才补 —— `apply_layout_footer(skip=filled_keys)` 负责去重。
    "26": {"render_mode": RENDER_MODE_TEMPLATE_FILL, "fallback": FALLBACK_SYNTHETIC_ONLY, "footer": _RECORD_FOOTER},
    "28": {"render_mode": RENDER_MODE_TEMPLATE_FILL, "fallback": FALLBACK_SYNTHETIC_ONLY, "footer": _RECORD_FOOTER},
}

# 走 v2 的样板表（历史实例仍绑 v1，不动）
V2_FORM_NOS: tuple[str, ...] = ("1", "23", "24", "26", "28")

# 模板在存储里的对象键（与 v1 同前缀，只换版本段）
TEMPLATE_OBJECT_PREFIX = "form-templates"


def simsun_template_object_key(form_no: str) -> str:
    """宋体模板的对象键（Phase 174）。

    为什么**换路径而不是原地覆盖** v1 对象：v1 的 `form-templates/{表号}/v1/template.docx`
    是历史归档件的字体版式凭据（Phase 17 铁律：模板修改=新版本，旧版本不覆盖）。
    宋体模板另存一份、只把**当前生效版本**指过来，旧对象留着，历史仍可复现。
    """
    return f"{TEMPLATE_OBJECT_PREFIX}/{form_no}/simsun/template.docx"


def v2_template_object_key(form_no: str) -> str:
    """v2 版本用的模板键 —— Phase 174 起与宋体模板共用同一个对象。"""
    return simsun_template_object_key(form_no)


def source_style_template_object_key(form_no: str) -> str:
    """原表样式模板的对象键（Phase 185）。

    与 Phase 174 的宋体模板同理：**新对象、不覆盖旧对象**。
    `form-templates/{表号}/simsun/` 是「全体宋体」时期的版式凭据，这份是
    「标题楷体 + 表头宋体/Times New Roman」的版本，两者都留着，历史归档件仍可复现。
    """
    return f"{TEMPLATE_OBJECT_PREFIX}/{form_no}/source-style/template.docx"


__all__ = [
    "BINDING_MODES",
    "DOC_HINT_FIELDS",
    "EDITOR_MARKDOWN",
    "FALLBACK_SYNTHETIC_ONLY",
    "FIELD_BINDINGS",
    "LayoutOptions",
    "MODE_APPEND",
    "MODE_MATRIX",
    "MODE_REPLACE",
    "MODE_ROW_TABLE",
    "PDF_LABEL_HIDDEN",
    "PDF_LABEL_MODES",
    "PDF_LABEL_SHOW",
    "PdfBinding",
    "RENDER_MODE_TEMPLATE_FILL",
    "TEXT_BOX_BINDING",
    "V2_FIELD_SETS",
    "V2_FORM_NOS",
    "V2_LAYOUT_OPTIONS",
    "apply_field_bindings",
    "binding_error_of",
    "build_options",
    "doc_hint_options",
    "field_bindings",
    "has_pdf_binding",
    "is_markdown_options",
    "options_mapping",
    "pdf_binding_of",
    "pdf_label_hidden",
    "pdf_label_mode_of",
    "resolve_layout_options",
    "simsun_template_object_key",
    "source_style_template_object_key",
    "ui_hint_of",
    "v2_template_object_key",
]
