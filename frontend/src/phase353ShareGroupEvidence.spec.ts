/**
 * Phase 353（2026-12-23 用户反馈，附截图：T37「听课登记与记录」填报页）：
 *
 * > 上传的ＰＤＦ这是一个合集，同一个人连续的几行都共用一个ＰＤＦ作为佐证
 *
 * 口径（用户选型「上传后自动共享到同组行」）：
 * - 附件列配了 `options.share_group_field`（T37 = `col7` 听课教师）时，上传一份 PDF 后
 *   **自动把同一个 `{attachment_id, file_name, file_size}` 引用复制给同一个分组键且连续的行**；
 * - 替换（上传新文件）时共享组不传 `replace_attachment_id`（旧附件还被别的行引用着，不能软删）；
 * - 删除 = 清掉整组的引用；附件行只在组外没人引用时才调删除接口。
 *
 * 纯函数在 `utils/fieldAttachment.ts`，表格插槽用源码契约钉（jsdom 里 el-table 不渲染行插槽）。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import {
  contiguousShareGroup,
  isSharedAttachment,
  shareGroupKeyOf,
} from '@/utils/fieldAttachment'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8').replace(
    /\r\n/g,
    '\n',
  )
}

const ROWS = [
  { col7: '教师A', col8: null },
  { col7: '教师A', col8: null },
  { col7: '教师A', col8: null },
  { col7: '教师B', col8: null },
  { col7: '教师B', col8: null },
  { col7: '教师A', col8: null }, // 不连续 → 另起一组
]

describe('Phase 353 §1 shareGroupKeyOf：分组键取值', () => {
  it('字符串/数字转字符串并 trim；空值 → 空串（不参与共享）', () => {
    expect(shareGroupKeyOf({ col7: '教师A ' }, 'col7')).toBe('教师A')
    expect(shareGroupKeyOf({ col7: 12 }, 'col7')).toBe('12')
    expect(shareGroupKeyOf({ col7: null }, 'col7')).toBe('')
    expect(shareGroupKeyOf({ col7: '   ' }, 'col7')).toBe('')
    expect(shareGroupKeyOf(undefined, 'col7')).toBe('')
  })

  it('数组（多选）用 | 连接', () => {
    expect(shareGroupKeyOf({ col7: ['张', '李', '王'] }, 'col7')).toBe('张|李|王')
    expect(shareGroupKeyOf({ col7: ['张', '', null] }, 'col7')).toBe('张')
  })
})

describe('Phase 353 §2 contiguousShareGroup：连续同组区间', () => {
  it('第 1 行 → [0,2]（教师A 3 行）；第 4 行 → [3,4]（教师B 2 行）', () => {
    expect(contiguousShareGroup(ROWS, 0, 'col7')).toEqual({ start: 0, end: 2 })
    expect(contiguousShareGroup(ROWS, 3, 'col7')).toEqual({ start: 3, end: 4 })
  })

  it('不连续的同一个人另起一组：第 6 行 → [5,5]', () => {
    expect(contiguousShareGroup(ROWS, 5, 'col7')).toEqual({ start: 5, end: 5 })
  })

  it('分组键为空 / 越界 → null（不参与共享）', () => {
    const rows = [{ col7: '' }, { col7: null }, { col7: '教师A' }]
    expect(contiguousShareGroup(rows, 0, 'col7')).toBeNull()
    expect(contiguousShareGroup(rows, 1, 'col7')).toBeNull()
    expect(contiguousShareGroup(rows, 9, 'col7')).toBeNull()
    expect(contiguousShareGroup(rows, 2, 'col7')).toEqual({ start: 2, end: 2 })
  })
})

describe('Phase 353 §3 isSharedAttachment：还有别的行引用同一个附件吗', () => {
  it('组内多行引用同一 attachment_id → true；只有自己 → false', () => {
    const ref = { attachment_id: 137, file_name: '合集.pdf', file_size: 100 }
    const rows = [{ col8: ref }, { col8: { ...ref } }, { col8: null }]
    expect(isSharedAttachment(rows, 0, 'col8', 137)).toBe(true)
    // 只有自己引用（别的行都是 null / 另一个附件）→ false
    const solo = [{ col8: { ...ref } }, { col8: null }, { col8: { attachment_id: 138 } }]
    expect(isSharedAttachment(solo, 0, 'col8', 137)).toBe(false)
  })

  it('别的行引用的是另一个附件 → false', () => {
    const rows = [
      { col8: { attachment_id: 137 } },
      { col8: { attachment_id: 138 } },
    ]
    expect(isSharedAttachment(rows, 0, 'col8', 137)).toBe(false)
  })
})

describe('Phase 353 §4 FormRenderer 源码契约', () => {
  const RENDERER = source('./components/FormRenderer.vue')
  const SERVICE = source('../../backend/app/services/form_field_attachment_service.py')

  it('附件列读 options.share_group_field 做分组列', () => {
    expect(RENDERER).toContain('share_group_field')
    expect(RENDERER).toContain('contiguousShareGroup(rows.value, index, groupKey)')
  })

  it('上传后把同一份引用复制给同组其余行（自动共享）', () => {
    expect(RENDERER).toContain('other[field.key] = { ...created }')
    expect(RENDERER).toContain('同组 ${group.end - group.start + 1} 行已共用这份合集')
  })

  it('共享组替换不传 replace_attachment_id（旧附件还被别人引用着）', () => {
    expect(RENDERER).toContain('const replaceId = isGroup ? null : (current?.attachment_id ?? null)')
  })

  it('共享组删除 = 清整组引用；组外没人引用才调删除接口', () => {
    expect(RENDERER).toContain('group.start + k')
    expect(RENDERER).toContain('sharedElsewhere')
    expect(RENDERER).toContain('已删除共享佐证')
  })

  it('模板：非首行不给删除按钮（共用首行那份），首行显示「共用 N 行」角标', () => {
    expect(RENDERER).toContain('v-if="canEdit && !isSharedFollower(pageOffset + $index, field.key)"')
    expect(RENDERER).toContain('attach-shared-tag')
    expect(RENDERER).toContain('共用 {{ sharedRowCountOf(pageOffset + $index, field.key) }} 行')
  })

  it('后端：仍被多行引用的附件不软删（替换 / 删除都跳过）', () => {
    expect(SERVICE).toContain('_shared_attachment_ids')
    expect(SERVICE).toContain('int(replace_attachment_id) not in shared_ids')
    expect(SERVICE).toContain('"shared": True')
  })

  it('T37 配置脚本把 col8 的分组列指向 col7（听课教师）', () => {
    const script = source('../../backend/scripts/set_form37_share_group.py')
    expect(script).toContain('FORM_NO = "37"')
    expect(script).toContain('FIELD_KEY = "col8"')
    expect(script).toContain('GROUP_FIELD = "col7"')
    expect(script).toContain('options["share_group_field"] = GROUP_FIELD')
  })
})
