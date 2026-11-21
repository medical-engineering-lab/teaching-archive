# 界面截图

`使用说明.docx` 附录 D 引用的截图都在这里，1440×900 视口、2 倍像素比导出，可直接放进 PPT。

| 文件 | 内容 |
| --- | --- |
| `01-login-portals.png` | 登录入口（四类角色） |
| `02-login-form.png` | 超级管理员登录表单 |
| `03-statistics-admin.png` | 统计分析看板 |
| `04-archives-admin.png` | 档案中心（超管视角） |
| `05-task-center.png` | 任务中心 |
| `06-org-permission.png` | 组织与人员 |
| `07-review-grants.png` | 配置中心 · 审核授权 |
| `08-logs.png` | 日志审计 |
| `09-dashboard-teacher.png` | 教师工作台 |
| `10-archives-teacher.png` | 教师档案中心 |
| `11-archives-college.png` | 学院管理员视角 |
| `12-archive-detail.png` | 档案详情（材料清单） |
| `13-archive-preview.png` | PDF 在线预览 |
| `14-notifications.png` | 通知中心 |
| `15-system-configs.png` | 系统参数 |
| `16-login-teacher.png` | 教师登录入口 |
| `17-config-years.png` | 学年与周期 |

## 重新生成

```bash
# 1. 起服务（WSL 内）
bash scripts/start_services.sh

# 2. 装一次截图依赖（只需执行一次）
npm i playwright-core

# 3. 全量重截，或只重截匹配的文件名
node scripts/screenshot_pages.mjs
node scripts/screenshot_pages.mjs archives
```

脚本默认用 `C:\Program Files\Google\Chrome\Application\chrome.exe`，换机器时用 `CHROME_PATH` 覆盖；地址用 `TAMS_BASE` 覆盖，演示口令用 `TAMS_DEMO_PWD` 覆盖。

## 注意

- 登录是两步式：`/login/super`、`/login/college`、`/login/department`、`/login/teacher`，直接访问 `/login` 只会停在角色选择页。
- 截图里的数据量随演示库变化（当前：总量 220+、学院视角 111）；数字对不上时先看 `演示速查.md`。
- 档案详情用 `?archive_id=<id>` 直接打开，换库后 `372` 可能失效，改成现有 id 即可。
