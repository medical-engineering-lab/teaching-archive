/**
 * Phase 153 C 批（界面冻结版整改）：
 *
 * - **C1** 配置页候选人不因「先拉 100 人再前端过滤」的 100 人上限而消失 →
 *   改为服务端按 `role_code` 直查 + 拉全所有分页；
 * - **C2** 三个列表（配置页 / 我维护的档案 / 教师维护项）不再 50 / 100 条静默截断 →
 *   统一走 `utils/fetchAllPages` 按 `total` 拉完；
 * - **C3** `finalized` 全站显示「已提交」（原「已确认」）。
 *
 * 可证伪：把这些加载改回 `L({ page: 1, page_size: 50|100 })`、或把 `finalized`
 * 文案改回「已确认」，本文件都会红。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'

import {
  MAINTENANCE_STATUS_LABELS,
  maintenanceStatusLabel,
} from '@/utils/maintenanceStatus'
import { fetchAllPages } from '@/utils/fetchAllPages'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

const CONFIG = source('./components/MaintenanceConfigPanel.vue')
const PANEL = source('./components/MyMaintenancePanel.vue')
const TEACHER = source('./components/TeacherArchiveTabs.vue')

interface Row {
  id: number
}

function makeFetcher(total: number) {
  return vi.fn(async (page: number, size: number) => {
    const start = (page - 1) * size
    const end = Math.min(start + size, total)
    const items: Row[] = []
    for (let id = start + 1; id <= end; id += 1) items.push({ id })
    return { items, total }
  })
}

describe('Phase 153 C2：fetchAllPages 按 total 拉全', () => {
  it('不足一页 → 只请求第 1 页', async () => {
    const fetcher = makeFetcher(37)
    const items = await fetchAllPages<Row>(fetcher)
    expect(items).toHaveLength(37)
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(fetcher).toHaveBeenCalledWith(1, 100)
  })

  it('250 条 → 逐个请求 3 页，一条不少', async () => {
    const fetcher = makeFetcher(250)
    const items = await fetchAllPages<Row>(fetcher)
    expect(items).toHaveLength(250)
    expect(items[0].id).toBe(1)
    expect(items.at(-1)?.id).toBe(250)
    expect(fetcher).toHaveBeenCalledTimes(3)
    expect(fetcher.mock.calls.map((c) => c[0])).toEqual([1, 2, 3])
    // 第 51 / 101 条不再丢失（原 BUG 的验收点）
    expect(items.some((r) => r.id === 51)).toBe(true)
    expect(items.some((r) => r.id === 101)).toBe(true)
  })

  it('后端 total 虚高时，空页立即停止（不死循环）', async () => {
    const fetcher = vi.fn(async (page: number, size: number) => {
      if (page === 1) return { items: [{ id: 1 }, { id: 2 }], total: 9999 }
      void size
      return { items: [], total: 9999 }
    })
    const items = await fetchAllPages<Row>(fetcher)
    expect(items).toHaveLength(2)
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('maxPages 兜底：异常 total 也不会无限翻页', async () => {
    const fetcher = makeFetcher(10_000)
    const items = await fetchAllPages<Row>(fetcher, { pageSize: 10, maxPages: 3 })
    expect(fetcher).toHaveBeenCalledTimes(3)
    expect(items).toHaveLength(30)
  })
})

describe('Phase 153 C1：配置页候选人按角色直查 + 拉全', () => {
  it('学院端 DEPARTMENT_ADMIN / 教师端 TEACHER 都由服务端过滤', () => {
    expect(CONFIG).toContain("const roleCode = isCollege.value ? 'DEPARTMENT_ADMIN' : 'TEACHER'")
    expect(CONFIG).toContain('role_code: roleCode')
  })

  it('候选人走 fetchAllPages，不再「先拉 100 人再前端过滤」', () => {
    const start = CONFIG.indexOf('async function loadTeachers')
    const end = CONFIG.indexOf('function onRoomChange')
    expect(start).toBeGreaterThan(-1)
    const body = CONFIG.slice(start, end)
    expect(body).toContain('fetchAllPages')
    expect(body).not.toContain('page_size: 100')
    // 旧写法：一次 100 人 + 前端按 roles 过滤（100 名之后的候选直接消失）
    expect(body).not.toContain('page: 1,')
    expect(body).not.toContain("codes.includes('DEPARTMENT_ADMIN')")
  })
})

describe('Phase 153 C2：三处列表不再静默截断', () => {
  const PAGES: { name: string; raw: string }[] = [
    { name: '维护档案配置', raw: CONFIG },
    { name: '我维护的档案', raw: PANEL },
    { name: '教师端维护项', raw: TEACHER },
  ]

  it.each(PAGES)('$name 走 fetchAllPages 且不再写死 page_size', ({ raw }) => {
    expect(raw).toContain("import { fetchAllPages } from '@/utils/fetchAllPages'")
    expect(raw).toContain('fetchAllPages')
    // 写死的 page_size 只允许出现在注释里（说明历史 BUG）
    const code = raw
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
    expect(code).not.toContain('page_size: 50')
    expect(code).not.toContain('page_size: 100')
    expect(code).not.toContain('page: 1, page_size:')
  })

  it('配置页与教师端把 pageSize 交给工具函数', () => {
    expect(CONFIG).toContain('page_size: pageSize')
    expect(TEACHER).toContain('listMyMaintenanceItems({ page, page_size: pageSize })')
    // Phase 239：多传了 `include_archived`（「已归档」卡要用），分页参数形态不变
    // Phase 322：调用改多行（多了 archive_scope），断言只钉关键实参
    expect(PANEL).toContain('listSelfAssignments({')
    expect(PANEL).toContain('include_archived: true,')
    expect(PANEL).toContain('archive_scope: scopeFilter.value || undefined,')
  })

  it('分发逻辑不变：配置页仍按角色/人员传参，状态筛选已下线', () => {
    expect(CONFIG).toContain('role_code: !pickedUserId.value && isCollege.value ? COLLEGE_TARGET_ROLE : undefined')
    expect(CONFIG).not.toContain('statusFilter')
  })
})

describe('Phase 153 C3：finalized 显示「已提交」', () => {
  it('标签表与 label 函数一致', () => {
    expect(MAINTENANCE_STATUS_LABELS.finalized).toBe('已提交')
    expect(maintenanceStatusLabel('finalized')).toBe('已提交')
    expect(maintenanceStatusLabel('locked')).toBe('已锁定') // 存量兜底标签不动
  })

  it('源码里不再有 finalized → 已确认 的映射', () => {
    expect(source('./utils/maintenanceStatus.ts')).not.toContain("finalized: '已确认'")
  })

  it('教师端显示走统一标签（已提交）', () => {
    // Phase 245：状态文案随合并逻辑搬进 `utils/myArchives.ts`（工作台与档案中心共用）
    expect(source('./utils/myArchives.ts')).toContain('maintenanceStatusLabel')
    expect(TEACHER).not.toContain("'已确认'")
  })
})
