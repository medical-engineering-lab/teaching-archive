/**
 * 「教研室模版」的栏目筛选规则（Phase 341，2026-12-05 用户口径）。
 *
 * ```text
 * 用户原话：
 *   新增一个教研室模版按钮，功能是分配除去 47，55,56,57,68,20,21,60,61,63
 *   之后的所有表格，实现快速分配
 * ```
 *
 * 被排除的都是**院系通用、不由教研室承担**的表：实验（实习）与实习基地、学生奖励 / 处分、
 * 教学投入 / 教学设备 / 实验室、毕业生反馈。剩下的 84 项才是教研室这一层的教学运行档案。
 *
 * 为什么单独抽成一个纯函数文件：规则要能被单测直接钉住（表号解析、子号归属、空 code 的兜底），
 * 写在 `.vue` 里只能做源码字符串断言 —— 那种测试改个变量名就假绿。
 */

/**
 * 模版排除的表号**主号**。
 *
 * ⚠️ 用主号而不是完整 code：`T21-1 实验（实习）项目`、`T21-2 大学生创新基地科研项目`
 * 同属 21 号表，用户说的「21」要连它们一起排除。
 */
export const ROOM_TEMPLATE_EXCLUDED_TABLES: readonly number[] = [
  47, 55, 56, 57, 68, 20, 21, 60, 61, 63,
]

/**
 * 从栏目 code 里取**表号主号**：`T21-2` → `21`、`T47` → `47`、`T01` → `1`。
 *
 * 非 `Txx` 形态（空值、自定义栏目编码）返回 `null` —— 调用方据此**不排除**。
 */
export function tableNoOfCategory(code: string | null | undefined): number | null {
  const matched = /^T(\d+)(?:-\d+)?$/i.exec((code ?? '').trim())
  return matched ? Number(matched[1]) : null
}

/** 该栏目是否属于模版范围（表号不在排除清单里，或根本没有表号）。 */
export function inRoomTemplate(code: string | null | undefined): boolean {
  const tableNo = tableNoOfCategory(code)
  return tableNo === null || !ROOM_TEMPLATE_EXCLUDED_TABLES.includes(tableNo)
}

/**
 * 从栏目清单里筛出「教研室模版」该勾选的那些。
 *
 * 保持入参顺序（下拉框顺序 = 后端下发顺序），不排序、不去重。
 */
export function filterRoomTemplateCategories<T extends { code: string | null }>(
  categories: readonly T[],
): T[] {
  return categories.filter((category) => inRoomTemplate(category.code))
}
