"""批量抽取的字段定义（Phase 22.3，生成文件——勿手改）。

来源：权威 85 表 docx 的表格表头（`scripts/extract_form_fields.py` 自动生成）。
规则：label=原表头（去空白）、key=c1..cn（列序技术标识）、text 类型、非必填、
**无默认值**（原表历史示例数据严禁进入 default_value）。精配的 18-1/01/11 与
矩阵表（19/35/41/45，待人工行列配置）及无独立物理表的 39 不在本文件
（21-2/40/78 有自己的物理表，但字段已精配，故也不由批量抽取覆盖）。

再生成：`python scripts/extract_form_fields.py`
"""

from __future__ import annotations

from typing import Any

FORM_FIELDS_GENERATED: dict[str, list[dict[str, Any]]] = {

    "18-2": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "课程名称", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "内容", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "职称", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "授课对象", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "学时数", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "18-3": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "课程名称", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "内容", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "职称", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "授课对象", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "学时数", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "18-4": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "职称", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "单位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "课程名称", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "对象", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "学时（理论/实验）", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "授课形式", "field_type": "text", "required": False, "options": {"source_column": 8}},
    ],
    "20": [
        {"key": "c1", "label": "实验课程名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "应开数", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "开出数", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "开出率", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "实验室开放情况", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "21-1": [
        {"key": "c1", "label": "实验实习项目名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "授课对象", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "是否开出", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "未开出原因", "field_type": "text", "required": False, "options": {"source_column": 5}},
    ],
    "22": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "25": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "27": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "29": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "30": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "31": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "32": [
        {"key": "c1", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "负责人", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "通知教师", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "课程", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "签字", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "33": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "36": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "37": [
        {"key": "c1", "label": "课程名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "授课教师", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "授课年班", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "授课学时", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "授课时间", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "听课教师", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "38": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "44": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "46": [
        {"key": "c1", "label": "制度、措施、效果", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "51": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "55": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "56": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "年级", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "专业", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "受何奖励", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "等级", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "57": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "年级", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "专业", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "奖罚原因", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "受何处分", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "60": [
        {"key": "c1", "label": "单位", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "投入资金", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "用途", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "效果", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "61": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "单价", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "数量", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "购置时间", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "用途", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "效果", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "62": [
        {"key": "c1", "label": "教室名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "使用面积（M2）", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "容纳人数", "field_type": "text", "required": False, "options": {"source_column": 4}},
    ],
    "63": [
        {"key": "c1", "label": "实验室名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "使用面积（M2）", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "容纳人数", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "仪器设备值", "field_type": "text", "required": False, "options": {"source_column": 5}},
    ],
    "64": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "使用面积（M2）", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "容纳人数", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "仪器设备值", "field_type": "text", "required": False, "options": {"source_column": 5}},
    ],
    "65": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "使用面积（M2）", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "容纳人数", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "仪器设备值", "field_type": "text", "required": False, "options": {"source_column": 5}},
    ],
    "66": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "使用面积（M2）", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "容纳人数", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "仪器设备值", "field_type": "text", "required": False, "options": {"source_column": 5}},
    ],
    "67": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "使用面积（M2）", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "容纳人数", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "仪器设备值", "field_type": "text", "required": False, "options": {"source_column": 5}},
    ],
    "68": [
        {"key": "c1", "label": "基地名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "建立地点", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "建立时间", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "使用时间", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "接待学生数", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "69": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "主编", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "单位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "出版社", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "出版日期", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "使用日期", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "教材类别", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "批准使用单位", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "70": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "主编", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "单位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "出版社", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "出版日期", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "使用日期", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "教材类别", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "批准使用单位", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "71": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "主编", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "单位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "出版社", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "出版日期", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "使用日期", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "教材类别", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "批准使用单位", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "72": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "编者姓名", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "地位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "出版社", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "出版日期", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "使用日期", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "教材类别", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "获奖情况", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "73": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "编者姓名", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "地位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "出版社", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "出版日期", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "使用日期", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "教材类别", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "获奖情况", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "74": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "编者姓名", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "地位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "出版社", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "出版日期", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "使用日期", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "教材类别", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "获奖情况", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "75": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "开发单位", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "使用单位", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "投入资金", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "应用效果", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "76": [
        {"key": "c1", "label": "录像教材名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "数量", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "应用效果", "field_type": "text", "required": False, "options": {"source_column": 4}},
    ],
    "80": [
        {"key": "c1", "label": "题目", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "作者", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "名次", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "刊物", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "级别", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "81": [
        {"key": "c1", "label": "题目", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "作者", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "名次", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "刊物", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "级别", "field_type": "text", "required": False, "options": {"source_column": 7}},
    ],
    "82": [
        {"key": "c1", "label": "名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "出版单位", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "出版时间", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "作者姓名", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "地位", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "83": [
        {"key": "c1", "label": "会议名称", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "参加者姓名", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "是否主持", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "时间", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "地点", "field_type": "text", "required": False, "options": {"source_column": 6}},
        {"key": "c6", "label": "会议级别", "field_type": "text", "required": False, "options": {"source_column": 7}},
        {"key": "c7", "label": "论文名称", "field_type": "text", "required": False, "options": {"source_column": 8}},
        {"key": "c8", "label": "是否宣读", "field_type": "text", "required": False, "options": {"source_column": 9}},
    ],
    "84": [
        {"key": "c1", "label": "制度、措施", "field_type": "text", "required": False, "options": {"source_column": 1}},
    ],
    "85-1": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "职称", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "受何奖励", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "奖励级别", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "奖励时间", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
    "85-2": [
        {"key": "c1", "label": "姓名", "field_type": "text", "required": False, "options": {"source_column": 2}},
        {"key": "c2", "label": "职称", "field_type": "text", "required": False, "options": {"source_column": 3}},
        {"key": "c3", "label": "受何处分", "field_type": "text", "required": False, "options": {"source_column": 4}},
        {"key": "c4", "label": "处分原因", "field_type": "text", "required": False, "options": {"source_column": 5}},
        {"key": "c5", "label": "处分时间", "field_type": "text", "required": False, "options": {"source_column": 6}},
    ],
}

# 空白占位框（无表头可抽，待人工配置）：[]
