/**
 * Phase 144 / 145：档案中心筛选栏「负责人 / 上传人」的组织范围契约。
 *
 * ## Phase 144 修的是什么
 *
 * `UserSelect` 不传 `collegeId` / `departmentId` 时只靠后端数据范围兜底
 * （`user_service.list_users` 的 `user_scope_filter`）—— 学院管理员会拿到**全学院**的人，
 * 于是"选中软件教研室"后，负责人下拉里仍是全院 37 人（含超管 / 其他教研室 / 演示账号）。
 * 建档弹窗的负责人一直是按组织收窄的（`form.department_id` / `form.college_id`），
 * 筛选栏这两处当年漏了。
 *
 * ## Phase 145 改的是什么
 *
 * 负责人 = **级联**（学院 → 教研室 → 人）：未定组织时下拉**禁用**、占位按组织状态三档、
 * 换组织时清空已选的人。**组织只用筛选栏已有那两个下拉**（不新增第二套，见交办 §0）。
 * 同时**收回 Phase 144 对上传人的一处副作用**：上传人只按学院收窄
 * （学院管理员无教研室归属，按教研室收窄会让他从「上传人」候选里消失）。
 *
 * 本 spec 是**源码契约**（ArchivesView 无挂载测试台，沿本目录既有惯例）。
 * ⚠️ 断言前必须剥注释（否则注释里的说明文字会命中/干扰 needle）。
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  const filePath = fileUrl.pathname.replace(/^\/+/, '')
  return readFileSync(filePath, 'utf-8')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
}

/** 取 `label="xxx"` 那个 form-item 的片段（到下一个 `</el-form-item>` 为止）。 */
function formItemOf(view: string, label: string): string {
  const start = view.indexOf(`<el-form-item label="${label}">`)
  if (start < 0) return ''
  const end = view.indexOf('</el-form-item>', start)
  return end < 0 ? view.slice(start) : view.slice(start, end)
}

function countOf(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1
}

describe('Phase 144 / 145：筛选栏「负责人 / 上传人」的组织范围', () => {
  const view = source('./views/ArchivesView.vue')
  const owner = formItemOf(view, '负责人')
  const uploader = formItemOf(view, '上传人')

  it('① 负责人：按实际教研室范围收窄（department-id 只有这一处）', () => {
    // Phase 189：负责人范围可能是筛选值，也可能是教研账号的固定 departmentId。
    const hits = view.match(/:department-id="responsibleDepartmentId"/g) ?? []
    expect(hits).toHaveLength(1)
    expect(owner).toContain(':department-id="responsibleDepartmentId"')
  })

  it('② 负责人：未选教研室时按学院兜底（college-id 只有这一处）', () => {
    const hits = view.match(/:college-id="responsibleCollegeId"/g) ?? []
    expect(hits).toHaveLength(1)
    expect(owner).toContain(':college-id="responsibleCollegeId"')
  })

  it('③ 上传人：**已按 Phase 164 下线**（不再是「只按学院收窄」）', () => {
    // 沿革：Phase 144 给上传人按学院收窄 → Phase 145 收回教研室收窄 → Phase 164 整个筛选项下线。
    // 判断兜底：这一项若回来，`formItemOf` 就能取到片段，本断言立刻红。
    expect(uploader).toBe('')
    expect(view).not.toContain('advanced.uploader_id')
    expect(view).not.toContain('v-model="advanced.uploader_id"')
  })

  it('④ 被 Phase 164 下线的六项一个都不许留（filter 只剩 7 项）', () => {
    // 只删模板不删状态，或只删状态不删模板，都会让「筛了没生效」复活 —— 两头一起钉。
    for (const gone of ['上传人', '文件类型', '转换', '创建起', '创建止']) {
      expect(formItemOf(view, gone)).toBe('')
    }
    expect(view).not.toContain('advanced.sort_by')
    expect(view).not.toContain('advanced.sort_order')
    expect(view).not.toContain('advanced.file_type')
    expect(view).not.toContain('advanced.conversion_status')
    expect(view).not.toContain('advanced.created_from')
    expect(view).not.toContain('advanced.created_to')
  })
})

describe('Phase 145：负责人 = 级联（学院 → 教研室 → 人）', () => {
  const view = source('./views/ArchivesView.vue')
  const owner = formItemOf(view, '负责人')

  it('① 负责人下拉绑了 :disabled="!orgReady" 与 :placeholder="personPlaceholder"', () => {
    expect(owner).toContain(':disabled="!orgReady"')
    expect(owner).toContain(':placeholder="personPlaceholder"')
  })

  it('② orgReady = 可见组织或登录态固定教研室（不按角色名特判）', () => {
    expect(view).toContain('const fixedDepartmentId = computed<number | null>(() =>')
    expect(view).toContain("authStore.dataScope === 'DEPARTMENT'")
    expect(view).toContain('authStore.profile.departmentId ?? null')
    expect(view).toContain('advanced.department_id ?? fixedDepartmentId.value ?? null')
    expect(view).toContain('advanced.department_id ? null : (advanced.college_id ?? null)')
    expect(view).toContain(
      'Boolean(responsibleDepartmentId.value || responsibleCollegeId.value)',
    )
    // 同一行不许再出现第二套组织下拉：高级搜索里 学院 / 教研室 各只有一个 el-select
    const advancedCard = view.slice(view.indexOf('class="advanced-card"'))
    const card = advancedCard.slice(0, advancedCard.indexOf('</el-card>'))
    expect(countOf(card, 'v-model="advanced.college_id"')).toBe(1)
    expect(countOf(card, 'v-model="advanced.department_id"')).toBe(1)
  })

  it('②″ 教研管理员使用固定教研室，不依赖不可见的组织筛选', () => {
    expect(owner).toContain(':department-id="responsibleDepartmentId"')
    expect(owner).toContain(':college-id="responsibleCollegeId"')
    expect(owner).toContain(':disabled="!orgReady"')
    expect(view).toContain("authStore.dataScope === 'DEPARTMENT'")
    expect(view).not.toContain("authStore.roles.includes('DEPARTMENT_ADMIN')")
  })

  it('②′ 占位三档文案逐字匹配', () => {
    expect(view).toContain("'搜索本教研室人员'")
    expect(view).toContain("'搜索本院人员（建议先选教研室）'")
    expect(view).toContain("'请先选择学院 / 教研室'")
    // 顺序：先判 department_id（最具体），再判 college_id，最后才是「都没选」
    const idxDept = view.indexOf("'搜索本教研室人员'")
    const idxCollege = view.indexOf("'搜索本院人员（建议先选教研室）'")
    const idxNone = view.indexOf("'请先选择学院 / 教研室'")
    expect(idxDept).toBeGreaterThan(-1)
    expect(idxCollege).toBeGreaterThan(idxDept)
    expect(idxNone).toBeGreaterThan(idxCollege)
  })

  it('③ 换组织（学院 / 教研室）时清空负责人（上传人已随之下线）', () => {
    const anchor = view.indexOf('() => [advanced.college_id, advanced.department_id]')
    expect(anchor).toBeGreaterThan(-1)
    const block = view.slice(anchor, anchor + 400)
    expect(block).toContain('advanced.responsible_user_id = undefined')
    // Phase 164：上传人整项下线 → 这条 watch 里不再有它（留着反而说明状态没删干净）
    expect(block).not.toContain('advanced.uploader_id')
    // 只依赖这两个字段：不许把 status / 其它条件挂进同一条 watch（改状态会误清人）
    expect(block).not.toContain('advanced.status')
  })

  it('④ 建档弹窗的负责人（org-first 三件套）未被本批改动', () => {
    const createOwner = formItemOf(view, '负责人')
    // formItemOf 取的是第一处「负责人」= 筛选栏；建档弹窗那处单独看 form.*
    expect(view).toContain(':department-id="form.department_id ?? null"')
    expect(view).toContain(':college-id="form.department_id ? undefined : form.college_id"')
    expect(view).toContain('include-self')
    // 筛选栏那处不该出现 form.* 的绑定
    expect(createOwner).not.toContain('form.responsible_user_id')
  })
})
