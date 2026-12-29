/**
 * Phase 268（2026-12-03 用户裁决，档案中心勾选态截图）：
 *
 * > 超级管理员、院系管理员、教研室主任 新增一个批量取消分配功能
 *
 * ```text
 * 需求  能把人"分进去"，就得能把人"撤出来"——勾选多条 → 一次性退回未分配池。
 * 语义  与「批量分配」同构：逐条尽力而为（每条 SAVEPOINT），返回 unassigned / skipped / failed。
 * 口径  archive.responsible_user_id 是 NOT NULL（库里实测）→ "取消"不是置空，
 *       而是退回该学院的院系管理员（未分配池的实际形态就是院系管理员占位）。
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

const VIEW = source('./views/ArchivesView.vue')
const API = source('./api/archives.ts')
const SERVICE = source('../../backend/app/services/archive_unassign_service.py')
const ROUTES = source('../../backend/app/api/v1/endpoints/archives.py')

describe('Phase 268 §1 前端：工具栏「批量取消分配」', () => {
  it('按钮存在、按勾选的"有负责人"行计数、走确认后调用接口', () => {
    expect(VIEW).toContain('批量取消分配')
    expect(VIEW).toContain('v-if="canBatchUnassign"')
    expect(VIEW).toContain(':disabled="!unassignableSelection.length"')
    expect(VIEW).toContain('@click="onBatchUnassign"')
    const head = VIEW.indexOf('async function onBatchUnassign')
    const body = VIEW.slice(head, head + 1400)
    expect(body).toContain('ElMessageBox.confirm')
    expect(body).toContain('batchUnassignArchives(')
    expect(body).toContain('await load()')
  })

  it('角色口径：与批量分配同一批（非教师 + archive:update）', () => {
    expect(VIEW).toContain('const canBatchUnassign = computed(() => canBatchAssign.value)')
    expect(VIEW).toContain("const canBatchAssign = computed(\n  () => !isTeacher.value && authStore.hasPermission('archive:update'),\n)")
  })

  it('只数"当前有负责人"的行：本来在未分配池的不算', () => {
    expect(VIEW).toContain(
      'selection.value.filter((row) => Boolean(row.responsible_user_id))',
    )
  })

  it('API 走 POST /archives/batch-unassign', () => {
    expect(API).toContain('export async function batchUnassignArchives')
    expect(API).toContain("'/archives/batch-unassign'")
  })

  it('失败逐条回显（不吞掉原因）', () => {
    const head = VIEW.indexOf('async function onBatchUnassign')
    const body = VIEW.slice(head, head + 1600)
    expect(body).toContain('部分档案未取消分配')
    expect(body).toContain('item.reason')
  })
})

describe('Phase 268 §2 后端：逐条尽力而为 + 闸门', () => {
  it('每条一个 SAVEPOINT，单条失败不拖垮整批', () => {
    expect(SERVICE).toContain('async with session.begin_nested():')
    expect(SERVICE).toContain('failed.append(')
    expect(SERVICE).toContain('unassigned if changed else skipped')
  })

  it('闸门：未分配跳过 / 无权 / 已删 / 已撤销 / 审核中 / 已有内容', () => {
    expect(SERVICE).toContain('== "unassigned"')
    expect(SERVICE).toContain('_can_edit_metadata')
    expect(SERVICE).toContain('档案已删除，不能取消分配')
    expect(SERVICE).toContain('档案已作废，不能取消分配')
    expect(SERVICE).toContain('档案正在审核中，不能取消分配')
    expect(SERVICE).toContain('该档案已有填报内容')
  })

  it('"已有内容"两个来源都看：表单内容 + 上传类附件', () => {
    const head = SERVICE.indexOf('async def _has_filled_content')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def _drop_owner_member', head))
    expect(body).toContain('ArchiveFormData.content.isnot(None)')
    expect(body).toContain('ArchiveFormAttachment.id')
    expect(body).toContain('ArchiveFormAttachment.deleted_at.is_(None)')
  })

  it('⚠️ responsible_user_id NOT NULL：退回院系管理员占位，不是置空', () => {
    expect(SERVICE).not.toContain('archive.responsible_user_id = None')
    expect(SERVICE).toContain('async def _college_admin_id')
    expect(SERVICE).toContain('Role.code == "COLLEGE_ADMIN"')
    expect(SERVICE).toContain('archive.responsible_user_id = admin_id')
    expect(SERVICE).toContain('archive.assign_status = "unassigned"')
  })

  it('成员行：没附件才删，有附件降级为协作人（不能连附件一起 cascade 掉）', () => {
    const head = SERVICE.indexOf('async def _drop_owner_member')
    const body = SERVICE.slice(head, SERVICE.indexOf('async def unassign_one', head))
    expect(body).toContain('ArchiveMemberAttachment')
    expect(body).toContain('delete(ArchiveMember)')
    expect(body).toContain('row.role = "CONTRIBUTOR"')
  })

  it('路由带 archive:update 权限', () => {
    const head = ROUTES.indexOf('"/archives/batch-unassign"')
    const body = ROUTES.slice(head, ROUTES.indexOf('@router.', head + 10))
    expect(body).toContain('_update_checker')
    expect(body).toContain('batch_unassign(')
    expect(body).toContain('await session.commit()')
  })
})
