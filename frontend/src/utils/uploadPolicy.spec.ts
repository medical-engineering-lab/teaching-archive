import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  acceptForPolicy,
  clearUploadPolicyCache,
  getUploadPolicy,
} from './uploadPolicy'

const mocks = vi.hoisted(() => ({
  fetchUploadPolicy: vi.fn(),
}))

vi.mock('@/api/uploads', () => ({
  fetchUploadPolicy: mocks.fetchUploadPolicy,
}))

import type { UploadPolicy } from '@/api/uploads'

const POLICY: UploadPolicy = { allowed_extensions: ['.pdf', '.jpg'], max_bytes: 20 * 1024 * 1024 }

afterEach(() => {
  clearUploadPolicyCache()
  mocks.fetchUploadPolicy.mockReset()
})

describe('getUploadPolicy —— 缓存 / 并发去重 / 回退', () => {
  it('成功取到后缓存：第二次不再发请求', async () => {
    mocks.fetchUploadPolicy.mockResolvedValue(POLICY)
    const a = await getUploadPolicy('material')
    const b = await getUploadPolicy('material')
    expect(a).toEqual(POLICY)
    expect(b).toEqual(POLICY)
    expect(mocks.fetchUploadPolicy).toHaveBeenCalledTimes(1)
  })

  it('同 entry 并发只发一次请求（in-flight 去重）', async () => {
    let resolve: (p: UploadPolicy) => void = () => {}
    mocks.fetchUploadPolicy.mockReturnValue(
      new Promise<UploadPolicy>((r) => {
        resolve = r
      }),
    )
    const p1 = getUploadPolicy('material')
    const p2 = getUploadPolicy('material')
    expect(mocks.fetchUploadPolicy).toHaveBeenCalledTimes(1)
    resolve(POLICY)
    expect(await p1).toEqual(POLICY)
    expect(await p2).toEqual(POLICY)
  })

  it('取失败 = 返回 null（从宽），且**不缓存**（下次会重试）', async () => {
    mocks.fetchUploadPolicy.mockRejectedValue(new Error('network down'))
    const first = await getUploadPolicy('material')
    expect(first).toBeNull()

    // 失败不缓存 → 再取会重新发请求
    mocks.fetchUploadPolicy.mockResolvedValue(POLICY)
    const second = await getUploadPolicy('material')
    expect(second).toEqual(POLICY)
    expect(mocks.fetchUploadPolicy).toHaveBeenCalledTimes(2)
  })

  it('不同 entry 各自独立缓存', async () => {
    mocks.fetchUploadPolicy.mockResolvedValue(POLICY)
    await getUploadPolicy('material')
    await getUploadPolicy('attachment')
    expect(mocks.fetchUploadPolicy).toHaveBeenCalledTimes(2)
  })
})

describe('acceptForPolicy —— 软提示（不是判据）', () => {
  it('有下发清单 → 拼接成 accept', () => {
    expect(acceptForPolicy({ allowed_extensions: ['.pdf', '.jpg'], max_bytes: 1 })).toBe(
      '.pdf,.jpg',
    )
  })

  it('无策略（未取到/失败）→ undefined（浏览器不过滤 = 从宽）', () => {
    expect(acceptForPolicy(null)).toBeUndefined()
  })

  it('空清单 → undefined（不过滤）', () => {
    expect(acceptForPolicy({ allowed_extensions: [], max_bytes: 1 })).toBeUndefined()
  })
})
