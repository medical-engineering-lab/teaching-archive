/**
 * Phase 158：「新增」小圆点（`docs/phase158-new-dot.md`）。
 *
 * ```text
 * 口径（用户裁决，推翻了 Phase 157 的数字红点）：
 *   亮 = 自上次查看**之后**出现了新的档案 / 新进入待配置的项目
 *   灭 = 进入该页签（并入已看）；之后再出现新的 → 再亮
 *   形态 = 只有 `el-badge is-dot` 小圆点，**全站不再出现任何数字**
 * ```
 *
 * 这一组是**契约型**用例：存储层做真单测（真 localStorage），组件层做源码契约断言
 * （不 mount 整页 —— `TaskCenterView` 依赖 SSE / 路由 / 多个大面板，挂起来成本远大于收益）。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import {
  absorbSeen,
  hasNewArchive,
  hasNewIds,
  markSeen,
  maxArchiveIdOf,
  readSeen,
  resetSeenForUser,
} from '@/utils/newBadge'

const SRC = (rel: string) => readFileSync(resolve(process.cwd(), 'src', rel), 'utf-8')

const UID = 1001

beforeEach(() => {
  window.localStorage.clear()
})

/* ------------------------------------------------ 存储层：首次不亮 / 新增亮 / 只进不退 */

describe('newBadge：新增档案（maxArchiveId 判定）', () => {
  it('没有记录 = 首次打开 → 不亮', () => {
    expect(readSeen(UID, 'teacher-pending')).toBeNull()
    expect(hasNewArchive(UID, 'teacher-pending', 99)).toBe(false)
  })

  it('写过基线后再来更大的 archive_id → 亮', () => {
    markSeen(UID, 'teacher-pending', [1, 2, 3])
    expect(hasNewArchive(UID, 'teacher-pending', 3)).toBe(false)
    expect(hasNewArchive(UID, 'teacher-pending', 4)).toBe(true)
  })

  it('写入已看后立即灭（下一次比较不再算新增）', () => {
    markSeen(UID, 'teacher-pending', [1, 2, 3])
    expect(hasNewArchive(UID, 'teacher-pending', 4)).toBe(true)
    markSeen(UID, 'teacher-pending', [1, 2, 3, 4])
    expect(hasNewArchive(UID, 'teacher-pending', 4)).toBe(false)
  })

  it('maxArchiveId 只进不退：列表变短不会抹掉更早看过的大 id', () => {
    markSeen(UID, 'review', [10, 20, 30])
    markSeen(UID, 'review', [1]) // 筛选 / 分页后只剩一条
    expect(readSeen(UID, 'review')?.maxArchiveId).toBe(30)
    expect(hasNewArchive(UID, 'review', 20)).toBe(false)
    expect(hasNewArchive(UID, 'review', 31)).toBe(true)
  })

  it('null / undefined（孤儿维护项还没生成档案）不参与判定', () => {
    markSeen(UID, 'my-maintenance', [7, null, undefined])
    expect(readSeen(UID, 'my-maintenance')?.maxArchiveId).toBe(7)
    expect(maxArchiveIdOf([null, undefined, 5])).toBe(5)
  })

  it('全空列表 → maxArchiveIdOf = -1（不是 0，archive_id 理论上可能为 0）', () => {
    expect(maxArchiveIdOf([])).toBe(-1)
    expect(maxArchiveIdOf([null, undefined])).toBe(-1)
  })

  it('archive_id = 0 能正常工作（基线 -1 → 0 算新增）', () => {
    markSeen(UID, 'review', [])
    expect(hasNewArchive(UID, 'review', 0)).toBe(true)
    markSeen(UID, 'review', [0])
    expect(hasNewArchive(UID, 'review', 0)).toBe(false)
  })
})

describe('newBadge：新进入待配置（seenIds 集合差集）', () => {
  it('新集合里出现没记录过的 id → 亮（哪怕 id 比基线更小）', () => {
    markSeen(UID, 'project-college', [30], { mergeIds: true })
    // 项目 30 早就存在、后来才变成 pending_config —— 只看 maxArchiveId 会漏
    expect(hasNewIds(UID, 'project-college', [30, 12])).toBe(true)
  })

  it('集合全部看过 → 不亮', () => {
    markSeen(UID, 'project-college', [30, 12], { mergeIds: true })
    expect(hasNewIds(UID, 'project-college', [12, 30])).toBe(false)
    expect(hasNewIds(UID, 'project-college', [])).toBe(false)
  })

  it('看过之后又退回待配置 → 仍是「看过」，不亮', () => {
    markSeen(UID, 'project-college', [30], { mergeIds: true })
    markSeen(UID, 'project-college', [], { mergeIds: true }) // 配置完成，集合空了
    markSeen(UID, 'project-college', [30], { mergeIds: true }) // 又被退回
    expect(hasNewIds(UID, 'project-college', [30])).toBe(false)
  })

  it('mergeIds=false 不累积 seenIds（只更新 maxArchiveId）', () => {
    markSeen(UID, 'review', [5])
    const state = readSeen(UID, 'review')
    expect(state?.seenIds).toEqual([])
    expect(state?.maxArchiveId).toBe(5)
  })

  it('seenIds 写入时去重 + 升序（便于排查）', () => {
    markSeen(UID, 'project-college', [9, 3, 9, 1], { mergeIds: true })
    markSeen(UID, 'project-college', [3, 7], { mergeIds: true })
    expect(readSeen(UID, 'project-college')?.seenIds).toEqual([1, 3, 7, 9])
  })
})

describe('newBadge：隔离与降级', () => {
  it('按 userId 隔离（换账号不会串数据）', () => {
    markSeen(UID, 'review', [10])
    expect(hasNewArchive(UID, 'review', 11)).toBe(true)
    // 另一个用户没有记录 → 首次打开 → 不亮，且不会读到别人的基线
    expect(readSeen(2002, 'review')).toBeNull()
    expect(hasNewArchive(2002, 'review', 11)).toBe(false)
  })

  it('按 key 隔离（同一用户的「待我审核」与「我维护的档案」互不影响）', () => {
    markSeen(UID, 'review', [10])
    expect(hasNewArchive(UID, 'my-maintenance', 10)).toBe(false)
  })

  it('userId 缺失 → 不存储、一律按首次处理（不亮）', () => {
    markSeen(null, 'review', [10])
    markSeen(undefined, 'review', [10])
    expect(readSeen(null, 'review')).toBeNull()
    expect(readSeen(undefined, 'review')).toBeNull()
    expect(hasNewArchive(undefined, 'review', 999)).toBe(false)
  })

  it('记录损坏（手改 / 老格式）→ 按首次处理，不抛错', () => {
    window.localStorage.setItem(`p158:seen:${UID}:review`, '{not json')
    expect(readSeen(UID, 'review')).toBeNull()
    expect(hasNewArchive(UID, 'review', 99)).toBe(false)
  })

  it('localStorage 不可用 → 静默失败，不抛错也不亮', () => {
    const original = Object.getOwnPropertyDescriptor(window, 'localStorage')
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      get() {
        throw new Error('denied')
      },
    })
    try {
      expect(() => markSeen(UID, 'review', [1])).not.toThrow()
      expect(readSeen(UID, 'review')).toBeNull()
      expect(hasNewArchive(UID, 'review', 2)).toBe(false)
    } finally {
      if (original) Object.defineProperty(window, 'localStorage', original)
    }
  })

  it('absorbSeen 与 markSeen 等价（「这是在看，不是新东西」的语义别名）', () => {
    absorbSeen(UID, 'maintenance-config', [4, 5])
    expect(readSeen(UID, 'maintenance-config')?.maxArchiveId).toBe(5)
  })

  it('resetSeenForUser 只清自己那几个键', () => {
    markSeen(UID, 'review', [1])
    markSeen(UID, 'my-maintenance', [2])
    markSeen(2002, 'review', [9])
    resetSeenForUser(UID)
    expect(readSeen(UID, 'review')).toBeNull()
    expect(readSeen(UID, 'my-maintenance')).toBeNull()
    expect(readSeen(2002, 'review')?.maxArchiveId).toBe(9)
  })
})

/* ------------------------------------------------------ 形态：只有小圆点、没有数字 */

describe('TabDot：全站唯一的小圆点', () => {
  const TAB_DOT = SRC('components/TabDot.vue')

  it('用 is-dot 且 badge 上**不传 value**（数字模式才会渲染 .el-badge__content 文本）', () => {
    expect(TAB_DOT).toContain('<el-badge v-if="show" is-dot')
    // 只看真正的那个 badge 标签；注释里有一个 `<el-badge :value="n">` 的反例说明
    const badgeTag = TAB_DOT.match(/<el-badge v-if="show"[^>]*>/)?.[0] ?? ''
    expect(badgeTag).not.toBe('')
    expect(badgeTag).not.toContain(':value')
    expect(badgeTag).not.toContain(':max')
  })

  it('用 v-if 控制渲染，而不是 :hidden（后者会留下空 badge 节点）', () => {
    const badgeTag = TAB_DOT.match(/<el-badge v-if="show"[^>]*>/)?.[0] ?? ''
    expect(badgeTag).not.toContain(':hidden')
  })
})

describe('全站页签不再有数字 badge', () => {
  const FILES = [
    'components/TeacherArchiveTabs.vue',
    'views/TaskCenterView.vue',
    'components/ProjectArchiveBoard.vue',
    'components/CollegeProjectPanel.vue',
    'components/MyMaintenancePanel.vue',
    'components/MaintenanceConfigPanel.vue',
  ] as const

  it('这些文件里没有任何 `<el-badge` 带数字（唯一 badge 在 TabDot.vue）', () => {
    for (const rel of FILES) {
      const source = SRC(rel)
      expect(source, `${rel} 又出现了数字 badge`).not.toMatch(/<el-badge[^>]*\s:value=/)
    }
  })

  it('「我发布的项目档案」**不挂**任何红点（子页签上只有裸文本）', () => {
    const board = SRC('components/ProjectArchiveBoard.vue')
    // 左选项就是裸的 el-radio-button，里面没有 TabDot
    expect(board).toContain('<el-radio-button value="mine">我发布的项目档案</el-radio-button>')
    // 右选项才挂 TabDot（学院的项目档案）
    expect(board).toMatch(
      /<el-radio-button value="college">[\s\S]*?学院的项目档案[\s\S]*?<TabDot[\s\S]*?<\/el-radio-button>/,
    )
  })
})

/* ------------------------------------------------------------ 判定位置与数据来源 */

describe('红点账本归 TaskCenterView（子组件只报数）', () => {
  const TASK_CENTER = SRC('views/TaskCenterView.vue')
  const BOARD = SRC('components/ProjectArchiveBoard.vue')

  it('任务中心用 6 个 key，**不含** project-mine', () => {
    for (const key of [
      'project-main',
      'project-college',
      'college-progress',
      'my-maintenance',
      'maintenance-config',
      'review',
    ]) {
      expect(TASK_CENTER, `缺少 ${key}`).toContain(`'${key}'`)
    }
    // `teacher-pending` 只属于教师端（TeacherArchiveTabs 自己记账），任务中心不出现
    expect(TASK_CENTER).not.toContain("'teacher-pending'")
    // Phase 244：教师端页签合并成「我的档案」，没有页签可点灯 → 这个 key 与红点账本一起下线
    expect(SRC('components/TeacherArchiveTabs.vue')).not.toContain("'teacher-pending'")
    expect(TASK_CENTER).not.toContain('project-mine')
    expect(BOARD).not.toContain('project-mine')
    expect(SRC('utils/newBadge.ts')).not.toContain("'project-mine'")
  })

  it('四个面板都通过 dot-state 上报，不自己点灯', () => {
    expect(BOARD).toContain("emit('dot-state'")
    expect(SRC('components/CollegeProjectPanel.vue')).toContain("emit('dot-state'")
    expect(SRC('components/MyMaintenancePanel.vue')).toContain("emit('dot-state'")
    expect(SRC('components/MaintenanceConfigPanel.vue')).toContain("emit('dot-state'")
    // 父级接住这四个事件
    expect(TASK_CENTER).toContain('@dot-state="onBoardDotState"')
    expect(TASK_CENTER).toContain('@dot-state="onCollegeDotState"')
    expect(TASK_CENTER).toContain('@dot-state="onMyMaintenanceDotState"')
    expect(TASK_CENTER).toContain('@dot-state="onConfigDotState"')
  })

  it('子面板只在**数据到位后**才上报（loading 中先 return）', () => {
    expect(BOARD).toContain('if (loadingMine.value || loadingCollege.value) return')
  })

  it('「学院的项目档案」按 pending_config **集合**判，而不是 archive_id 最大值', () => {
    // Phase 172 起判据收进 projectNeedsConfig（config_status 优先，缺失才回落 project_status），
    // Phase 180 修正这条陈旧断言（原先钉的是已被替换的字面量，自 f5ea275 起就是红的）。
    expect(BOARD).toContain('projectNeedsConfig(row)')
    expect(BOARD).toContain('hasNewIds(')
  })

  it('切页签统一走 onTabChange → refreshDots（进入即灭）', () => {
    expect(TASK_CENTER).toContain('@tab-change="onTabChange"')
    // Phase 161：`onTabChange` 不再自己调 `refreshDots`，而是统一交 `refreshTab`；
    // 口径不变 —— 点击后必须走到一次 `refreshDots()`（且**在拉数据之前**）。
    expect(TASK_CENTER).toMatch(/function onTabChange\([^)]*\): void \{[\s\S]{0,600}?refreshTab\(next\)/)
    expect(TASK_CENTER).toMatch(
      /function refreshTab\([^)]*\)[\s\S]{0,400}?refreshDots\(\)[\s\S]{0,200}?ensureFresh\(\)/,
    )
  })
})

/* --------------------------------------------------------- 通知：教师抽屉已删除 */

describe('通知统一：教师不再走抽屉 / 不被重定向', () => {
  const ROUTER = SRC('router/index.ts')
  const BELL = SRC('components/NotificationBell.vue')

  it('路由里不再把教师的 /notifications 重定向回 /dashboard', () => {
    expect(ROUTER).not.toMatch(/to\.path === '\/notifications'[\s\S]{0,120}TEACHER/)
  })

  it('铃铛里没有抽屉（无 el-drawer / centerVisible）', () => {
    expect(BELL).not.toContain('el-drawer')
    expect(BELL).not.toContain('centerVisible')
  })

  it('「查看全部」对所有角色都跳同一个通知页', () => {
    expect(BELL).toMatch(/function gotoCenter\(\): void \{[\s\S]*?router\.push\('\/notifications'\)/)
    expect(BELL).not.toContain("roles.includes('TEACHER')")
  })

  it('铃铛红点仍是未读数（与档案新增小圆点是两套口径）', () => {
    expect(BELL).toContain('fetchUnreadCount')
    expect(BELL).toContain(':hidden="!hasUnread"')
  })
})
