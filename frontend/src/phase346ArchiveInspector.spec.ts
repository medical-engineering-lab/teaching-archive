/**
 * Phase 346（2026-12-09）：新增「档案检查」角色 + 打分评级 + 评级统计。
 *
 * 用户原话：
 *
 * > 在现有的项目基础上增加一类用户，名称为档案检查，具体的职责是审查院系和教研室档案打分，
 * > 并对打分结果进行统计，评价结果为：完整规范A，较完整B，不完整C，无D
 *
 * 这份契约锁四件事（都在源码层面，避免"改了代码但没人发现"）：
 *
 * 1. **四档评价只有一个定义处**（`api/archiveCheck.ts` 的 `CHECK_LEVELS`），
 *    页面、统计页、后端 `CHECK_LEVEL_LABELS` 三处文案必须一致；
 * 2. **打分不等于审核**：检查页只调 `saveCheckScore`，绝不出现归档/提交/审核动作；
 * 3. **评级筛选必须是服务端参数** `check_level` —— 前端过滤会让分页总数失真；
 * 4. **角色贯通**：菜单矩阵、路由白名单、默认落地页三处都要认 `ARCHIVE_INSPECTOR`。
 */
import { readFileSync } from 'node:fs'

import { describe, expect, it } from 'vitest'

import { CHECK_LEVELS, checkLevelMeta } from '@/api/archiveCheck'
import { MENU_MATRIX, MENU_ROLE_ORDER } from '@/layouts/menuMatrix'
import { defaultLandingFor, INSPECTOR_HOME } from '@/router/defaultLanding'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8').replace(/\r\n/g, '\n')
}

const CHECK_VIEW = source('./views/ArchiveCheckView.vue')
const VIEWER = source('./components/ArchiveContentViewer.vue')
const STATS_VIEW = source('./views/ArchiveCheckStatsView.vue')
const ROUTER = source('./router/index.ts')
const API = source('./api/archiveCheck.ts')
const BACKEND_MODEL = source('../../backend/app/models/archive_check.py')

describe('四档评价口径', () => {
  it('就四档：A 完整规范 / B 较完整 / C 不完整 / D 无', () => {
    expect(CHECK_LEVELS.map((item) => item.level)).toEqual(['A', 'B', 'C', 'D'])
    expect(CHECK_LEVELS.map((item) => item.label)).toEqual(['完整规范', '较完整', '不完整', '无'])
  })

  it('checkLevelMeta 认四档、遇空值返回 null（渲染「未评」）', () => {
    expect(checkLevelMeta('A')?.label).toBe('完整规范')
    expect(checkLevelMeta('D')?.label).toBe('无')
    expect(checkLevelMeta(null)).toBeNull()
    expect(checkLevelMeta('')).toBeNull()
    expect(checkLevelMeta('E')).toBeNull()
  })

  it('前后端中文名同源（后端 CHECK_LEVEL_LABELS 逐字一致）', () => {
    for (const item of CHECK_LEVELS) {
      expect(BACKEND_MODEL).toContain(`"${item.level}": "${item.label}"`)
    }
  })
})

describe('档案检查页：打分入口（Phase 347 起并入「查看内容」弹窗）', () => {
  it('调的是打分接口，不是审核/归档接口', () => {
    expect(CHECK_VIEW).toContain('saveCheckScore')
    expect(CHECK_VIEW).toContain('deleteCheckScore')
    // 反向断言：检查页不能出现审核通过 / 退回 / 归档动作
    expect(CHECK_VIEW).not.toContain('reviewArchive')
    expect(CHECK_VIEW).not.toContain('submitArchive')
    expect(CHECK_VIEW).not.toContain('archive:review')
  })

  it('评价栏挂在预览弹窗上：can-score + @score + @revoke', () => {
    expect(CHECK_VIEW).toContain(':can-score="canCheck"')
    expect(CHECK_VIEW).toContain('@score="onScoreSaved"')
    expect(CHECK_VIEW).toContain('@revoke="onRevokeScore"')
    expect(CHECK_VIEW).toContain('label="评级"')
    expect(CHECK_VIEW).toContain('未评')
  })

  it('**不再有独立「打分」按钮与打分弹窗**（用户口径：查看和打分合并）', () => {
    expect(CHECK_VIEW).not.toContain('openScore')
    expect(CHECK_VIEW).not.toContain('>打分</el-button>')
    // 页面里只允许有一个 el-dialog 的引用（就是预览组件），不再自建打分弹窗
    expect(CHECK_VIEW).not.toContain('<el-dialog')
  })

  it('**去掉分数输入**：不再有数字输入控件，提交体也不再带分数字段', () => {
    // ⚠️ 别按「分数」这个中文词断言 —— 注释里写着「去掉填入分数的功能」，
    // 源码契约测试分不清代码与注释（本仓踩过多次）。只查**代码形态**。
    expect(CHECK_VIEW).not.toContain('el-input-number')
    expect(VIEWER).not.toContain('el-input-number')
    expect(CHECK_VIEW).not.toContain('score: payload')
    // 请求体只剩 level + comment（见 api/archiveCheck.ts）
    expect(API).toContain('export interface ArchiveCheckScoreUpsert {\n  level: CheckLevel')
    expect(API).not.toContain('score?: number')
  })

  it('评级筛选走服务端 check_level 参数（不是前端过滤）', () => {
    expect(CHECK_VIEW).toContain('check_level: checkLevel.value || undefined')
    // 反向断言：不允许在 load() 之后对 rows 再 filter 一遍
    expect(CHECK_VIEW).not.toContain('rows.value = data.items.filter')
  })

  it('撤销评级会清掉本地 Map 并提示回到「未评」', () => {
    expect(CHECK_VIEW).toContain('scoreMap.value.delete(archiveId)')
    expect(CHECK_VIEW).toContain('已撤销评级，回到「未评」')
  })

  it('意见框有**独立标题**「检查意见」（不能只靠 placeholder，框里有字就看不出来）', () => {
    expect(VIEWER).toContain('<span class="viewer-score-label">检查意见</span>')
    expect(VIEWER).toContain('viewer-comment-row')
  })

  it('「保存评级」在页脚、且位于「关闭」左侧（用户口径 2026-12-09）', () => {
    const footer = VIEWER.slice(VIEWER.indexOf('<template #footer>'))
    expect(footer).toContain('保存评级')
    expect(footer.indexOf('保存评级')).toBeLessThan(footer.indexOf('关闭'))
  })

  it('没有打分能力位就不渲染评价栏（教研室主任只读，点了必 403）', () => {
    expect(CHECK_VIEW).toContain('archive:check')
    // 能力位是**传给组件**的，而不是在页面里 v-if 掉按钮
    expect(CHECK_VIEW).toContain(':can-score="canCheck"')
    expect(VIEWER).toContain('v-if="canScore"')
    // 评级列同理：没权限时本地 Map 恒空，整列「未评」是误导
    expect(CHECK_VIEW).toContain('v-if="canCheck || canStat"')
  })
})

describe('评级统计页', () => {
  it('统计页在，且读的是统计接口', () => {
    expect(STATS_VIEW).toContain('fetchCheckStatistics')
    expect(STATS_VIEW).toContain('完整规范率')
  })

  it('统计页展示四档与「已评 / 未评」', () => {
    expect(STATS_VIEW).toContain('CHECK_LEVELS')
    expect(STATS_VIEW).toContain('已评 / 未评')
    expect(STATS_VIEW).toContain('按归属（院系 + 各教研室）')
  })

  it('API 模块把三个写读路径都指到正确地址', () => {
    expect(API).toContain('/archive-check/scores')
    expect(API).toContain('/archive-check/scores/statistics')
    expect(API).toContain('/archives/${archiveId}/check-score')
  })
})

describe('ARCHIVE_INSPECTOR 角色贯通', () => {
  it('菜单矩阵里有它，且只有检查 + 统计两项', () => {
    expect(MENU_ROLE_ORDER).toContain('ARCHIVE_INSPECTOR')
    expect((MENU_MATRIX.ARCHIVE_INSPECTOR ?? []).map((item) => item.title)).toEqual([
      '档案检查',
      '评级统计',
    ])
  })

  it('它排在学院管理员之后、教研室管理员之前', () => {
    const order = MENU_ROLE_ORDER
    expect(order.indexOf('ARCHIVE_INSPECTOR')).toBeGreaterThan(order.indexOf('COLLEGE_ADMIN'))
    expect(order.indexOf('ARCHIVE_INSPECTOR')).toBeLessThan(order.indexOf('DEPARTMENT_ADMIN'))
  })

  it('路由白名单认它（检查页与统计页）', () => {
    const checkRoute = ROUTER.slice(ROUTER.indexOf("name: 'archive-check'"))
    expect(checkRoute.slice(0, 400)).toContain('ARCHIVE_INSPECTOR')
    const statsRoute = ROUTER.slice(ROUTER.indexOf("name: 'archive-check-stats'"))
    expect(statsRoute.slice(0, 400)).toContain('ARCHIVE_INSPECTOR')
  })

  it('默认落地页是 /archive-check（它没有 statistics:view，落统计分析会 403）', () => {
    expect(defaultLandingFor(['ARCHIVE_INSPECTOR'])).toBe(INSPECTOR_HOME)
    // 同时是学院管理员时仍按管理角色落地
    expect(defaultLandingFor(['ARCHIVE_INSPECTOR', 'COLLEGE_ADMIN'])).toBe('/statistics')
  })

  it('登录页有第 5 个入口，否则该账号进不来', () => {
    // LoginView 的 onSubmit 会校验「账号角色必须包含当前入口的 portalRole」，
    // 没有对应入口 = 选择页上无路可走、硬登也进不去。
    const LOGIN = source('./views/LoginView.vue')
    expect(LOGIN).toContain('ARCHIVE_INSPECTOR: {')
    expect(LOGIN).toContain("path: '/login/inspector'")
    expect(ROUTER).toContain("portalRole: 'ARCHIVE_INSPECTOR'")
  })
})
