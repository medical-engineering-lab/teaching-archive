import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}))

vi.mock('./http', () => ({
  default: { get: mocks.get, post: mocks.post },
}))

import {
  batchDownloadArchives,
  createArchivePreviewTicket,
  fetchConversionStatus,
  fetchContentWithTicket,
  retryConversion,
} from './files'

beforeEach(() => {
  mocks.get.mockReset()
  mocks.post.mockReset()
})

function envelope<T>(data: T) {
  return { data: { code: 0, message: 'ok', data } }
}

describe('files API 契约', () => {
  it('preview-ticket 命中档案端点并解包 data', async () => {
    mocks.post.mockResolvedValue(
      envelope({ ticket: 't', content_url: '/files/1/content?ticket=t', expires_in: 60, file_type: 'pdf', conversion_status: 'success', pending: false, message: null }),
    )
    const result = await createArchivePreviewTicket(7)
    expect(mocks.post).toHaveBeenCalledWith('/archives/7/preview-ticket')
    expect(result.ticket).toBe('t')
    expect(result.pending).toBe(false)
  })

  it('conversion 状态与重试的 URL 与方法', async () => {
    mocks.get.mockResolvedValue(
      envelope({ file_id: 3, file_kind: 'original', file_type: 'docx', conversion_status: 'pending', attempt: 0, preview_available: false, retry_allowed: false, max_retries: 3 }),
    )
    await fetchConversionStatus(3)
    expect(mocks.get).toHaveBeenCalledWith('/files/3/conversion')

    mocks.post.mockResolvedValue(envelope(null))
    await retryConversion(3)
    expect(mocks.post).toHaveBeenCalledWith('/files/3/conversion/retry')
  })

  it('票据内容与批量下载均以 blob 返回', async () => {
    const blob = new Blob(['pdf'])
    mocks.get.mockResolvedValue({ data: blob })
    const content = await fetchContentWithTicket(1, 'tk')
    expect(mocks.get).toHaveBeenCalledWith('/files/1/content', {
      params: { ticket: 'tk' },
      responseType: 'blob',
    })
    expect(content).toBe(blob)

    const zip = new Blob(['zip'])
    mocks.post.mockResolvedValue({ data: zip })
    const downloaded = await batchDownloadArchives([1, 2])
    expect(mocks.post).toHaveBeenCalledWith(
      '/archives/batch-download',
      { archive_ids: [1, 2] },
      { responseType: 'blob' },
    )
    expect(downloaded).toBe(zip)
  })
})
