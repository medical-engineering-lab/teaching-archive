/**
 * Phase 147（2026-10-17 用户裁决，三条一起做）—— 源码审查契约。
 *
 * A1：删掉维护档案详情里的「查看档案（含附件与版本）」入口（旧弹窗看不到材料，基本全空）——
 *     连带删孤儿组件 `ArchiveDetailDialog.vue`；`ArchiveFileVersions.vue` 当时保留（别处仍在用），
 *     **Phase 154 起其消费方全部消失 → 组件已删**（见下方断言）。
 *
 * B2：档案元数据（名称 / 编号 / 学年 / 负责人 / 说明）**只有管理员或被授权人能改**，
 *     教师（含本人负责的档）一律只读 —— 前端靠 `can_edit_metadata`（后端已同源收窄）。
 *
 * §3： 「编辑信息」**只保存**，不再顺手提交审核；送审走「提交项目 / 提交修改并审核」。
 *
 * ⚠️ 断言前剥注释（组件 JSDoc 会文档化旧符号，裸断言必误挂）。
 */
import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

function exists(rel: string): boolean {
  const fileUrl = new URL(rel, import.meta.url)
  return existsSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''))
}

const PANEL = source('./components/MaintenanceConfigPanel.vue')
const DRAWER = source('./components/ArchiveDetailDrawer.vue')

describe('Phase 147 §1（A1）：删「查看档案（含附件与版本）」入口', () => {
  it('按钮文案与 gotoArchive 整体下线', () => {
    expect(PANEL).not.toContain('查看档案（含附件与版本）')
    expect(PANEL).not.toContain('gotoArchive')
    expect(PANEL).not.toContain('已完成内容')
  })

  it('不再引用（也不再保留）孤儿组件 ArchiveDetailDialog', () => {
    expect(PANEL).not.toContain('ArchiveDetailDialog')
    expect(exists('./components/ArchiveDetailDialog.vue')).toBe(false)
  })

  it('Phase 154：`ArchiveFileVersions` 失去全部消费方 → 组件一并删除（不被悄悄找回来）', () => {
    // Phase 147 当时保留它的前提是「附件页签 + 审核弹窗还在用」；Phase 154 第 2 批把
    // 附件页签退役、审核弹窗重写为「只显示本次审什么」，它已无任何消费方。
    expect(exists('./components/ArchiveFileVersions.vue')).toBe(false)
    expect(source('./views/TaskCenterView.vue')).not.toContain('ArchiveFileVersions')
    expect(exists('./components/ArchiveAttachmentsTab.vue')).toBe(false)
  })

  it('维护档案详情的「历史记录」表**保留**（本轮不动）', () => {
    expect(PANEL).toContain('历史记录')
    expect(PANEL).toContain('historyActionLabel')
  })
})

/** 取出某个 `async function xxx()` 的函数体（到首个顶格 `}` 为止），避免误判别处的同名调用。 */
function bodyOf(src: string, name: string): string {
  const start = src.indexOf(`async function ${name}(`)
  expect(start, `未找到 ${name}`).toBeGreaterThan(-1)
  const end = src.indexOf('\n}', start)
  expect(end, `${name} 函数体未闭合`).toBeGreaterThan(start)
  return src.slice(start, end)
}

const EDIT_FN = bodyOf(DRAWER, 'submitArchiveEdit')

describe('Phase 147 §3：编辑信息**只保存**', () => {
  it('submitArchiveEdit 不再调用 submitArchive（「提交项目」仍会调，故只查本函数体）', () => {
    expect(EDIT_FN).not.toContain('submitArchive(')
    // 反向钉：主操作「提交项目」那条路径**仍然**调 submitArchive
    expect(DRAWER).toContain('await submitArchive(current.id)')
  })

  it('updateArchive 的 payload 不再传 status', () => {
    expect(EDIT_FN).not.toContain("status: 'draft',")
    expect(EDIT_FN).not.toContain('status:')
  })

  it('成功提示 = 「已保存」，不再有「保存并提交审核 / 保存并归档」三元', () => {
    expect(EDIT_FN).toContain("ElMessage.success('已保存')")
    expect(DRAWER).not.toContain('保存并提交审核')
    expect(DRAWER).not.toContain('保存并归档')
  })

  it('按钮文案 = 「保存」（不再按 isSuper 分流）', () => {
    expect(DRAWER).toContain('保存\n')
    expect(DRAWER).not.toContain('保存并')
  })
})
