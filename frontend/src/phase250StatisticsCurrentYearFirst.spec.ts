/**
 * Phase 248 → **Phase 250**：统计分析的档案数默认只看**当期**，历年单独一张卡。
 *
 * ```text
 * Phase 248  用户问「档案总数 163 是不是算错了」——当时的处置是**只补口径说明**
 *            （163 = 历年累计 77+86），数字没动。
 * Phase 250  用户裁决（2026-12-02）：
 *              > 教研室主任看到的应该是当期的教案而不是全部，可以做一个选项查看历年的教案，
 *              > 但是当前只能看本年的档案
 *            于是「档案总数」改成**所选学年**（默认当前学年 = 77），
 *            历年规模挪到最后一张「历年累计」卡 —— 想看往年就切上面的学年下拉。
 * ```
 *
 * 本文件同时守两件事：**默认范围**（当期）与**每张卡的口径说明**（Phase 248 的成果不能丢）。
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

const VIEW = source('./views/StatisticsView.vue')
const CARD_BLOCK = (() => {
  const start = VIEW.indexOf('const metricCards = computed')
  return VIEW.slice(start, VIEW.indexOf('const statusChips', start))
})()

describe('Phase 250 §1 档案总数 = 所选学年（默认当期），历年独立成卡', () => {
  it('「档案总数」取 `year_archives`（所选学年），不再取全量 `total_archives`', () => {
    const start = CARD_BLOCK.indexOf("label: '档案总数'")
    const card = CARD_BLOCK.slice(start, CARD_BLOCK.indexOf('}', start))
    expect(card).toContain('data.year_archives')
    expect(card).not.toContain('data.total_archives')
  })

  it('历年累计仍在，但只是最后一张卡，且写明「含往年留档」', () => {
    expect(CARD_BLOCK).toContain("label: '历年累计'")
    expect(CARD_BLOCK).toContain('data.total_archives')
    expect(CARD_BLOCK).toContain("hint: '含往年留档'")
    // 位置：历年累计必须排在完成率之后（它是"另一个入口"，不是主指标）
    expect(CARD_BLOCK.indexOf("label: '历年累计'")).toBeGreaterThan(
      CARD_BLOCK.indexOf("label: '完成率'"),
    )
  })

  it('「本学年档案」这张重复卡已经删掉（它就是原来的 year_archives）', () => {
    expect(CARD_BLOCK).not.toContain("label: '本学年档案'")
  })
})

describe('Phase 248 §2 每张卡仍然自带口径说明', () => {
  it('学年段按当前选择现算，切学年跟着变', () => {
    expect(VIEW).toContain(
      "const span = year.value ? `${year.value}-${year.value + 1} 学年` : '当前学年'",
    )
    // 档案总数 / 应提交 / 已归档 三张卡用同一个 span
    expect(CARD_BLOCK.match(/hint: span/g)?.length).toBe(3)
    expect(CARD_BLOCK).toContain("hint: '已归档 / 应提交'")
  })

  it('模板里有 `metric-hint`，且不用 ellipsis 截断（卡窄，截了就只剩「含往年…」）', () => {
    expect(VIEW).toContain('<div class="metric-hint">{{ card.hint }}</div>')
    expect(VIEW).toMatch(/\.metric-hint\s*\{[^}]*font-size:\s*12px/)
    expect(VIEW).not.toContain('text-overflow: ellipsis')
    expect(VIEW).toMatch(/\.metric-hint\s*\{[^}]*min-height:\s*32px/)
  })

  it('五张卡都有 hint（少一张就说明有卡还在"裸奔"）', () => {
    expect(CARD_BLOCK.match(/hint:/g)?.length).toBe(5)
  })
})

describe('Phase 250 §3 「查看历年」的入口还在（学年下拉）', () => {
  it('下拉选项来自学年列表，切了就重新拉数', () => {
    expect(VIEW).toContain('v-model="year"')
    expect(VIEW).toContain('@change="load()"')
    expect(VIEW).toContain('v-for="option in yearOptions"')
    // 请求把 year 透给后端；后端 `year=None` 时才回落当前学年
    expect(VIEW).toContain('fetchStatisticsOverview(year.value ?? undefined)')
  })
})
