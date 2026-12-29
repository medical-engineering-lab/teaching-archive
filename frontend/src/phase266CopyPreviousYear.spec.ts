/**
 * Phase 266（2026-12-03 用户裁决，截图是 T44 教学秩序检查制度的材料清单）：
 *
 * > 在操作中增加一个复制上一年档案，功能是把上一年档案复制为当期档案，避免重复工作
 *
 * （问「按整档还是单行」→ 选 **整档一次性复制**）
 *
 * ```text
 * 病象  每年都要把去年填过的内容 / 传过的文件再弄一遍。
 * 定案  材料列表标题行一个按钮 → 后端按「同栏目 + 同教研室 + 上一年」找到源档案，
 *       把内容与文件补进当前档案里**还空着**的材料；已有内容/附件的材料一律跳过。
 * ```
 *
 * 本文件钉：按钮与调用的接线（前端）+ 后端的三条硬口径（只补空、按 form_id 配对、上传类用通用附件键）。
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
const SERVICE = source('../../backend/app/services/archive_copy_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/archives.py')

describe('Phase 266 §1 前端：材料列表标题行有「复制上一年档案」', () => {
  it('按钮在**材料行的操作列**里（Phase 267：与预览/下载/删除同一行），只读态不出现、点了先二次确认', () => {
    expect(ENTRY).toContain('复制上一年档案')
    // Phase 267：从「材料列表」标题行挪进行内操作区，且只在第一行出现（整档动作）
    expect(ENTRY).toContain('v-if="canCopyPrevious && !isReadonly && row.entry_id === firstEntryId"')
    expect(ENTRY).toContain('@click.stop="onCopyPreviousYear"')
    // 标题行那块的按钮已经不再有（按材料列表头切一段判断）
    const headerBlock = ENTRY.slice(
      ENTRY.indexOf('class="material-header"'),
      ENTRY.indexOf('复制上一年档案'),
    )
    expect(headerBlock).not.toContain('复制上一年档案')
    const head = ENTRY.indexOf('async function onCopyPreviousYear')
    const body = ENTRY.slice(head, head + 900)
    expect(body).toContain('ElMessageBox.confirm')
    expect(body).toContain('不会覆盖')
    expect(body).toContain('copyPreviousYearArchive(archiveId)')
  })

  it('能力判据用**材料行**的 can_edit（档案详情接口那个字段没下发）', () => {
    expect(ENTRY).toContain('const canCopyPrevious = computed(() => entries.value.some((entry) => entry.can_edit))')
  })

  it('API 走 POST /archives/{id}/copy-previous-year', () => {
    expect(API).toContain('export async function copyPreviousYearArchive')
    expect(API).toContain('`/archives/${archiveId}/copy-previous-year`')
  })
})

describe('Phase 266 §2 后端：只补空材料、不覆盖', () => {
  it('先判"这份材料已经有东西了吗"，有就跳过', () => {
    expect(SERVICE).toContain('async def _item_has_data')
    expect(SERVICE).toContain('    if await _item_has_data(session, dst):')
    expect(SERVICE).toContain('skipped += 1')
    expect(SERVICE).toContain('continue')
  })

  it('材料按 form_id 配对（None 配 None = 上传类配上传类），同一份上一年材料只用一次', () => {
    expect(SERVICE).toContain('(item.form_id or None) == (dst.form_id or None)')
    expect(SERVICE).toContain('used: set[int] = set()')
  })

  it('上传类用上一年最新版本的文件补，且附件键必须是通用的那个（field_key NOT NULL）', () => {
    expect(SERVICE).toContain('order_by(ArchiveVersion.version_no.desc())')
    expect(SERVICE).toContain('field_key=GENERAL_ATTACHMENT_KEY')
    expect(SERVICE).not.toContain('field_key=None')
  })

  it('源档案的匹配口径：同栏目 + 同教研室 + 上一年，优先同负责人', () => {
    const head = SERVICE.indexOf('async def _previous_year_archive')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def _items_of', head))
    expect(body).toContain('Archive.category_id == archive.category_id')
    expect(body).toContain('Archive.department_id == archive.department_id')
    expect(body).toContain('Archive.year == int(archive.year) - 1')
    expect(body).toContain('Archive.deleted_at.is_(None)')
    expect(body).toContain('responsible_user_id')
  })

  it('路由带 archive:update 权限，并复用档案编辑校验（能编辑才谈得上复制进来）', () => {
    const head = ROUTES.indexOf('"/archives/{archive_id}/copy-previous-year"')
    const body = ROUTES.slice(head, ROUTES.indexOf('@router.', head + 10))
    expect(body).toContain('_update_checker')
    expect(body).toContain('ensure_can_edit_archive')
    expect(body).toContain('await session.commit()')
  })
})
