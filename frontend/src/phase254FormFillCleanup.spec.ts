/**
 * Phase 254（2026-12-02 用户截图，填报页底部）：
 *
 * > 灰色的解释性文字都去掉，保存并返回按钮移植右侧，预览归档 PDF 按钮移植操作之下，
 * > 只保留操作下面的下载，其他的去掉
 *
 * 两次确认的口径：
 * 1. 「预览归档 PDF」**放进表格「操作」列**（顶部卡片头的两个按钮都去掉）；
 * 2. 「查看历史成果（固定快照）」链接去掉，**历史快照行默认一起显示**。
 *
 * ```text
 * 改前                                 改后
 *  归档 PDF        [预览归档 PDF][下载]   归档 PDF
 *  ⓘ 归档件按「当前内容」…（灰条）         ─（灰条删掉）
 *                查看历史成果（蓝链接）     ─（链接删掉，历史行直接列出来）
 *  表 … 操作[下载]                       表 … 操作[预览][下载]（预览只在「当前内容」行）
 *  [保存并返回] 灰色说明                   …左状态提示…  [保存并返回]（靠右）
 * ```
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const RAW = source('./views/FormFillView.vue')

/** 只看代码：注释里的沿革说明（「原来的『查看历史成果』开关已去掉」）不该误判。 */
const VIEW = RAW.replace(/\/\*[\s\S]*?\*\//g, '')
  .replace(/<!--[\s\S]*?-->/g, '')
  .replace(/^\s*\/\/.*$/gm, '')

describe('Phase 254 §1 灰色解释性文字全部去掉', () => {
  it('三处灰字/灰条都没了（保存说明 / 草稿说明 / 归档件渲染说明）', () => {
    for (const gone of [
      '保存后返回档案详情',
      '你只需填报并保存草稿',
      '归档件按「当前内容」即时渲染',
    ]) {
      expect(VIEW, `还留着「${gone}」`).not.toContain(gone)
    }
  })

  it('状态类提示仍然保留（已保存 / 未保存 / 只读原因）', () => {
    expect(VIEW).toContain('已保存于 {{ lastSavedAt }}')
    expect(VIEW).toContain('有未保存的修改')
    expect(VIEW).toContain('readonlyHint(instance.readonly_reason)')
  })
})

describe('Phase 254 §2 保存并返回靠右', () => {
  it('按钮排在 `actions-spacer` 之后（flex 撑开把动作推到右边）', () => {
    const actions = VIEW.slice(VIEW.indexOf('class="actions"'))
    const spacer = actions.indexOf('actions-spacer')
    const save = actions.indexOf('保存并返回')
    expect(spacer).toBeGreaterThan(-1)
    expect(save).toBeGreaterThan(spacer)
    expect(VIEW).toMatch(/\.actions-spacer\s*\{[^}]*flex:\s*1 1 auto/)
  })
})

describe('Phase 254 §3 预览挪进「操作」列，卡片头不再有按钮', () => {
  it('卡片头只剩标题', () => {
    // 页面里有两个 `<template #header>`（表单卡 / 归档 PDF 卡），从「归档 PDF」往前找这一段
    const title = VIEW.indexOf('<span>归档 PDF</span>')
    expect(title).toBeGreaterThan(-1)
    const headStart = VIEW.lastIndexOf('<template #header>', title)
    const head = VIEW.slice(headStart, VIEW.indexOf('</template>', headStart))
    expect(head).not.toContain('<el-button')
    expect(head).not.toContain('预览')
  })

  it('操作列里「预览」只给「当前内容」行（历史快照后端只提供下载）', () => {
    const ops = VIEW.slice(VIEW.indexOf('label="操作"'))
    expect(ops).toContain('v-if="row.virtual"')
    expect(ops).toContain('@click="onPreviewPdf"')
    expect(ops).toContain('@click="onDownloadPdf(row)"')
    // 预览在下载之前，且都还在同一列
    expect(ops.indexOf('onPreviewPdf')).toBeLessThan(ops.indexOf('onDownloadPdf(row)'))
  })

  it('顶部那个「下载当前内容」的按钮与其状态一并下线（表格里已有同功能入口）', () => {
    expect(VIEW).not.toContain('onDownloadCurrentPdf')
    expect(VIEW).not.toContain('downloadingCurrent')
  })
})

describe('Phase 254 §4 历史成果默认一起显示（链接去掉）', () => {
  it('includeHistory 默认 true，且不再有切换函数/链接', () => {
    expect(VIEW).toContain('const includeHistory = ref(true)')
    expect(VIEW).not.toContain('toggleHistory')
    expect(VIEW).not.toContain('查看历史成果')
    expect(VIEW).not.toContain('pdf-history-toggle')
  })
})
