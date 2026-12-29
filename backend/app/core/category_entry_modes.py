"""81 个叶栏目的「填报类型」清单（2026-11-19 用户给定）。

每一项档案条目（T01…T85-2）到底怎么维护，是**栏目固有属性**，不该每建一份档案再问一次。
本模块是该口径的唯一事实来源，`scripts/apply_category_entry_modes.py` 据此写库：

```text
UPLOAD  文件上传   维护的老师上传 word 文档（如 T01 发展史、T26 集体备课记录）
FORM    表格       多人填写在线表格，最后由一个老师负责审查，另配佐证材料（word 上传）
AUTO    自动计算   由其他表格汇总得出（T19 教师授课情况汇总），不单独填报
```

第二列 `needs_evidence` 对应清单里额外的「佐证材料」列 —— 17 项需要另附佐证 word。
注意其中 `T14-1 / T42 / T84` 属「文件上传 + 佐证材料」：正文与佐证是两份上传，不是一份。

与库里的对应关系（`scripts/apply_category_entry_modes.py` 执行）：

- `archive_category.entry_mode` / `needs_evidence` 落本表；
- `UPLOAD` 类栏目 `allowed_extensions = ['.doc', '.docx']`（白名单按栏目收窄，word 以外收不了）；
- 该栏目下**存量档案**的 `archive_mode` 同步回填：
  `UPLOAD → ATTACHMENT_ONLY`、`FORM/AUTO → FORM_AND_ATTACHMENT`。

口径提醒：`T01 / T26 / T29` 在演示库里其实各有一张在线表格模板（发展史、集体备课记录、教案），
但用户清单把它们定为「文件上传」。以清单为准；哪天要改回「表格」，改这里一行再重跑脚本即可。
"""

from __future__ import annotations

from typing import Final, Literal

EntryMode = Literal["UPLOAD", "FORM", "AUTO"]

# 类型 → 中文名（前端另有一份，别在接口里返中文）
ENTRY_MODE_LABELS: Final[dict[str, str]] = {
    "UPLOAD": "文件上传",
    "FORM": "表格",
    "AUTO": "自动计算",
}

# 文件上传类允许的扩展名（word 文档）
UPLOAD_EXTENSIONS: Final[list[str]] = [".doc", ".docx"]

# code → (entry_mode, needs_evidence)
CATEGORY_ENTRY_MODES: Final[dict[str, tuple[str, bool]]] = {
    "T01": ("UPLOAD", False),
    # 2026-12-23：T02 拆成 T02-1 院系历届负责人 + T02-2 教研室历届负责人（两张表，标题同原表）
    "T02-1": ("FORM", False),
    "T02-2": ("FORM", False),
    "T03": ("FORM", False),
    "T04": ("FORM", False),
    "T05": ("FORM", False),
    "T06": ("FORM", False),
    "T07": ("FORM", False),
    "T08": ("FORM", False),
    "T09": ("FORM", False),
    "T10": ("FORM", False),
    "T11": ("FORM", False),
    "T12": ("FORM", False),
    "T13": ("UPLOAD", False),
    "T14-1": ("FORM", True),
    "T15": ("FORM", False),
    "T16": ("UPLOAD", False),
    "T17": ("FORM", False),
    "T18-1": ("FORM", False),
    "T18-2": ("FORM", False),
    "T18-3": ("FORM", False),
    "T18-4": ("FORM", False),
    "T19": ("AUTO", False),
    "T20": ("FORM", False),
    "T21-1": ("FORM", False),
    "T21-2": ("FORM", False),
    "T22": ("UPLOAD", False),
    "T23": ("UPLOAD", False),
    "T24": ("UPLOAD", False),
    "T25": ("UPLOAD", False),
    "T26": ("UPLOAD", False),
    "T27": ("UPLOAD", False),
    "T28": ("UPLOAD", False),
    "T29": ("UPLOAD", False),
    "T30": ("UPLOAD", False),
    "T31": ("UPLOAD", False),
    # 2026-12-22 用户口径：「表32改为直接上传的文件类型」—— 教师授课通知记录改为文件上传
    "T32": ("UPLOAD", False),
    "T33": ("UPLOAD", False),
    "T35": ("FORM", False),
    "T36": ("UPLOAD", False),
    "T37": ("FORM", False),
    "T38": ("UPLOAD", False),
    "T39": ("UPLOAD", False),
    "T40": ("UPLOAD", False),
    "T41": ("FORM", False),
    "T42": ("UPLOAD", True),
    "T43": ("UPLOAD", False),
    "T44": ("UPLOAD", False),
    "T45": ("FORM", False),
    "T46": ("UPLOAD", False),
    # 2026-12-23 用户口径：「表T08 毕业生工作表现信息反馈表改为文件上传类型」
    "T47": ("UPLOAD", False),
    "T51": ("UPLOAD", False),
    "T55": ("UPLOAD", False),
    "T56": ("FORM", False),
    "T57": ("FORM", False),
    "T60": ("FORM", False),
    "T61": ("FORM", False),
    "T62": ("FORM", False),
    "T63": ("FORM", False),
    "T64": ("FORM", False),
    "T65": ("FORM", False),
    "T66": ("FORM", False),
    "T67": ("FORM", False),
    "T68": ("FORM", False),
    "T69": ("FORM", True),
    "T70": ("FORM", True),
    "T71": ("FORM", True),
    "T72": ("FORM", True),
    "T73": ("FORM", True),
    "T74": ("FORM", True),
    "T75": ("FORM", False),
    "T76": ("FORM", False),
    "T77": ("FORM", False),
    "T78": ("UPLOAD", False),
    "T79-1": ("FORM", True),
    "T79-2": ("FORM", True),
    "T80": ("FORM", True),
    "T81": ("FORM", True),
    "T82": ("FORM", True),
    "T83": ("FORM", True),
    "T84": ("UPLOAD", True),
    "T85-1": ("FORM", True),
    "T85-2": ("FORM", True),
}


def archive_mode_of(entry_mode: str) -> str:
    """填报类型 → 建档模式（与 `archive_service.default_archive_mode_for_category` 同口径）。"""
    return "ATTACHMENT_ONLY" if str(entry_mode).upper() == "UPLOAD" else "FORM_AND_ATTACHMENT"


def counts() -> dict[str, int]:
    """给验证与报告用：各类多少项、多少项要佐证材料。"""
    result = {"UPLOAD": 0, "FORM": 0, "AUTO": 0, "evidence": 0}
    for mode, needs in CATEGORY_ENTRY_MODES.values():
        result[mode] += 1
        if needs:
            result["evidence"] += 1
    return result
