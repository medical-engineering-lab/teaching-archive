"""演示环境的组织与账号矩阵（单一事实来源）。

被两个种子脚本共同引用：
- `seed_quick_users.py`：只建/更新账号（登录页快捷账号 + 演示管理员）
- `seed_demo.py`：建栏目树 / 组织 / 账号 / 学年要求 / 任务 / 档案

矩阵设计（每个教研室 2 名教师 + 1 名教研管理员，每个学院 1 名院系管理员）：

| 学院 | 教研室 | 教研管理员 | 教师 |
| --- | --- | --- | --- |
| 计算机学院 | 软件教研室 | 教研管理员 | 张三(`1`)、王小明(`wangxm`) |
| 计算机学院 | 人工智能教研室 | `AI-ADMIN` | 李晓梅(`lixm`)、张伟(`zhangwei`) |
| 电子工程学院 | 通信教研室 | `TX-ADMIN` | 刘芳(`liufang`)、陈志强(`chenzq`) |
| 电子工程学院 | 电子信息教研室 | `DZ-ROOM-ADMIN` | 赵敏(`zhaomin`)、周海燕(`zhouhy`) |

另有：超管 `GM`（无组织）、计算机学院院系管理员「院系管理员」、电子工程学院院系管理员 `DZ-ADMIN`。
口令统一 `1234567890`（与 `LoginView.vue` 的 QUICK_PASSWORD 一致）。
"""

from __future__ import annotations

from dataclasses import dataclass

PASSWORD = "1234567890"

# 组织：code, name
COLLEGES: list[tuple[str, str]] = [
    ("C-JX", "计算机学院"),
    ("C-DZ", "电子工程学院"),
]

# 组织：学院 code, 教研室 code, 教研室 name
ROOMS: list[tuple[str, str, str]] = [
    ("C-JX", "R-JX-RJ", "软件教研室"),
    ("C-JX", "R-JX-AI", "人工智能教研室"),
    ("C-DZ", "R-DZ-TX", "通信教研室"),
    ("C-DZ", "R-DZ-DZ", "电子信息教研室"),
]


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
    DemoAccount("DZ-ADMIN", "赵德海", "COLLEGE_ADMIN", "C-DZ", None, "C-DZ-ADMIN"),
    # 教研管理员（每个教研室 1 名）
    DemoAccount("教研管理员", "王海峰", "DEPARTMENT_ADMIN", "C-JX", "R-JX-RJ", "R-JX-RJ-ADMIN"),
    DemoAccount("AI-ADMIN", "孙丽", "DEPARTMENT_ADMIN", "C-JX", "R-JX-AI", "R-JX-AI-ADMIN"),
    DemoAccount("TX-ADMIN", "周强", "DEPARTMENT_ADMIN", "C-DZ", "R-DZ-TX", "R-DZ-TX-ADMIN"),
    DemoAccount("DZ-ROOM-ADMIN", "钱伟", "DEPARTMENT_ADMIN", "C-DZ", "R-DZ-DZ", "R-DZ-DZ-ADMIN"),
    # 教师（8 位，每个教研室 2 位）
    DemoAccount("1", "张三", "TEACHER", "C-JX", "R-JX-RJ", "T-0001"),
    DemoAccount("wangxm", "王小明", "TEACHER", "C-JX", "R-JX-RJ", "T-1001"),
    DemoAccount("lixm", "李晓梅", "TEACHER", "C-JX", "R-JX-AI", "T-1002"),
    DemoAccount("zhangwei", "张伟", "TEACHER", "C-JX", "R-JX-AI", "T-1003"),
    DemoAccount("liufang", "刘芳", "TEACHER", "C-DZ", "R-DZ-TX", "T-1004"),
    DemoAccount("chenzq", "陈志强", "TEACHER", "C-DZ", "R-DZ-TX", "T-1005"),
    DemoAccount("zhaomin", "赵敏", "TEACHER", "C-DZ", "R-DZ-DZ", "T-1006"),
    DemoAccount("zhouhy", "周海燕", "TEACHER", "C-DZ", "R-DZ-DZ", "T-1007"),
]

TEACHERS: list[DemoAccount] = [item for item in ACCOUNTS if item.is_teacher]
MANAGERS: list[DemoAccount] = [item for item in ACCOUNTS if not item.is_teacher]
