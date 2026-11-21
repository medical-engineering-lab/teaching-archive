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

  it('Phase 239：自建页的「新增维护档案」入口已下线，不再有 blocked 提示', () => {
    // 用户 2026-11-20 裁决：「我维护的档案」去掉「配置我的维护档案」—— 档案改由院系
    // 发布学年任务时铺开（Phase 226/238），老师不再自己配表，这条判重提示在本页没有触发点。
    // 只看渲染区与脚本里的调用，文件头注释会引用用户原话（含「配置我的维护档案」四个字）
    expect(PANEL).not.toContain('createSelfAssignments')
    expect(PANEL).not.toContain('openCreate')
    expect(PANEL).not.toContain('MaintenanceFormPicker')
    // 管理端的「维护档案配置」仍然保留这条链路（上面几个用例在钉它）
    expect(CONFIG).toContain('blocked_details ?? []')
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

  it('下发链路在明细为空时回落到计数文案（Phase 239 起只有管理端还有这条路）', () => {
    expect(CONFIG).toContain('blockedCountNotice(')
    // 旧写法（直接把 `blockedNotice()` 塞进 toast、明细为空就弹空白）必须消失
    expect(CONFIG).not.toContain('message: `${blockedNotice(')
    // 自建页已无该入口（见上一个用例）
    expect(PANEL).not.toContain('blockedCountNotice(')
  })
})
