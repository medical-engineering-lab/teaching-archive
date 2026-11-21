/**
 * Phase 211（用户 2026-11-18 裁决）：**档案卡片只显示「编号 + 档案名称」**。
 *
 * 用户原话：截图圈着卡片的两行字，只留一句「只显示编号 档案名称」。
 *
 * ```text
 * 改前  台账-T81 发表科技论文、译文          ← 名称
 *       编号：JY-… · 栏目：… · 负责人：… · 学年 · 来源：…   ← 5 项
 *
 * 改后  台账-T81 发表科技论文、译文
 *       编号：JY-…
 * ```
 *
 * 裁决范围（AskUserQuestion 两次答复）：
 * 1. **两处都改成一样** —— 教师端「档案填报」+ 管理端「档案中心」；
 * 2. **只删元信息，标签都留** —— 左侧类型标签（维护/项目档案）与右侧状态标签
 *    （草稿/已提交/已归档）原样保留，只把第二行砍到「编号」一项。
 *
 * 为什么必须留编号：台账按「教研室 × 栏目」各存一份，同栏目四份档案**名称完全相同**，
 * 编号尾段是唯一能区分它们的东西（这也是 11-17 加「教研室」那一项想解决的问题，
 * 现在换成更省地方的做法：靠编号认，认不出就切「教研室」筛选收敛范围）。
 *
 * 断言分两层：源码结构（其余四项确实不在）+ 把两个 `*Meta()` 抠出来真跑一遍
 * （钉住「算出来只有一项」，而不是「写了什么」）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  // 中文路径下 `URL.pathname` 是百分号编码的，必须先解码
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const VIEW = source('./views/ArchivesView.vue')
const TABS = source('./components/TeacherArchiveTabs.vue')

/** 括号配对地取出一个函数声明（含函数体），不靠行号。 */
function extractFunction(text: string, name: string): string {
  const head = text.indexOf(`function ${name}(`)
  if (head < 0) throw new Error(`function not found: ${name}`)
  const open = text.indexOf('{', text.indexOf(')', head))
  let depth = 0
  let i = open
  for (; i < text.length; i += 1) {
    if (text[i] === '{') depth += 1
    else if (text[i] === '}') {
      depth -= 1
      if (depth === 0) break
    }
  }
  return text.slice(head, i + 1)
}

/** 去掉 TypeScript 类型标注后当普通 JS 求值 —— 只为比较「算出来的值」。 */
function loadMetaFunction(text: string, name: string): (row: Record<string, unknown>) => string[] {
  const js = extractFunction(text, name)
    .replace(/:\s*ArchiveRow/g, '')
    .replace(/:\s*string\[\]/g, '')
  return new Function(`${js}\nreturn ${name}`)() as (row: Record<string, unknown>) => string[]
}

describe('Phase 211 §1 管理端档案中心：第二行只有编号（Phase 226 起加回负责人）', () => {
  /**
   * 2026-11-19 修订（Phase 226）：用户提出新主线「教研室主任在档案中心把档案**逐项
   * 分配**给不同老师」，主任必须在列表上一眼看出每项挂在谁名下 —— 所以「负责人」
   * 一项**加回来**，其余（栏目 / 学年 / 来源 / 教研室）仍然不上卡片。
   * 断言随之改成「恰好两项：编号 + 负责人」，仍钉住「不做属性表横排复刻」这条本意。
   */
  it('`archiveCardMeta` 产出两项：编号 + 负责人', () => {
    const meta = loadMetaFunction(VIEW, 'archiveCardMeta')({
      archive_no: 'JY-B-JY-BJ-S8-202600-000031',
      category_name: 'T81 发表科技论文、译文',
      responsible_name: '王小明',
      year: 2026,
      source: 'maintenance',
      department_name: '计算机应用教研室',
    })
    expect(meta).toHaveLength(2)
    expect(meta[0]).toBe('编号：JY-B-JY-BJ-S8-202600-000031')
    expect(meta[1]).toBe('负责人：王小明')
  })

  it('编号缺失时回落「—」，不渲染成 `编号：undefined`', () => {
    expect(loadMetaFunction(VIEW, 'archiveCardMeta')({ archive_no: null })[0]).toBe('编号：—')
  })

  it('负责人缺失时回落「未指定」，不渲染成 `负责人：undefined`', () => {
    expect(loadMetaFunction(VIEW, 'archiveCardMeta')({ archive_no: 'A-1' })[1]).toBe(
      '负责人：未指定',
    )
  })

  it('其余三项仍然从函数体里消失（栏目 / 学年 / 来源）', () => {
    const body = extractFunction(VIEW, 'archiveCardMeta')
    for (const label of ['栏目：', '来源：', '教研室：']) {
      expect(body).not.toContain(label)
    }
    // 学年是裸值，不是带前缀的项 —— 靠 `row.year` 判断
    expect(body).not.toContain('row.year')
  })

  it('不按角色分支、不做可变拼接 —— 一个 return 直接给两项', () => {
    const body = extractFunction(VIEW, 'archiveCardMeta')
    expect(body).not.toContain('canFilterDepartment')
    expect(body).not.toContain('splice')
    expect(body).toContain('负责人：${owner}')
  })

  it('`archiveSourceLabel` 不再被本页引用（避免留下未使用的 import）', () => {
    expect(VIEW).not.toContain('archiveSourceLabel')
  })
})

describe('Phase 211 §2 教师端「档案填报」：同样只剩编号', () => {
  it('`assignedMeta` 只产出一项编号', () => {
    const meta = loadMetaFunction(TABS, 'assignedMeta')({
      archive_no: 'JY-B-JY-BJ-S8-202600-000031',
      category_name: 'T81 发表科技论文、译文',
      year: 2026,
    })
    expect(meta).toHaveLength(1)
    expect(meta[0]).toContain('编号：')
  })

  it('栏目与学年不再铺在卡片上', () => {
    const body = extractFunction(TABS, 'assignedMeta')
    expect(body).not.toContain('栏目：')
    expect(body).not.toContain('row.year')
  })
})

describe('Phase 211 §3 标签一个都没删（只砍元信息）', () => {
  it('管理端卡片仍渲染类型标签与状态标签', () => {
    expect(VIEW).toContain(':type-label="archiveTypeText(row.archive_type)"')
    expect(VIEW).toContain('row.assign_status === \'unassigned\' ? \'未分配\' : statusText(')
  })

  it('教师端「档案填报」卡片仍带「项目档案」标签与状态', () => {
    const start = TABS.indexOf('<el-tab-pane name="assigned">')
    const block = TABS.slice(start, TABS.indexOf('</el-tab-pane>', start))
    expect(block).toContain('type-label="项目档案"')
    expect(block).toContain(':status-text="archiveStatusText(row.status)"')
    expect(block).toContain(':meta-items="assignedMeta(row)"')
  })
})
