/**
 * Phase 279（2026-12-03 用户口径）：
 *
 * > 院系管理员，教研室主任新增一个档案备份和还原功能
 *
 * ```text
 * 备份  把自己数据范围内的档案 → ZIP（manifest.json + files/…），档案中心「备份」一键下载
 * 还原  选 ZIP → 后端按 archive_no 跳过已存在、只还原自己范围内、流程态统一回草稿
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

const SERVICE = source('../../backend/app/services/archive_backup_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/archives.py')
const API = source('./api/archives.ts')
const VIEW = source('./views/BackupView.vue')
const ARCHIVES = source('./views/ArchivesView.vue')

describe('Phase 279 §1 后端：导出 / 还原', () => {
  it('范围按角色收口（超管全校 / 学院本院 / 教研室本室）', () => {
    expect(SERVICE).toContain('def _scope_filter(')
    expect(SERVICE).toContain('Archive.college_id == int(principal.college_id)')
    expect(SERVICE).toContain('Archive.department_id == int(principal.department_id)')
  })

  it('ZIP 结构：manifest.json + files/', () => {
    expect(SERVICE).toContain('MANIFEST_NAME = "manifest.json"')
    expect(SERVICE).toContain('f"files/{quote(key, safe=\'\')}"')
  })

  it('还原：同编号跳过、范围外跳过、流程态回草稿', () => {
    expect(SERVICE).toContain('已存在同编号档案')
    expect(SERVICE).toContain('不在本院范围内')
    expect(SERVICE).toContain('不在本室范围内')
    expect(SERVICE).toContain('status="draft"')
  })

  it('材料三列 NOT NULL 必须带上（否则 40900 约束冲突）', () => {
    const head = SERVICE.indexOf('item = MaintenanceItem(')
    const body = SERVICE.slice(head, head + 520)
    expect(body).toContain('college_id=int(archive.college_id)')
    expect(body).toContain('department_id=int(archive.department_id)')
    expect(body).toContain('year=int(archive.year)')
  })

  it('路由：导出 GET / 还原 POST（静态段，别被 /{archive_id} 吞）', () => {
    expect(ROUTES).toContain('"/archives/backup/export"')
    expect(ROUTES).toContain('"/archives/backup/restore"')
    const exportIdx = ROUTES.indexOf('"/archives/backup/export"')
    const detailIdx = ROUTES.indexOf('"/archives/{archive_id}"')
    expect(exportIdx).toBeGreaterThan(-1)
    expect(detailIdx).toBeGreaterThan(exportIdx)
  })
})

describe('Phase 279 §2 前端：档案中心「备份 / 还原」', () => {
  it('API 走 blob 下载 + multipart 上传', () => {
    expect(API).toContain('export async function exportArchiveBackup')
    expect(API).toContain("responseType: 'blob'")
    expect(API).toContain('export async function restoreArchiveBackup')
    expect(API).toContain("form.append('file', file)")
  })

  it('Phase 321：备份/还原独立成页，档案中心工具栏不再有入口', () => {
    expect(VIEW).toContain('导出备份包')
    expect(VIEW).toContain('选择备份包还原')
    // 权限在路由 meta 收口（roles 白名单 + archive:update）
    expect(ARCHIVES).not.toContain('onBackupArchives')
  })

  it('文件选择器运行时创建（页面里不能出现 type="file"，phase92 有反向断言）', () => {
    // 只断言"有运行时赋值"，反向断言由 phase92 兜（它检查页面里没有文件输入框）
    expect(VIEW).toContain("input.type = 'file'")
  })

  it('还原前二次确认，结果分「还原 / 文件 / 跳过」报出来', () => {
    const head = VIEW.indexOf('async function onRestoreFileChange')
    const body = VIEW.slice(head, head + 1800)
    expect(body).toContain('ElMessageBox.confirm')
    expect(body).toContain('restoreArchiveBackup(file)')
    expect(body).toContain('result.skipped.length')
  })
})
