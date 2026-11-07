/**
 * Phase 61（P0-3）：错误提示「一个错误只弹一次」；Phase 92 §4：单槽升级为
 * **按文案**去重（`Map<message, timestamp>`，2000ms 窗口）—— 交替出现的
 * A / B / A / B 不再逐条放行（实测一次交互叠 4~5 条红条的根因）。
 *
 * 规则：**拦截器统一弹**（`api/http.ts` → `notifyError`），调用方不再自己弹
 * （改为同一个 `notifyError`）—— 同一条文案在去重窗口内被吞掉，用户只看到一条。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ error: vi.fn(), warning: vi.fn() }))
vi.mock('element-plus', () => ({ ElMessage: { error: mocks.error, warning: mocks.warning } }))

import { __resetNotifyForTest, notifyError, notifyWarning } from '@/utils/notify'

describe('错误提示去重', () => {
  beforeEach(() => {
    mocks.error.mockClear()
    mocks.warning.mockClear()
    __resetNotifyForTest()
    vi.useRealTimers()
  })

  it('拦截器弹过之后，组件再弹同文案会被吞掉（一次失败只一条）', () => {
    const text = '档案编号 M-C-JX-R-JX-RJ-S1-1-202600-12314 已被「同号那份」占用（#101）'
    notifyError(text)
    notifyError(text)
    notifyError(text)
    expect(mocks.error).toHaveBeenCalledTimes(1)
    expect(mocks.error).toHaveBeenCalledWith(text)
  })

  it('Phase 92 §4：同一错误连发 3 次（窗口内）→ 只弹 1 条', () => {
    notifyError('同一个 400')
    notifyError('同一个 400')
    notifyError('同一个 400')
    expect(mocks.error).toHaveBeenCalledTimes(1)
  })

  it('Phase 92 §4：两条不同文案交替连发 → 各弹 1 条（共 2 条，单槽时代的漏网场景）', () => {
    notifyError('错误甲')
    notifyError('错误乙')
    notifyError('错误甲')
    notifyError('错误乙')
    expect(mocks.error).toHaveBeenCalledTimes(2)
    expect(mocks.error).toHaveBeenNthCalledWith(1, '错误甲')
    expect(mocks.error).toHaveBeenNthCalledWith(2, '错误乙')
  })

  it('不同文案照常都弹', () => {
    notifyError('第一条失败')
    notifyError('第二条失败')
    expect(mocks.error).toHaveBeenCalledTimes(2)
  })

  it('空文案不弹', () => {
    notifyError('')
    expect(mocks.error).not.toHaveBeenCalled()
  })

  it('超过去重窗口（2000ms）后同文案会再弹', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-10-07T12:00:00Z'))
    notifyError('同一条文案')
    vi.setSystemTime(new Date('2026-10-07T12:00:03Z'))
    notifyError('同一条文案')
    expect(mocks.error).toHaveBeenCalledTimes(2)
  })

  it('Phase 131：**警告**同文案在窗口内连发 → 只弹 1 条（连点「预览」不再叠 4 条黄条）', () => {
    const text = '该材料还没填写内容，也没有附件。点「修改」填写并保存后即可预览。'
    notifyWarning(text)
    notifyWarning(text)
    notifyWarning(text)
    notifyWarning(text)
    expect(mocks.warning).toHaveBeenCalledTimes(1)
    expect(mocks.warning).toHaveBeenCalledWith(text)
  })

  it('Phase 131：错误与警告**互不吞** —— 同一句话、不同级别 → 各弹各的 1 条', () => {
    const text = '同一句话'
    notifyError(text)
    notifyWarning(text)
    expect(mocks.error).toHaveBeenCalledTimes(1)
    expect(mocks.warning).toHaveBeenCalledTimes(1)
  })

  it('force：写操作失败每次都弹，紧接着的组件同文案提示仍被吞（一次失败仍只有一条）', () => {
    const text = '用户名或密码错误'

    notifyError(text, { force: true }) // 拦截器：用户动作 → 强制弹
    notifyError(text) // 组件 catch：同文案 → 被吞
    expect(mocks.error).toHaveBeenCalledTimes(1)

    notifyError(text, { force: true }) // 用户又点了一次 → 必须再弹
    expect(mocks.error).toHaveBeenCalledTimes(2)
    expect(mocks.error).toHaveBeenLastCalledWith(text)
  })
})
