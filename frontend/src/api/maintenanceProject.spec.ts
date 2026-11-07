/**
 * Phase 47：项目配置（模式 + 逐表逐人）与成员附件 API 契约。
 *
 * 只验证「打到哪个端点、载荷长什么样」，不碰后端。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post, delete: mocks.delete },
}))

import { configureProject } from './maintenance'
import { archiveModeLabel } from '@/utils/maintenanceStatus'

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
  mocks.delete.mockReset()
})

describe('Phase 47 项目配置载荷', () => {
  it('逐表逐人 + 模式 + 负责人提交到 config 端点', async () => {
    mocks.post.mockResolvedValue(envelope({ item_count: 2, skipped_count: 0 }))

    await configureProject(11, {
      archive_mode: 'FORM_ONLY',
      owner_user_id: 7,
      member_ids: [8],
      form_items: [
        { form_id: 1, user_id: 7 },
        { form_id: 2, user_id: 8 },
      ],
    })

    const [url, body] = mocks.post.mock.calls[0]
    expect(url).toBe('/maintenance/projects/11/config')
    expect(body).toMatchObject({
      archive_mode: 'FORM_ONLY',
      owner_user_id: 7,
      member_ids: [8],
    })
    expect((body as { form_items: unknown[] }).form_items).toHaveLength(2)
  })
})

describe('Phase 154：成员附件 API 已下线', () => {
  it('三个成员附件封装**已从模块导出中消失**（不是禁用）', async () => {
    const mod = await import('./maintenance')
    for (const name of [
      'listProjectAttachments',
      'uploadProjectAttachment',
      'deleteProjectAttachment',
    ]) {
      expect(name in mod, name + ' 应已随成员附件通道下线').toBe(false)
    }
  })
})

describe('Phase 47 模式文案', () => {
  it('三态有中文标签，未知/空值兜底', () => {
    expect(archiveModeLabel('FORM_ONLY')).toBe('在线填表')
    expect(archiveModeLabel('ATTACHMENT_ONLY')).toBe('仅上传附件')
    expect(archiveModeLabel('FORM_AND_ATTACHMENT')).toBe('填表 + 附件')
    expect(archiveModeLabel(null)).toBe('—')
    expect(archiveModeLabel('WHATEVER')).toBe('WHATEVER')
  })
})
