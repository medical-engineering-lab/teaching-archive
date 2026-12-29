/**
 * Phase 281（2026-12-03 用户反馈：「这种为什么加不进去」）：
 *
 * 截图里用户在「新增表格」的**表号**里填了 `S2-3 师资队伍`（把列表里"表号 + 表名"整串粘进来了），
 * 后端 `parse_display_no` 只认 `S9-1` / `T99` 两种纯表号 → 400，前端只看到一句格式提示。
 *
 * 两处改进：
 * 1. 后端报错**回显实际输入**并点明"中文名填到表名"；
 * 2. 前端保存前**自动拆分**粘贴的整串（表号=`S2-3`，表名为空则用后半补）。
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

const SERVICE = source('../../backend/app/services/form_service.py')
const VIEW = source('./views/ConfigCenterView.vue')

describe('Phase 281 表号格式', () => {
  it('后端报错回显输入值，并提示中文名去「表名」', () => {
    expect(SERVICE).toContain('只能填「S9-1」/「14-3」（主题-序号）或「T99」这样的纯表号')
    expect(SERVICE).toContain('中文名请填到「表名」')
    expect(SERVICE).toContain('f"表号「{text}」格式不对')
  })

  it('接受 S9-1 / 14-3 / T99 三种形态（Phase 288 放宽了纯数字主题码）', () => {
    expect(SERVICE).toContain('_THEME_NO_RE = re.compile(r"^([A-Za-z]*\\d+)-(\\d+)$")')
    expect(SERVICE).toContain('_LITERAL_NO_RE = re.compile(r"^([A-Za-z]+\\d+)$")')
  })

  it('前端保存前自动拆分「S2-3 师资队伍」这种整串粘贴', () => {
    // Phase 288 起收敛进 normalizeFormNoAndName()（表号/表名两处都认），断言随之调整
    expect(VIEW).toContain('function normalizeFormNoAndName()')
    expect(VIEW).toContain('formDialog.display_no = inNo[1]')
    expect(VIEW).toContain('if (!formDialog.name.trim()) formDialog.name = inNo[2].trim()')
  })
})
