# TAMS 分角色使用说明

适用生产版本：2026-10-23（后端 b19e172）

本目录保存四类角色的独立使用说明，顶栏“帮助”会按当前登录角色的最高管理级别下载对应 Word 文档。

| 角色 | Markdown 源稿 | Word 文档 | 顶栏下载文件 |
|---|---|---|---|
| 教师 | `TAMS-教师使用说明.md` | `TAMS-教师使用说明.docx` | `tams-teacher-guide.docx` |
| 教研室管理员 | `TAMS-教研室管理员使用说明.md` | `TAMS-教研室管理员使用说明.docx` | `tams-department-admin-guide.docx` |
| 学院管理员 | `TAMS-学院管理员使用说明.md` | `TAMS-学院管理员使用说明.docx` | `tams-college-admin-guide.docx` |
| 超级管理员 | `TAMS-超级管理员使用说明.md` | `TAMS-超级管理员使用说明.docx` | `tams-super-admin-guide.docx` |

重新生成 Word：

```powershell
& 'C:\Users\27560\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' docs/manuals/build_manuals.py
```

生成后需把四份 DOCX 同步到 `frontend/public/help/`，英文文件名保持不变，供前端“帮助”下载。
