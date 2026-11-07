/**
 * Phase 80（跨文件源码审查）：学院/教研下发表格改单选 · 填报页不再平铺。
 *
 * 这几条口径落在三个不同组件里，且都是「删掉旧写法」型改动 —— 用源码审查盯住，
 * 防止有人把多选 / 平铺改回来（`ProjectConfigPanel.spec.ts` 已有同类做法）。
 */
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = fileUrl.pathname.replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

describe('Phase 80 学院下发：表格改单选', () => {
  const raw = source('./components/CollegeProjectPanel.vue')

  it('表格控件是单选（el-select + selectedFormId），不再有多选勾选', () => {
    expect(raw).toContain('const selectedFormId = ref<number | null>(null)')
    expect(raw).toContain('表格（必选一张）')
    expect(raw).not.toContain('selectedFormIds')
    expect(raw).not.toContain('<el-checkbox')
    expect(raw).not.toContain('可多选，可留空')
  })

  it('在线填表未选表 → 发布按钮置灰 + 载荷仍发长度 1 的数组', () => {
    expect(raw).toContain('const dispatchBlocked = computed(')
    expect(raw).toContain(':disabled="!canDispatch || dispatchBlocked"')
    expect(raw).toContain(
      'form_ids: isForm && selectedFormId.value !== null ? [selectedFormId.value] : [],',
    )
  })

  it('切到「仅附件」清掉已选表格（仅附件不允许选表）', () => {
    expect(raw).toContain('function onModeChange(): void {')
    expect(raw).toContain('@change="onModeChange"')
  })
})

describe('Phase 80 教研新建项目档案：表格口径对齐单值', () => {
  const raw = source('./components/ProjectArchiveBoard.vue')

  it('用 selectForm 写入长度 ≤1 的 form_ids，不再有「选多张只取第一张」', () => {
    expect(raw).toContain('function selectForm(id: number): void {')
    expect(raw).toContain('createForm.form_ids = [id]')
    expect(raw).toContain(':model-value="createForm.form_ids[0] ?? null"')
    expect(raw).not.toContain('toggleForm')
  })
})

describe('Phase 80 / Phase 92 §H 填报页：多开副本入口整体下线', () => {
  const raw = source('./views/FormFillView.vue')

  it('§H：MAINTENANCE 与 PROJECT 都不显示「新增表格」（按钮 / 弹窗 / 平铺 / siblings 全下线）', () => {
    // 文案与脚本态都不该再出现
    expect(raw).not.toMatch(/新增表格/)
    expect(raw).not.toContain('新增一份表格')
    expect(raw).not.toContain('copyInstanceIds')
    expect(raw).not.toContain('listInstanceSiblings')
    expect(raw).not.toContain('addInstanceForm')
    expect(raw).not.toContain('openAddForm')
    expect(raw).not.toContain('registerCopyRef')
    expect(raw).not.toContain('presetForms')
  })

})


describe('Phase 95 §1：「新增表格」彻底移除（防复活）', () => {
  it('孤儿组件 FormInstanceCard.vue 已删除（文件不存在）', () => {
    const target = resolve(process.cwd(), 'src/components/FormInstanceCard.vue')
    expect(existsSync(target)).toBe(false)
  })

  it('填报页源码不含多开副本入口的组件引用与文案', () => {
    const raw = source('./views/FormFillView.vue')
    expect(raw).not.toContain('FormInstanceCard')
    expect(raw).not.toMatch(/新增表格/)
  })
})
