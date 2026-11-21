"""组织与账号矩阵（单一事实来源）—— 2026-11-18 起为《信息-2026年基础工作量统计表》**真实花名册**。

被种子脚本共同引用：
- `seed_quick_users.py`：只建/更新账号（登录页快捷账号 + 管理员）
- `seed_demo.py`：建栏目树 / 组织 / 账号 / 学年要求 / 任务 / 档案
- `seed_maintenance_demo.py`：教师端维护项（按 `TEACHERS` 铺开）
- `rebuild_real_roster.py`：清测试数据 + 按本矩阵重建（2026-11-18）

真实花名册口径（源表：信息-2026年基础工作量统计表.xls，17 人 × 3 个教研室/实验室）：

| 教研室 | 主任（DEPARTMENT_ADMIN） | 教师（TEACHER） |
| --- | --- | --- |
| 计算机应用教研室 | 刘跃娟(`030546`) | 赵峻(`079052`)、李学沧(`070748`)、么建欣(`079090`)、贾哲(`079059`)、罗微(`030741`) |
| 信息系统教研室 | 白雪峰(`030740`) | 韩晓乐(`070756`)、邢开原(`079054`)、葛洪东(`079091`)、刘圆圆(`079056`) |
| 学生部门 | 崔文娟(`004008`) | 毕禛(`079061`)、张秀秀(`079053`)、王然(`038972`)、赵雨晴(`070765`)、孙冉(`079003`) |

约定：
- **登录名 = 工号**（employee_no 同值，保留前导 0，按文本存）；
- 每室 1 名主任 → `DEPARTMENT_ADMIN`（前端 `isTeacher = roles.includes('TEACHER')`，
  主任**不**兼 TEACHER 角色，否则档案中心会掉进教师视图）；其余 14 人 `TEACHER`；
- 系统账号保留：超管 `GM`（张明）、学院管理员「院系管理员」（李建国）
  —— 源表没有学院管理员人选，这两个是系统运转的角色账号；
- 口令统一 `1234567890`（与 `LoginView.vue` 的 QUICK_PASSWORD 一致）。
"""

from __future__ import annotations

from dataclasses import dataclass

PASSWORD = "1234567890"

# 组织：code, name
# 学院沿用 C-JX「医学信息学系」（源表只给了教研室，学院不在本次重建范围）。
COLLEGES: list[tuple[str, str]] = [
    ("C-JX", "医学信息学系"),
]

# 组织：学院 code, 教研室 code, 教研室 name
# 「学生部门」在源表的「教研室（实验室）」列下，与两个教研室同级，按 ROOM 实体入库。
# 2026-11-18：生物信息（R-DZ-TX）/ 数理（R-DZ-DZ）是旧测试教研室，真实表里没有，不在此列。
ROOMS: list[tuple[str, str, str]] = [
    ("C-JX", "R-JX-RJ", "计算机应用教研室"),
    ("C-JX", "R-JX-AI", "信息系统教研室"),
    ("C-JX", "R-JX-XS", "学生部门"),
]

#: 「暂不设置档案」的教研室 code（2026-11-18 用户裁决：学生部门暂时不设置档案）。
#: 组织与人员照常保留，但**不生成**台账 / 维护项 / 年度任务——
#: `fill_dept_category_coverage.py`、`seed_maintenance_demo.py`、
#: `seed_demo.seed_requirements_and_tasks` 都必须尊重本集合；
#: 存量数据用 `clear_room_archives.py --room <code>` 清理。
ARCHIVE_EXCLUDED_ROOM_CODES: frozenset[str] = frozenset({"R-JX-XS"})


@dataclass(frozen=True)
class DemoAccount:
    username: str
    real_name: str
    role: str
    college: str | None
    room: str | None
    employee_no: str

    @property
    def is_teacher(self) -> bool:
        return self.role == "TEACHER"


ACCOUNTS: list[DemoAccount] = [
    # 超级管理员（无组织）
    DemoAccount("GM", "张明", "SUPER_ADMIN", None, None, "GM-0001"),
    # 学院管理员
    DemoAccount("院系管理员", "李建国", "COLLEGE_ADMIN", "C-JX", None, "C-JX-ADMIN"),
    # 教研室主任（每室 1 名，源表「说明」列 = 教研室主任）
    DemoAccount("030546", "刘跃娟", "DEPARTMENT_ADMIN", "C-JX", "R-JX-RJ", "030546"),
    DemoAccount("030740", "白雪峰", "DEPARTMENT_ADMIN", "C-JX", "R-JX-AI", "030740"),
    DemoAccount("004008", "崔文娟", "DEPARTMENT_ADMIN", "C-JX", "R-JX-XS", "004008"),
    # 教师（14 位；主任不兼 TEACHER，见文件头注释）
    DemoAccount("079052", "赵峻", "TEACHER", "C-JX", "R-JX-RJ", "079052"),
    DemoAccount("070748", "李学沧", "TEACHER", "C-JX", "R-JX-RJ", "070748"),
    DemoAccount("079090", "么建欣", "TEACHER", "C-JX", "R-JX-RJ", "079090"),
    DemoAccount("079059", "贾哲", "TEACHER", "C-JX", "R-JX-RJ", "079059"),
    DemoAccount("030741", "罗微", "TEACHER", "C-JX", "R-JX-RJ", "030741"),
    DemoAccount("070756", "韩晓乐", "TEACHER", "C-JX", "R-JX-AI", "070756"),
    DemoAccount("079054", "邢开原", "TEACHER", "C-JX", "R-JX-AI", "079054"),
    DemoAccount("079091", "葛洪东", "TEACHER", "C-JX", "R-JX-AI", "079091"),
    DemoAccount("079056", "刘圆圆", "TEACHER", "C-JX", "R-JX-AI", "079056"),
    DemoAccount("079061", "毕禛", "TEACHER", "C-JX", "R-JX-XS", "079061"),
    DemoAccount("079053", "张秀秀", "TEACHER", "C-JX", "R-JX-XS", "079053"),
    DemoAccount("038972", "王然", "TEACHER", "C-JX", "R-JX-XS", "038972"),
    DemoAccount("070765", "赵雨晴", "TEACHER", "C-JX", "R-JX-XS", "070765"),
    DemoAccount("079003", "孙冉", "TEACHER", "C-JX", "R-JX-XS", "079003"),
]

TEACHERS: list[DemoAccount] = [item for item in ACCOUNTS if item.is_teacher]
MANAGERS: list[DemoAccount] = [item for item in ACCOUNTS if not item.is_teacher]
