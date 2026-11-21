import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

/**
 * Phase 237（2026-11-20 用户裁决）：**教研室主任的档案弹出页不出现「审核」**。
 *
 * 用户原话（贴的是 `T57 学生处分记录`，状态「审核中」，右上角有「审核」按钮）：
 *
 * > 教研室主任档案弹出页去掉审核按钮，审核工作只在的我的审核中完成
 *
 * 这条接着 Phase 236（教研室主任可自审）——**能审**不等于**在档案页审**：
 * 审核入口统一收在项目中心「待我审核」的行内「审核」按钮（那里还有 Phase 231 的内联填报内容），
 * 详情抽屉只负责看（材料 / 历史 / 流转记录）。
 *
 * 钉三件事：
 * 1. 抽屉里对教研室主任把 `review` 动作换掉，且不是留空 —— 退化成「查看审核进度」；
 * 2. 判据是角色（`DEPARTMENT_ADMIN` 且非超管），不是能力位（能力位照旧由后端给，
 *    教研室主任的 `can_review_archive` 仍然是 True，只是这个页面不渲染它）；
 * 3. 「待我审核」那条入口不许被顺手删掉（否则教研室主任就再也没地方审了）。
 */

const DRAWER = readFileSync('src/components/ArchiveDetailDrawer.vue', 'utf8').replace(/\r\n/g, '\n')

function slice(source: string, start: string, len: number): string {
  const idx = source.indexOf(start)
  expect(idx, `找不到 ${start}`).toBeGreaterThan(-1)
  return source.slice(idx, idx + len)
}

describe('教研室主任档案弹出页去掉审核（Phase 237）', () => {
  it('抽屉里把 review 换成「查看审核进度」', () => {
    const body = slice(DRAWER, 'const primaryAction = computed', 1600)
    expect(body).toContain("if (isDeptDirector.value && action.code === 'review')")
    // 不是留空（空着会让人以为按钮丢了），而是换成纯看的动作
    expect(body).toContain('return VIEW_TIMELINE_ACTION')
    const fallback = slice(DRAWER, 'const VIEW_TIMELINE_ACTION', 160)
    expect(fallback).toContain("code: 'view_timeline'")
    expect(fallback).toContain("label: '查看审核进度'")
  })

  it('教研室主任判据 = DEPARTMENT_ADMIN 且非超管', () => {
    const body = slice(DRAWER, 'const isDeptDirector = computed', 200)
    expect(body).toContain("!isSuper.value && authStore.roles.includes('DEPARTMENT_ADMIN')")
  })

  it('只是页面不渲染，后端能力位不动（can_review_archive 仍为 True）', () => {
    // 抽屉不得为了藏按钮去改 capability 判断；can_review_archive 只被读取
    expect(DRAWER).toContain('can_review_archive')
    expect(DRAWER).not.toContain('can_review_archive = false')
  })

  it('「待我审核」仍是审核入口：行内按钮与审核弹窗都还在', () => {
    const taskCenter = readFileSync('src/views/TaskCenterView.vue', 'utf8').replace(/\r\n/g, '\n')
    expect(taskCenter).toContain('name="review"')
    // 行内「审核」按钮 + Phase 231 的内联填报内容
    expect(taskCenter).toContain('openArchiveReview(row as ArchiveRow)')
    expect(taskCenter).toContain('reviewInlineForms')
  })
})
