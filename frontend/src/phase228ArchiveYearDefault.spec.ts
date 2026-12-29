/**
 * Phase 228（2026-11-20 用户口径）：
 *
 * > 去掉上传档案按钮，那个功能是在具体档案中实现的，档案分年，默认只显示当前一年的档案不显示所有档案
 *
 * 两件事，各自的反面都要锁住：
 *
 * 1) **档案中心工具栏不再有「上传档案」** —— 材料上传在「具体档案 → 材料清单」里按条目做，
 *    全局按钮会绕开条目 / 学年 / 栏目归属建出游离档案。但 `openUpload()` 本身要留着
 *    （`?manual=1` 深链与教师端「手动上传」按钮还开这个弹窗）。
 * 2) **列表默认只看当前学年** —— 口径是 `academic_year.is_current`，不是「当前自然年」，
 *    也不是「全部学年」；而且这是**前端默认值**，服务端 `GET /archives` 不传 year 仍是全学年。
 */

import { describe, expect, it } from 'vitest'

const files = import.meta.glob('./views/ArchivesView.vue', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const VIEW = Object.values(files)[0].replace(/\r\n/g, '\n')

/** Phase 246：学年判据抽到了 util，这里也读它一份（`?raw` 与上面同一套写法）。 */
const utilFiles = import.meta.glob('./utils/currentAcademicYear.ts', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>
const YEAR_UTIL = Object.values(utilFiles)[0].replace(/\r\n/g, '\n')

describe('Phase 228 §1 去掉工具栏「上传档案」', () => {
  it('工具栏不再渲染上传按钮', () => {
    expect(VIEW).not.toContain('type="success" @click="openUpload"')
    expect(VIEW).not.toContain('\n            上传档案\n')
  })

  it('上传弹窗与 openUpload 仍保留（深链还在用）', () => {
    expect(VIEW).toContain('async function openUpload(')
    expect(VIEW).toContain('<AppFormDialog v-model="uploadVisible" title="上传档案"')
    // `?manual=1` 深链必须还能打开弹窗。
    // Phase 244：教师端「手动上传」按钮已按用户裁决摘掉，深链成了唯一入口 ——
    // 但它仍要能开，否则老书签 / 通知里的链接会静默失效。
    expect(VIEW).toContain("if (value !== '1' && value !== 'true') return")
  })
})

describe('Phase 228 §2 默认只看当前学年', () => {
  it('学年筛选是下拉（学年表的 label），不是让人背数字的输入框', () => {
    expect(VIEW).not.toContain('v-model="filters.year" :min="2000"')
    expect(VIEW).toContain('v-model="filters.year"')
    expect(VIEW).toContain('placeholder="全部学年"')
    expect(VIEW).toContain('v-for="item in yearOptions"')
  })

  it('当前学年取自 academic_year.is_current，读不到才按日期兜底', () => {
    // Phase 246：判据挪进 `utils/currentAcademicYear.ts`（工作台指标卡调同一份，避免两页各算一遍）
    const util = YEAR_UTIL
    expect(VIEW).toContain('listAcademicYears')
    expect(util).toContain('item.is_current')
    expect(util).toContain('export function fallbackAcademicYear')
    expect(VIEW).toContain('function fallbackAcademicYear()')
    // 9 月开学：9 月及以后算本年起，否则上一年
    expect(util).toContain('now.getMonth() + 1 >= 9 ? now.getFullYear() : now.getFullYear() - 1')
  })

  it('首屏先定学年再发列表请求（否则会闪一下全部学年）', () => {
    const mounted = VIEW.slice(VIEW.indexOf('onMounted(async () => {'))
    expect(mounted.indexOf('await initAcademicYears()')).toBeLessThan(
      mounted.indexOf('await load()'),
    )
  })

  it('「重置」回到当前学年，而不是回到全部学年', () => {
    const reset = VIEW.slice(VIEW.indexOf('function resetFilters()'))
    const body = reset.slice(0, reset.indexOf('\n}\n'))
    expect(body).toContain('filters.year = currentYear.value ?? undefined')
    expect(body).not.toContain('filters.year = undefined')
  })

  it('服务端默认值不被改动：查询体只透传用户选的 year', () => {
    const query = VIEW.slice(VIEW.indexOf('function currentQuery('))
    const body = query.slice(0, query.indexOf('\n}\n'))
    expect(body).toContain('year: filters.year || undefined')
    // 不许在前端偷偷写死一个「默认年份」绕过筛选控件
    expect(body).not.toContain('new Date().getFullYear()')
  })
})
