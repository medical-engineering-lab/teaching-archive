/**
 * Phase 273（2026-12-03 用户裁决，院系管理员的 T84 材料清单）：
 *
 * > 删除功能之前增加一个汇总，功能是将教研室填好的档案汇总至院系档案，减少工作量
 *
 * （问「合并方式」→ 选 **追加到现有内容后面**）
 *
 * ```text
 * 入口  「材料列表」操作列，**删除之前**：预览 · 下载 · 汇总 · 删除 · 复制上一年档案；
 *       只有院系级档案（department_id === college_id）才显示，且只在第一行（整档动作）。
 * 后端  同栏目 + 同学年 + 同学院 + 其它教研室的档案 → 内容追加、文件按存储路径去重。
 * 幂等  靠内容去重（行 JSON 全等 / 附件 storage_path），不落标记；重复点不会插两遍。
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

const ENTRY = source('./components/ArchiveEntryContent.vue')
const API = source('./api/archives.ts')
const SERVICE = source('../../backend/app/services/archive_aggregate_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/archives.py')

describe('Phase 273 §1 前端：汇总按钮在「删除」之前、只在院系级档案上', () => {
  it('按钮位置：删除之前', () => {
    const summary = ENTRY.indexOf('onAggregateDepartments"')
    const del = ENTRY.indexOf('onDeleteRow(row)"')
    expect(summary).toBeGreaterThan(-1)
    expect(del).toBeGreaterThan(-1)
    expect(summary).toBeLessThan(del)
    expect(ENTRY).toMatch(/>\s*汇总\s*<\/el-button>/)
  })

  it('院系级判据来自档案归属（departmentId === collegeId），且只在第一行', () => {
    expect(ENTRY).toContain('const isCollegeLevelArchive = computed(')
    expect(ENTRY).toContain('Number(props.departmentId) === Number(props.collegeId)')
    expect(ENTRY).toContain('row.entry_id === firstEntryId')
  })

  it('二次确认说清"追加、不覆盖"', () => {
    const head = ENTRY.indexOf('async function onAggregateDepartments')
    const body = ENTRY.slice(head, head + 1200)
    expect(body).toContain('ElMessageBox.confirm')
    expect(body).toContain('已有内容不会被覆盖')
    expect(body).toContain('aggregateDepartments(archiveId)')
  })

  it('API 走 POST /archives/{id}/aggregate-departments', () => {
    expect(API).toContain('export async function aggregateDepartments')
    expect(API).toContain('`/archives/${archiveId}/aggregate-departments`')
  })
})

describe('Phase 273 §2 后端：来源口径 / 追加 / 幂等', () => {
  it('只允许院系级档案，且已归档/已撤销不能再汇总', () => {
    expect(SERVICE).toContain('int(archive.department_id or 0) != int(archive.college_id or 0)')
    expect(SERVICE).toContain('已归档 / 已撤销的档案不能再汇总')
  })

  it('来源 = 同栏目 + 同学年 + 同学院 + **其它教研室**，排除已撤销', () => {
    const head = SERVICE.indexOf('async def _source_archives')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def aggregate_departments', head))
    expect(body).toContain('Archive.category_id == archive.category_id')
    expect(body).toContain('Archive.year == archive.year')
    expect(body).toContain('Archive.college_id == archive.college_id')
    expect(body).toContain('Archive.department_id != archive.department_id')
    expect(body).toContain('ArchiveStatus.VOID')
  })

  it('追加语义：院系自己填的留在前面，源行接在后面', () => {
    expect(SERVICE).toContain('merged = existing + fresh')
    expect(SERVICE).toContain('_row_signature')
  })

  it('幂等：内容按 JSON 全等去重、附件按 storage_path 去重', () => {
    expect(SERVICE).toContain('if not fresh:')
    expect(SERVICE).toContain('seen = {row.storage_path for row in existing}')
    expect(SERVICE).toContain('if row.storage_path in seen:')
    // 不能再用 archive.metadata_json 记帐（那个列属于 archive_file）
    expect(SERVICE).not.toContain('archive.metadata_json =')
  })

  it('路由带 archive:update 权限并复用档案编辑校验', () => {
    const head = ROUTES.indexOf('"/archives/{archive_id}/aggregate-departments"')
    const body = ROUTES.slice(head, ROUTES.indexOf('@router.', head + 10))
    expect(body).toContain('_update_checker')
    expect(body).toContain('ensure_can_edit_archive')
    expect(body).toContain('await session.commit()')
  })
})
