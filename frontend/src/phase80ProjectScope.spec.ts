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
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
}

describe('Phase 80 学院下发：表格改单选（2026-11-19 去掉「完成形式」后仍成立）', () => {
  const raw = source('./components/CollegeProjectPanel.vue')

  it('2026-11-19：学院下发不再选表 —— 「表格」下拉整体下线', () => {
    // 用户裁决：表一律由教研室在「项目配置」里定，学院只定"给谁 / 什么类别 / 什么时候交"。
    expect(raw).not.toContain('label="表格"')
    expect(raw).not.toContain('const selectedFormId = ref<number | null>(null)')
    expect(raw).not.toContain('const formOptions = computed(')
    expect(raw).not.toContain('selectedFormIds')
    expect(raw).not.toContain('<el-checkbox')
  })

  it('Phase 324：项目下发整体下线 —— 下发统一走「发布学年档案任务」', () => {
    // 弹窗、提交函数、入口按钮都不该再出现
    expect(raw).not.toContain('submitDispatch')
    expect(raw).not.toContain('openDispatch')
    expect(raw).not.toContain('项目下发（弹窗）')
    expect(raw).not.toContain('dispatchVisible')
    // 不再发 form_ids（历史口径仍在）
    expect(raw).not.toContain('form_ids:')
    expect(raw).not.toContain('hasForm')
  })

  it('「完成形式」单选已下线，模式不再由界面推导', () => {
    // 2026-11-19 用户裁决：在线填表 / 仅文件 二选一去掉（多一次点击且会把模式锁死）
    expect(raw).not.toContain('el-radio-group v-model="mode"')
    expect(raw).not.toContain('function onModeChange')
    expect(raw).not.toContain('const dispatchBlocked')
  })

  it('Phase 324：项目下发的表单状态与校验一并移除', () => {
    expect(raw).not.toContain('use_director: true,')
    expect(raw).not.toContain('form.value.use_director')
    expect(raw).not.toContain('勾选「教研室主任为负责人」前，请先选择下发教研室')
  })

  it('Phase 324：项目下发的「档案名称」多选随弹窗一起下线', () => {
    expect(raw).not.toContain('dispatchCategoryIds')
    expect(raw).not.toContain('label="档案类别"')
    // 学年任务的「下发对象 / 栏目范围」仍在
    expect(raw).toContain('annualTargetOptions')
    expect(raw).toContain('annualCategoryScope')
    // 不再从表格 theme_code 反推主题
    expect(raw).not.toContain('const topicOptions = computed(')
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
