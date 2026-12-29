/**
 * Phase 213（用户 2026-11-18 裁决）：「表格库与配置」→「表格配置」，并**从只读改成可增删改**。
 *
 * 用户原话：「院系管理员的表格库与配置改为表格配置，功能是对档案的类型，标题进行增删改查」。
 *
 * 三次追问后的口径：
 * ```text
 * ① 管哪些字段  表号 / 表名 / 结构类型 三项都可改（表号也放开）
 * ② 删除怎么算  **软删**（status=0）—— 表格被档案引用，硬删会让历史档案指向空记录
 * ③ 给谁        院系（学院）管理员 + 超级管理员；教研室管理员仍只读
 *                **2026-12-01 更新**：教研室连只读页面也撤了（用户裁决「去掉教研室主任的表格配置功能」），
 *                见 `phase243DepartmentNoFormConfig.spec.ts`
 * ```
 *
 * 这一批同时动了后端（`form:manage` 权限码 + 三个端点）与前端（菜单名 / 页签名 / 弹窗 / 按钮），
 * 本文件只守**前端可回归的部分**：命名、按钮显隐判据、API 契约、软删文案。
 * 接口行为由 `scripts/verify_form_config_api.py` 实测（14 项，含 403 / 409 / 400 边界）。
 */
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function source(rel: string): string {
  const fileUrl = new URL(rel, import.meta.url)
  return readFileSync(decodeURIComponent(fileUrl.pathname).replace(/^\/+/, ''), 'utf-8')
}

const MENU = source('./layouts/menuMatrix.ts')
const VIEW = source('./views/ConfigCenterView.vue')
const API = source('./api/forms.ts')

describe('Phase 213 §1 命名：菜单与页签都叫「表格配置」', () => {
  it('只剩学院管理员的侧栏项（教研室 2026-12-01 已撤）', () => {
    const hits = MENU.match(/title: '表格配置', index: '\/config-center'/g) ?? []
    expect(hits).toHaveLength(1)
    expect(MENU).not.toContain('表格库与配置')
  })

  it('页面内页签同步改名（只读目录 → 可配置）', () => {
    expect(VIEW).toContain('label="表格配置"')
    expect(VIEW).not.toContain('label="表格库"')
  })
})

describe('Phase 213 §2 权限边界：只有 form:manage 能改', () => {
  it('判据是 `form:manage`，不是 `form:view`', () => {
    expect(VIEW).toContain("authStore.hasPermission('form:manage')")
  })

  it('新增表格入口挂在 canManageForms 上（教研室管理员看不到）', () => {
    expect(VIEW).toMatch(/v-if="canManageForms"[^>]*@click="openCreateForm"/)
  })

  it('编辑 / 停用 / 启用三颗按钮整组挂在 canManageForms 分支里', () => {
    const block = VIEW.slice(
      VIEW.indexOf('<template v-if="canManageForms">'),
      VIEW.indexOf('</template>', VIEW.indexOf('onActivate(row)')),
    )
    expect(block).toContain('openEditForm(row)')
    expect(block).toContain('onDeactivate(row)')
    expect(block).toContain('onActivate(row)')
  })

  it('主题改为栏目自动带出，界面不再有逐表勾选入口（2026-11-19 用户裁定）', () => {
    // 原判据（`canEditTopics` + `openTopicDialog`）已下线：主题 = 表所在栏目的顶层分类
    expect(VIEW).not.toContain('openTopicDialog')
    // 2026-12-03（Phase 295）：「条目名称/填报类型」的编辑入口合法地用到了
    // `archive_category:update`，所以这条断言改成只钉"没有逐表勾主题"的入口。
    expect(VIEW).not.toContain('编辑主题')
    // 列表里改为显示只读的「主题」列
    expect(VIEW).toContain('label="主题"')
    expect(VIEW).toContain('topicLabelOf(row)')
  })
})

describe('Phase 213 §3 软删：删 = 停用，不是物理删除', () => {
  it('端点是 DELETE，但语义注释写明只置 status=0', () => {
    expect(API).toMatch(/export async function deactivateForm[\s\S]{0,220}http\.delete/)
    expect(API).toContain('停用（软删）')
  })

  it('停用前必须二次确认（列表里误点不会直接消失）', () => {
    expect(VIEW).toContain('ElMessageBox.confirm')
    expect(VIEW).toContain("confirmButtonText: '停用'")
  })

  it('默认只列启用中的表，勾「含已停用」才把软删的拉回来', () => {
    expect(VIEW).toContain('showInactive')
    expect(VIEW).toContain('listForms(showInactive.value ? {} : { status: 1 })')
    expect(VIEW).toContain('含已停用')
  })

  it('停用的行在列表里有「已停用」标记（不是静默隐藏）', () => {
    expect(VIEW).toContain("v-if=\"row.status === 0\"")
    expect(VIEW).toContain('已停用')
  })
})

describe('Phase 213 §4 API 契约', () => {
  it('新增走 POST /archive-forms，编辑走 PUT /archive-forms/{id}', () => {
    expect(API).toMatch(/http\.post<ApiEnvelope<FormDef>>\('\/archive-forms'/)
    expect(API).toMatch(/http\.put<ApiEnvelope<FormDef>>\(`\/archive-forms\/\$\{formId\}`/)
  })

  it('表号作为一串下发（`display_no`），前端不拼 theme_code / theme_seq', () => {
    expect(API).toContain('display_no: string')
    expect(API).not.toContain('theme_code: payload')
  })

  it('编辑弹窗传给后端的是 display_no / name / form_type 三项', () => {
    const block = VIEW.slice(
      VIEW.indexOf('await updateForm(formDialog.id'),
      VIEW.indexOf('})', VIEW.indexOf('await updateForm(formDialog.id')),
    )
    expect(block).toContain('display_no: displayNo')
    expect(block).toContain('name,')
    expect(block).toContain('form_type: formDialog.form_type')
  })
})
