/**
 * Phase 92（docs/phase92-backlog-fix.md §A / §G / §2）—— 源码审查契约。
 *
 * §A 手动上传 = 只登记 + 标准完成流程：
 * - 弹窗档案类型**只留「项目档案」**（「维护档案」「手工档案」选项均已下线）；
 * - **不再自动提交**（`submitArchive` 引用整体下线）。
 *
 * §G 手动上传 = **只建档（必须选表）**：
 * - 弹窗**删掉文件控件**（「上传文件」tab / 「文件」行 / 「选择文件」按钮）；
 * - 不选表 → 提示「请选择表格」并阻断建档；
 * - 建档成功 → 关弹窗 + **回列表** + 提示到详情「材料清单 →「+ 新增材料」」填写（**不跳**填报页 / 详情）。
 *
 * §2 档案文件可见：Phase 92 加的 `ArchiveFileVersions.vue`（只读「档案文件（上传的版本）」）
 * **Phase 154 第 2 批已整体删除** —— 附件页签退役、审核弹窗改为「只显示本次审什么」，
 * 它失去全部消费方；档案级版本核对由「材料清单（文件材料预览 / 下载）」与
 * 「历史记录」页签承担。
 *
 * ⚠️ 断言前必须剥注释（组件 JSDoc 里会文档化端点/符号，裸断言必误挂）。
 */
import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '') // 去掉 URL 前导斜杠（Windows 盘符）
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

describe('Phase 92 §A：手动上传改造（ArchivesView）', () => {
  const view = source('./views/ArchivesView.vue')

  it('弹窗档案类型**只留「项目档案」**（「维护档案」「手工档案」选项均已下线）', () => {
    expect(view).toContain('>项目档案</el-radio>')
    expect(view).not.toContain('>手工档案</el-radio>')
    expect(view).not.toContain('>维护档案</el-radio>')
  })

  it('文件可选：「请选择要上传的文件」拦截分支已删', () => {
    expect(view).not.toContain('请选择要上传的文件')
  })

  it('不再自动提交：submitArchive 引用（含 import）整体下线', () => {
    expect(view).not.toContain('submitArchive')
  })

  it('§G/§2：建档成功 → 关弹窗 + 直开详情；未提交关闭时物理删除', () => {
    expect(view).toContain('await openDetailById(created.archive_id)')
    expect(view).toContain("ElMessage.success('已建档')")
    expect(view).not.toContain("name: 'form-fill'")
  })

  it('「存为草稿」双按钮合并为单「建档」主操作', () => {
    expect(view).not.toContain('存为草稿')
    expect(view).not.toContain('上传并提交审核')
    expect(view).toMatch(/建档\s*<\/el-button>/)
  })

  it('API 层 archive_type 只接受 PROJECT 或空串（手工档案不传该字段）', () => {
    expect(source('./api/archives.ts')).toContain("archive_type?: 'PROJECT' | ''")
  })
})

describe('Phase 92 §G：手动上传 = 只建档（必须选表）', () => {
  const view = source('./views/ArchivesView.vue')

  it('弹窗无「上传文件」tab / 「文件」行 / 「选择文件」按钮', () => {
    expect(view).not.toContain('>上传文件</el-radio-button>')
    expect(view).not.toContain('选择文件')
    expect(view).not.toContain('未选择文件')
    expect(view).not.toContain('type="file"')
    expect(view).not.toContain('uploadMode')
    expect(view).not.toContain('useForm')
  })

  it('必须选表：不选表 → 提示「请选择表格」并阻断建档', () => {
    expect(view).toContain("ElMessage.warning('请选择表格')")
  })

  it('建档案不传文件（只登记表单）', () => {
    expect(view).not.toContain('file: useForm')
    // Phase 96 §0-2：「要表格」传 form_id、「不要表格」不传（`hasForm` 三元分流）
    expect(view).toContain('form_id: hasForm ? form.form_id : undefined,')
  })

  it('主按钮统一「建档」（不再有「选表建档并去填写」）', () => {
    expect(view).toContain('>建档</el-button>')
    expect(view).not.toContain('选表建档并去填写')
  })
})

describe('Phase 92 §2：档案文件区块（Phase 154 起整体下线）', () => {
  it('旧组件 `ArchiveFileVersions.vue` 与「看不到材料」的旧弹窗都不在了', () => {
    for (const rel of ['./components/ArchiveFileVersions.vue', './components/ArchiveDetailDialog.vue']) {
      const path = decodeURIComponent(new URL(rel, import.meta.url).pathname)
      expect(existsSync(path.replace(/^\/+/, '')), `${rel} 应已删除`).toBe(false)
    }
  })

  it('审核弹窗不再挂载档案文件区块（§3.2：一屏只显示「本次审什么」）', () => {
    const src = source('./views/TaskCenterView.vue')
    expect(src).not.toContain('ArchiveFileVersions')
    expect(src).not.toContain('label="档案文件"')
    // 审核弹窗的附件区块也一并消失
    expect(src).not.toContain('label="附件"')
  })

  it('附件页签组件已删除（不是只读保留）', () => {
    const path = decodeURIComponent(new URL('./components/ArchiveAttachmentsTab.vue', import.meta.url).pathname)
    expect(existsSync(path.replace(/^\/+/, ''))).toBe(false)
  })
})
