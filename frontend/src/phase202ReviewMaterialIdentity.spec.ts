/**
 * Phase 202：审核弹窗 / 对比弹窗必须标识**材料身份** —— 契约。
 *
 * 背景（真实样本）：一份档案里两名成员各交了一份 **S7-7 现代教育技术开发应用情况**，
 * 两份材料的 `title` 都是空，页面回落到 `form_name` ⇒ 审核弹窗出现两行**完全一样**的
 * 「[删除] 现代教育技术开发应用情况」，对比弹窗又只显示「表1 / 表2 + 表单名」，
 * 审核人无法确认「删的是谁的哪一份」。
 *
 * 覆盖（方案 §八 + §12.7）：
 * ① 删除 / 新增 / 修改**分块**，删除块标题带份数；
 * ② 每行显示材料编号 / 归属人 / 原表 / 内容版本，表单名只出现在「原表」；
 * ③ 材料名只读后端 `material_display_name`（**不再**用 `title || form_name || …` 冒充）；
 * ④ 摘要计数可点击 → 滚动到对应材料块并高亮一次；
 * ⑤ 删除材料按钮文案「查看删除前填报内容」，仍复用审核对比弹窗；
 * ⑥ 对比块按 `entry_id` / `form_instance_id` **精确配对**材料，禁止按数组顺序猜；
 * ⑦ 对比块标题含材料编号 / 归属人 / 原表 / 内容版本，删除块带 danger「删除」标签；
 * ⑧ 删除材料右栏标题为「删除前填报内容」，其余仍是「修改后（在线表格）」。
 *
 * ⚠️ 源码审查断言前**必须先剥注释**（JSDoc 会文档化字段名，裸断言必误挂）。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

const view = source('./views/TaskCenterView.vue')
const dto = source('./api/archives.ts')

describe('Phase 202 §4.3：ReviewMaterialRow 类型补材料身份字段', () => {
  it('六个身份字段全部有类型声明', () => {
    for (const field of [
      'entry_no: string | null',
      'owner_user_id: number | null',
      'owner_name: string | null',
      'owner_role: string | null',
      'prev_status: string | null',
      'material_display_name: string',
    ]) {
      expect(dto, field).toContain(field)
    }
  })
})

describe('Phase 202 §6：材料名只读后端下发的 material_display_name', () => {
  it('展示名函数直接取 material_display_name', () => {
    expect(view).toContain('function materialDisplayName(row: ReviewMaterialRow): string')
    expect(view).toContain('return row.material_display_name')
  })

  it('禁止再用表单名 / 文件名冒充材料名', () => {
    // 旧实现：`row.title || row.form_name || row.file_name || 材料 #id`
    expect(view).not.toContain('row.title || row.form_name')
    expect(view).not.toContain('row.form_name || row.file_name')
    expect(view).not.toContain('reviewMaterialTitle')
  })

  it('表单名只出现在「原表」字段', () => {
    expect(view).toContain('function materialFormText(row: ReviewMaterialRow): string')
    expect(view).toContain('原表：{{ materialFormText(row) }}')
  })
})

describe('Phase 202 §5.1：删除 / 新增 / 修改分块 + 每行材料身份', () => {
  it('按 change_type 分组，删除块标题带份数', () => {
    expect(view).toContain('const reviewMaterialGroups = computed<ReviewMaterialGroup[]>(()')
    expect(view).toContain('本次删除材料（${deleted.length}）')
    expect(view).toContain('本次新增材料（${added.length}）')
    expect(view).toContain('本次修改材料（${modified.length}）')
    // 空块不渲染
    expect(view).toContain('.filter((group) => group.rows.length > 0)')
  })

  it('每行单独成项显示材料编号 / 归属人 / 内容版本', () => {
    expect(view).toContain('材料编号：{{ row.entry_no')
    expect(view).toContain('归属人：{{ materialOwnerText(row) }}')
    expect(view).toContain("'删除前内容版本'")
    expect(view).toContain('materialRevisionText(row.revision_no)')
    // 归属人角色标签（教师 / 教研 …）
    expect(view).toContain('<RoleTag :role="row.owner_role" />')
  })

  it('删除标签用 danger，整行淡红底', () => {
    expect(view).toContain(":type=\"row.change_type === 'DELETED' ? 'danger' : 'warning'\"")
    expect(view).toContain(":class=\"{ 'is-deleted': row.change_type === 'DELETED' }\"")
    expect(view).toContain('.review-material-row.is-deleted')
  })

  it('文件材料显示文件名（与归属人 / 编号同排）', () => {
    expect(view).toContain('文件：{{ row.file_name')
  })
})

describe('Phase 202 §5.3：摘要计数可点击定位', () => {
  it('三个计数各自绑 focusReviewGroup', () => {
    expect(view).toContain('@click="focusReviewGroup(\'modified\')"')
    expect(view).toContain('@click="focusReviewGroup(\'added\')"')
    expect(view).toContain('@click="focusReviewGroup(\'deleted\')"')
  })

  it('滚动到材料块 + 高亮一次（不跳新页面）', () => {
    expect(view).toContain('function focusReviewGroup(key: ReviewMaterialGroupKey): void')
    expect(view).toContain(':id="`review-material-group-${group.key}`"')
    expect(view).toContain("el.scrollIntoView({ behavior: 'smooth', block: 'start' })")
    expect(view).toContain(":class=\"{ 'is-highlight': highlightedGroup === group.key }\"")
    expect(view).toContain('window.setTimeout(')
  })
})

describe('Phase 202 §5.4：删除材料的查看按钮', () => {
  it('文案改为「查看删除前填报内容」，仍走 openArchiveCompare', () => {
    expect(view).toContain("row.change_type === 'DELETED' ? '查看删除前填报内容' : '查看填报内容'")
    // 同一个弹窗：材料行按钮与对比区按钮都调 `openArchiveCompare`
    expect(view.split('@click="openArchiveCompare"').length - 1).toBeGreaterThanOrEqual(2)
  })
})

describe('Phase 202 §12.4：对比块按实例 / 材料 id 精确配对', () => {
  it('块上携带材料身份字段', () => {
    for (const field of [
      'materialId: number | null',
      'entryNo: string | null',
      'materialName: string | null',
      'ownerName: string | null',
      'ownerRole: string | null',
      'revisionNo: number | null',
    ]) {
      expect(view, field).toContain(field)
    }
    expect(view).toContain("changeType: ReviewMaterialRow['change_type'] | null")
  })

  it('两把键各自精确命中：entry_id → material_id，instance.id → form_instance_id', () => {
    expect(view).toContain('function findReviewMaterialForInstance(instance: FormInstance)')
    expect(view).toContain('reviewMaterials.value.find((row) => row.material_id === entryId)')
    expect(view).toContain(
      'reviewMaterials.value.find((row) => row.form_instance_id === instanceId)',
    )
  })

  it('不按数组下标配对（禁止 rows[idx] 之类的猜法）', () => {
    // 生成块时逐行取材料，没有 `reviewMaterials.value[idx]` / `at(idx)` 这类写法
    expect(view).not.toMatch(/reviewMaterials\.value\[(idx|index)\]/)
    expect(view).not.toMatch(/reviewMaterials\.value\.at\(/)
    expect(view).toContain('const material = findReviewMaterialForInstance(row)')
  })

  it('材料清单未回来时先补齐，避免块上身份为空', () => {
    expect(view).toContain('if (!reviewMaterials.value.length) await loadReviewMaterials(item.id)')
  })
})

describe('Phase 202 §12.5 / §12.6：对比块标题与右栏语义', () => {
  it('标题含材料 / 归属人 / 原表 / 内容版本', () => {
    expect(view).toContain('function compareBlockTitle(block: ReviewCompareBlock, idx: number): string')
    expect(view).toContain('`材料：${head}｜归属人：${owner}｜原表：${formText}｜内容版本：')
    expect(view).toContain('{{ compareBlockTitle(block, idx) }}')
  })

  it('配不到材料时只报表单，不编造身份', () => {
    expect(view).toContain('if (block.materialId === null && !block.entryNo && !block.materialName)')
    expect(view).toContain('return `表${idx + 1}｜${formText}`')
  })

  it('删除块带 danger「删除」标签', () => {
    // `<el-tag v-if="block.changeType === 'DELETED'" … type="danger" effect="dark">删除</el-tag>`
    expect(view).toMatch(
      /v-if="block\.changeType === 'DELETED'"[\s\S]{0,160}?type="danger"[\s\S]{0,80}?>\s*删除\s*<\/el-tag>/,
    )
  })

  it('删除材料右栏 = 删除前填报内容；普通修改仍是「修改后（在线表格）」', () => {
    expect(view).toContain('function compareRightPaneTitle(block: ReviewCompareBlock): string')
    expect(view).toContain("block.changeType === 'DELETED' ? '删除前填报内容' : '修改后（在线表格）'")
    expect(view).toContain('{{ compareRightPaneTitle(block) }}')
  })
})
