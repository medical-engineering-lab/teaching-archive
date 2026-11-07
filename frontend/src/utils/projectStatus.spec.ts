/**
 * Phase 50：项目档案派生状态口径（utils/projectStatus）。
 *
 * 覆盖提示词测试点 4 / 5：待配置只显「配置」、进行中/已提交显「查看 + 变更人员」
 * 的**操作分流依据**，以及六种派生状态的中文标签。
 */
import { describe, expect, it } from 'vitest'
import {
  PROJECT_STATUS_META,
  isProjectEditable,
  projectConfigButtonText,
  projectNeedsConfig,
  projectStatusMeta,
} from './projectStatus'

describe('Phase 50 项目派生状态', () => {
  it('六种状态都有中文标签', () => {
    expect(PROJECT_STATUS_META.pending_config.label).toBe('待配置')
    expect(PROJECT_STATUS_META.in_progress.label).toBe('进行中')
    expect(PROJECT_STATUS_META.submitted.label).toBe('已提交')
    expect(PROJECT_STATUS_META.rejected.label).toBe('已退回')
    expect(PROJECT_STATUS_META.archived.label).toBe('已归档')
    expect(PROJECT_STATUS_META.cancelled.label).toBe('已撤销')
  })

  it('project_status 缺失时回退档案原始状态文本', () => {
    expect(projectStatusMeta({ status: 'draft' })).toEqual({ label: 'draft', tag: 'info' })
    expect(
      projectStatusMeta({ status: 'void', project_status: 'cancelled' }).label,
    ).toBe('已撤销')
  })

  it('待配置 / 进行中 / 已退回可撤销与编辑', () => {
    for (const s of ['pending_config', 'in_progress', 'rejected']) {
      expect(isProjectEditable({ project_status: s })).toBe(true)
    }
  })

  it('已提交 / 已归档 / 已撤销只读（审核中走审核退回，不可直接撤销）', () => {
    for (const s of ['submitted', 'archived', 'cancelled']) {
      expect(isProjectEditable({ project_status: s })).toBe(false)
    }
    expect(isProjectEditable({})).toBe(false)
  })
})

  it('配置按钮只按 config_status：指定负责人后仍未配置→配置', () => {
    expect(
      projectConfigButtonText({
        config_status: 'pending_config',
        project_status: 'in_progress',
      }),
    ).toBe('配置')
    expect(projectConfigButtonText({ config_status: 'configuring' })).toBe('继续配置')
    expect(projectConfigButtonText({ config_status: 'configured' })).toBe('调整配置')
  })

  it('配置红点看配置维度：有负责人但配置未完成仍然算待办', () => {
    expect(
      projectNeedsConfig({ config_status: 'pending_config', project_status: 'in_progress' }),
    ).toBe(true)
    expect(projectNeedsConfig({ config_status: 'configured', project_status: 'in_progress' })).toBe(
      false,
    )
    expect(projectNeedsConfig({ project_status: 'pending_config' })).toBe(true)
  })
