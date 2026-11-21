/**
 * Phase 218（用户 2026-11-19 反馈）：档案列表里把「台账-」前缀去掉。
 *
 * 用户原话：「档案列表中台账-去掉」—— 截图里每张卡片都写着
 * 「台账-T85-2 教师处分记录」「台账-T84 教师奖惩制度」，「台账-」是生成侧
 * 给历史台账打的统一前缀，在列表里纯属噪音。
 *
 * 口径（本 spec 钉死的三条边界）：
 * 1. **只改展示**：`archive.name` 存什么还是什么；编辑表单 / 搜索 / 导出 /
 *    删除确认一律用原始名，改这里不得产生任何写库副作用。
 * 2. **四个页面一起生效**：档案中心 / 维护档案配置 / 我维护的档案 / 教师端
 *    共用 `ArchiveCompactRow`，所以在组件内清洗一次，不在宿主各写一遍。
 * 3. **幂等且安全**：不带前缀的名称（维护项「集体备课」等）原样返回；
 *    清洗后为空则回退原值，避免卡片渲染成空白。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

import { hasLedgerPrefix, stripLedgerPrefix } from '@/utils/archiveName'

function raw(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = decodeURIComponent(fileUrl.pathname).replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
}

/** 剥注释后再断言（注释里的示例文字会误命中 needle）。 */
function source(rel: string): string {
  return raw(rel)
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

describe('Phase 218 §1 stripLedgerPrefix 行为', () => {
  it('去掉「台账-」前缀', () => {
    expect(stripLedgerPrefix('台账-T85-2 教师处分记录')).toBe('T85-2 教师处分记录')
    expect(stripLedgerPrefix('台账-T84 教师奖惩制度')).toBe('T84 教师奖惩制度')
    expect(stripLedgerPrefix('台账-T01 个人简介')).toBe('T01 个人简介')
  })

  it('只剥一层，编号里的连字符不受影响', () => {
    // 条目自身的 `T85-2` / `T18-1` 这类连字符必须留下
    expect(stripLedgerPrefix('台账-T18-1 课程教学进度表')).toBe('T18-1 课程教学进度表')
    // 即便名称里再出现「台账-」，也只剥开头那一个
    expect(stripLedgerPrefix('台账-台账-重复')).toBe('台账-重复')
  })

  it('不带前缀的名称原样返回（维护项 / 手工建档）', () => {
    expect(stripLedgerPrefix('集体备课记录')).toBe('集体备课记录')
    expect(stripLedgerPrefix('T01 个人简介')).toBe('T01 个人简介')
    expect(stripLedgerPrefix('教师处分记录')).toBe('教师处分记录')
  })

  it('容错历史手工录入的全角连接符 / 下划线', () => {
    expect(stripLedgerPrefix('台账－T02 岗位职责')).toBe('T02 岗位职责')
    expect(stripLedgerPrefix('台账—T03 工作小结')).toBe('T03 工作小结')
    expect(stripLedgerPrefix('台账_T04 教学任务')).toBe('T04 教学任务')
  })

  it('「台账」后面没有分隔符时**不吞**（那是真名，不是前缀）', () => {
    expect(stripLedgerPrefix('台账管理办法')).toBe('台账管理办法')
    expect(hasLedgerPrefix('台账管理办法')).toBe(false)
  })

  it('清洗后为空则回退原值，不会渲染成空白卡片', () => {
    expect(stripLedgerPrefix('台账-')).toBe('台账-')
    expect(stripLedgerPrefix('台账-   ')).toBe('台账-   ')
  })

  it('空值安全', () => {
    expect(stripLedgerPrefix('')).toBe('')
    expect(stripLedgerPrefix(undefined)).toBe('')
    expect(stripLedgerPrefix(null)).toBe('')
    expect(hasLedgerPrefix(undefined)).toBe(false)
  })

  it('幂等：剥过一次再剥不变化', () => {
    const once = stripLedgerPrefix('台账-T85-2 教师处分记录')
    expect(stripLedgerPrefix(once)).toBe(once)
  })
})

describe('Phase 218 §2 接线：卡片行与详情标题都走同一个清洗函数', () => {
  const ROW = source('./components/ArchiveCompactRow.vue')

  it('卡片行渲染的是 displayName，不是原始 name', () => {
    expect(ROW).toContain('const displayName = computed(() => stripLedgerPrefix(props.name))')
    expect(ROW).toContain(':title="displayName"')
    expect(ROW).toContain('{{ displayName }}')
    // 原始 name 不应再直接出现在标题 span 里
    expect(ROW).not.toContain('{{ name }}')
  })

  it('复选框无障碍名也跟着用展示名', () => {
    expect(ROW).toContain('`选择 ${displayName}`')
  })

  it('详情抽屉标题去掉前缀', () => {
    const DRAWER = source('./components/ArchiveDetailDrawer.vue')
    expect(DRAWER).toContain('${detail.value.archive_no} ${stripLedgerPrefix(detail.value.name)}')
  })

  it('概览「档案名称」与抽屉标题同口径（否则同一份档案两处名字不一样）', () => {
    const OVERVIEW = source('./components/ArchiveOverviewTab.vue')
    expect(OVERVIEW).toContain('{{ stripLedgerPrefix(detail.name) }}')
  })
})

describe('Phase 218 §3 边界：编辑表单必须保留原始名（防"存回时改名"）', () => {
  const DRAWER = raw('./components/ArchiveDetailDrawer.vue')

  it('修改表单的 name 输入框绑的是 editForm.name（原始值）', () => {
    expect(DRAWER).toContain('<el-input v-model="editForm.name" />')
  })

  it('打开编辑时用 current.name 原值灌入，不经过 stripLedgerPrefix', () => {
    expect(DRAWER).toContain('editForm.name = current.name')
    expect(DRAWER).not.toContain('editForm.name = stripLedgerPrefix')
  })

  it('提交体里回传的也是 editForm.name 原值', () => {
    expect(DRAWER).toContain('name: editForm.name')
  })

  it('前端源码不再有第二处自己造的前缀清洗（唯一实现留在 utils/archiveName.ts）', () => {
    const util = raw('./utils/archiveName.ts')
    expect(util).toContain('export function stripLedgerPrefix')
    // 其他文件不得自带 `台账-` 字面量（注释里解释用不算，故剥注释后比对）
    const others = ['./views/ArchivesView.vue', './components/ArchiveCompactRow.vue'].filter(
      (rel) => source(rel).includes('台账-'),
    )
    expect(others).toEqual([])
  })
})
