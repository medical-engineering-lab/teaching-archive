import { describe, expect, it } from 'vitest'
import {
  ATTACHMENT_MAX_BYTES,
  attachmentUploadError,
  formatAttachmentSize,
} from './attachment'

/**
 * Phase 116-A1 后续：本文件**反过来钉** —— 前端**不持有编译期扩展名快照**。
 *
 * 背景：A1（后端材料链白名单改读全局配置，11 → 13 项，含 `.gif` / `.jpeg`）之后，
 * 前端那份 11 项编译期常量从「正确」变成**假拒绝**。裁决 = 前端只硬拦**稳定维度**
 * （空文件 + 50MB），扩展名交给后端下发（116-(b)）；`accept` 降级为软提示。
 */
describe('attachmentUploadError —— 消费侧宽：不传 allowed 时**不判扩展名**', () => {
  it('任意扩展名一律放行（含 .exe / 无后缀 / .gif）—— 扩展名判据在库里，编译期常量追不上', () => {
    expect(attachmentUploadError('virus.exe', 10)).toBeNull()
    expect(attachmentUploadError('noext', 10)).toBeNull()
    expect(attachmentUploadError('动图.gif', 10)).toBeNull()
    expect(attachmentUploadError('照片.jpeg', 10)).toBeNull()
    expect(attachmentUploadError('立项申报书.pdf', 1024)).toBeNull()
    expect(attachmentUploadError('A.BC.DOCX', 1)).toBeNull()
    expect(attachmentUploadError('无空格.zip', ATTACHMENT_MAX_BYTES)).toBeNull()
  })

  it('**守卫（防加回硬拦）**：前端不得比后端严 —— `attachmentUploadError(\'x.exe\', 10)` 必须为 null', () => {
    // 原则：**消费侧宽**。扩展名判据来自后端库配置 `upload.allowed_extensions`，
    // 是管理员可改的**不稳定**值；编译期常量永远追不上，前端硬拦必然出现假拒绝
    // （后端本来接受的文件被挡在浏览器里）。若有人把扩展名判据加回默认路径，这条会红。
    expect(attachmentUploadError('x.exe', 10)).toBeNull()
  })

  it('只判空文件与超限（这两个是代码常量，稳定）', () => {
    expect(attachmentUploadError('a.pdf', 0)).toContain('为空')
    expect(attachmentUploadError('a.exe', 0)).toContain('为空')
    expect(attachmentUploadError('noext', 0)).toContain('为空')
    expect(attachmentUploadError('a.pdf', ATTACHMENT_MAX_BYTES + 1)).toContain('50MB')
    expect(attachmentUploadError('a.exe', ATTACHMENT_MAX_BYTES + 1)).toContain('50MB')
    expect(attachmentUploadError('a.pdf', ATTACHMENT_MAX_BYTES)).toBeNull()
  })
})

describe('attachmentUploadError —— 传了 allowed 才判扩展名（116-(b) 后端下发清单）', () => {
  it('按清单放行 / 拒绝（含「无后缀」；大小写不敏感）', () => {
    const allowed = ['.pdf', '.jpg'] as const
    expect(attachmentUploadError('a.pdf', 10, allowed)).toBeNull()
    expect(attachmentUploadError('a.PDF', 10, allowed)).toBeNull()
    expect(attachmentUploadError('a.exe', 10, allowed)).toContain('.exe')
    expect(attachmentUploadError('noext', 10, allowed)).toContain('无后缀')
  })

  it('传了清单也照样判空文件与超限', () => {
    expect(attachmentUploadError('a.pdf', 0, ['.pdf'])).toContain('为空')
    expect(attachmentUploadError('a.pdf', ATTACHMENT_MAX_BYTES + 1, ['.pdf'])).toContain('50MB')
  })

  it('空清单 = 全拒（传了就是判据，不是「不判」）', () => {
    expect(attachmentUploadError('a.pdf', 10, [])).toContain('不支持的附件类型')
  })
})

describe('attachmentUploadError —— 第 4 参 maxBytes（2026-12-23 表29 佐证 100MB）', () => {
  it('按下发的 max_bytes 判超限（100MB 通过、+1 拒）', () => {
    const allowed = ['.zip', '.rar', '.7z'] as const
    const tooBig = 100 * 1024 * 1024 + 1
    const max = 100 * 1024 * 1024
    expect(attachmentUploadError('佐证.zip', max, allowed, max)).toBeNull()
    expect(attachmentUploadError('佐证.zip', tooBig, allowed, max)).toContain('100MB')
  })

  it('不传 maxBytes 回退 50MB 常量', () => {
    expect(attachmentUploadError('a.zip', 50 * 1024 * 1024 + 1, ['.zip'])).toContain('50MB')
  })

  it('扩展名仍按第 3 参判（压缩包清单拒 .txt）', () => {
    const allowed = ['.zip', '.rar', '.7z'] as const
    expect(attachmentUploadError('a.txt', 10, allowed, 100 * 1024 * 1024)).toContain('.txt')
  })
})

describe('formatAttachmentSize', () => {
  it('按 B/KB/MB 分档', () => {
    expect(formatAttachmentSize(500)).toBe('500 B')
    expect(formatAttachmentSize(2048)).toBe('2 KB')
    expect(formatAttachmentSize(3 * 1024 * 1024)).toBe('3.0 MB')
  })
})
