/**
 * Phase 165G：「未重复下发」提示 —— 配置页与自建页共用一份文案。
 *
 * 这条提示是判重的**对外表达**：用户点「新增维护档案」没建成时，唯一能知道
 * 「为什么」的地方就是它。所以这里既测文案拼装，也测两个面板**没有各写一套**。
 */

import { describe, expect, it } from 'vitest'

import { blockedCountNotice, blockedNotice, describeBlocked } from '@/utils/maintenanceBlocked'
import type { CreateAssignmentsBlocked } from '@/api/maintenance'

import CONFIG from '@/components/MaintenanceConfigPanel.vue?raw'
import PANEL from '@/components/MyMaintenancePanel.vue?raw'

function detail(over: Partial<CreateAssignmentsBlocked> = {}): CreateAssignmentsBlocked {
  return {
    user_id: 9,
    form_id: 7,
    reason: '该教师在当前学院/教研室下已有未完成的该表档案',
    archive_id: 555,
    archive_status: 'draft',
    archive_no: 'M-2026-0088',
    deadline: '2026-12-31',
    ...over,
  }
}

/** 只取组件里 `<template>` 之后的部分（文件头的沿革注释不算渲染点）。 */
function renderArea(src: string): string {
  const at = src.indexOf('<template>')
  return at < 0 ? src : src.slice(at)
}

describe('Phase 165G：blocked 提示文案', () => {
  it('原因 + 档案号 + 当前状态 + 截止时间，一次说全', () => {
    expect(describeBlocked(detail())).toBe(
      '该教师在当前学院/教研室下已有未完成的该表档案（档案号 M-2026-0088，当前状态：草稿，截止时间：2026-12-31）',
    )
  })

  it('缺档案号 / 截止时不留空括号', () => {
    expect(
      describeBlocked(detail({ archive_no: null, deadline: null, archive_status: 'submitted' })),
    ).toBe('该教师在当前学院/教研室下已有未完成的该表档案（当前状态：审核中）')
    expect(
      describeBlocked(
        detail({ archive_no: null, deadline: null, archive_status: null, archive_id: null }),
      ),
    ).toBe('该教师在当前学院/教研室下已有未完成的该表档案')
  })

  it('`void` 说「已撤销」（Phase 164 的口径），不出现「已作废」', () => {
    const text = describeBlocked(detail({ archive_status: 'void' }))
    expect(text).toContain('已撤销')
    expect(text).not.toContain('已作废')
  })

  it('未知状态原样透出（不猜、不吞）', () => {
    expect(describeBlocked(detail({ archive_status: 'weird' }))).toContain('当前状态：weird')
  })

  it('`reviewing` 也说「审核中」（与 submitted 同义）', () => {
    expect(describeBlocked(detail({ archive_status: 'reviewing' }))).toContain('审核中')
  })

  it('后端没给 reason 时有兜底文案，不会只剩一串括号', () => {
    expect(describeBlocked(detail({ reason: '' }))).toContain('该范围下已有未完成的该表档案')
  })

  it('多条时只报第一条，但把条数说出来', () => {
    const text = blockedNotice([detail(), detail({ user_id: 10 })])
    expect(text).toContain('M-2026-0088')
    expect(text).toContain('共 2 条')
    expect(text).not.toContain('user_id')
  })

  it('空 / 缺省 → 空串（调用方据此回落到别的文案）', () => {
    expect(blockedNotice([])).toBe('')
    expect(blockedNotice(undefined)).toBe('')
    expect(blockedNotice(null)).toBe('')
  })
})

describe('Phase 165G：两个面板共用同一份文案与判据', () => {
  it('配置页读 `blocked_details` 并用共用文案渲染', () => {
    // Phase 171：不再用一次性 toast，而是把每条明细收进「提交结果」弹窗；
    // 文案仍走 `describeBlocked()`，没有各写一套。
    expect(CONFIG).toContain('blocked_details ?? []')
    expect(CONFIG).toContain('describeBlocked(')
    expect(CONFIG).toContain('summary.blocked.push')
    // 不再自己拼一句「有 N 条已提交/归档记录」
    expect(CONFIG).not.toContain('条已提交/归档记录')
  })

  it('自建页同样读 `blocked_details` 并用共用文案渲染', () => {
    expect(PANEL).toContain('result?.blocked_details')
    expect(PANEL).toContain('describeBlocked(')
    expect(PANEL).toContain('summary.blocked.push')
  })

  it('自建页 blocked 分支排在 skipped 之前 —— 否则「坏账」会被说成「你在维护中」', () => {
    // Phase 175：不再是一条 if/else 链，而是「结果弹窗里先列挡路的表，再说跳过」——
    // 顺序仍然重要：先说「没建成、因为旧档案挡住」，才轮到「跳过的是你在办的那份」。
    const blockedAt = PANEL.indexOf('未创建（旧档案挡路）')
    const skippedAt = PANEL.indexOf('跳过的是你已有同类维护记录的表')
    expect(blockedAt).toBeGreaterThan(-1)
    expect(skippedAt).toBeGreaterThan(-1)
    expect(blockedAt).toBeLessThan(skippedAt)
    // 旧写法（把 blocked 塞进 `skippedCount` 之后的 else 分支）必须消失
    expect(PANEL).not.toContain('skippedCount > 0')
  })

  it('配置页把「被挡住」与「已生成」分开交代（不并进成功数）', () => {
    expect(CONFIG).toContain('旧档案挡住')
    expect(CONFIG).toContain('未下发（旧档案挡路）')
  })

  it('两个面板都不再出现「复活 / 已恢复 / 已重新生成」', () => {
    for (const src of [CONFIG, PANEL]) {
      const body = renderArea(src) + src.slice(0, src.indexOf('<template>'))
      expect(body).not.toContain('已恢复')
      expect(body).not.toContain('已重新生成')
      expect(body).not.toContain('revivedCount')
      expect(body).not.toContain('重新激活')
    }
  })
})

describe('Phase 165H：只有计数、没有明细时不留空白弹窗', () => {
  it('blockedCountNotice 拼出非空提示', () => {
    expect(blockedCountNotice(2)).toBe('有 2 条未下发，请检查当前档案状态')
    expect(blockedCountNotice(1, '未新增')).toBe('有 1 条未新增，请检查当前档案状态')
  })

  it('计数不是正数 → 空串（不冒充「被拦住了」）', () => {
    expect(blockedCountNotice(0)).toBe('')
    expect(blockedCountNotice(-1)).toBe('')
  })

  it('两个面板都在明细为空时回落到计数文案', () => {
    for (const src of [CONFIG, PANEL]) {
      expect(src).toContain('blockedCountNotice(')
    }
    // 自建页：明细不够时也要补一条计数文案 —— 有明细的仍走那条说全「档案号 / 状态 / 截止」的
    expect(PANEL).toContain('blockedTotal > details.length')
    // 旧写法（直接把 `blockedNotice()` 塞进 toast、明细为空就弹空白）必须消失
    for (const src of [CONFIG, PANEL]) {
      expect(src).not.toContain('message: `${blockedNotice(')
    }
  })
})
