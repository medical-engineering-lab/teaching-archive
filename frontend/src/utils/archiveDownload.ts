/**
 * Phase 168：**整档下载**的前端唯一入口（管理端档案中心卡片 / 教师端「已归档」卡片共用）。
 *
 * ```text
 * downloadArchiveBundle(id, archiveNo)  →  取 blob + 后端 Content-Disposition 文件名
 * saveBlob(blob, fileName)              →  落盘
 * notifyError(后端原文)                  →  失败上屏（Phase 167 已解包 Blob 错误）
 * ```
 *
 * 为什么单独抽出来：同一个动作此前在 `ArchivesView.onDownload` 里有一份、
 * 教师端需要再抄一份 —— 两份必然漂移（文件名兜底、错误文案、`archiveNo` 传参各写各的）。
 *
 * **不传 `download_blocked_reason` 的判断**：按钮置灰由后端能力位 `can_download` 决定，
 * 本函数只管「点得动之后的执行」；后端仍会终判 403，错误按原文上屏。
 */
import { downloadArchiveBundle } from '@/api/archives'
import { saveBlob } from '@/utils/download'
import { notifyError } from '@/utils/notify'

/**
 * 下载整档 ZIP 并落盘。
 *
 * @param archiveId 档案 id
 * @param archiveNo 档案编号（仅用于**兜底文件名**：后端 `Content-Disposition` 缺失时
 *                 用它拼 `{archiveNo}.zip`，不传则 `archive-{id}.zip`）
 * @returns 是否成功（失败已 `notifyError` 上屏，调用方不必再提示）
 */
export async function downloadArchiveBundleToFile(
  archiveId: number,
  archiveNo?: string | null,
): Promise<boolean> {
  try {
    const { blob, fileName } = await downloadArchiveBundle(
      archiveId,
      archiveNo ? String(archiveNo) : undefined,
    )
    saveBlob(blob, fileName)
    return true
  } catch (err) {
    // Phase 167 §7：API 层已 `silent` + 解包 → 这里拿到的是后端业务文案
    notifyError(err instanceof Error ? err.message : '下载失败')
    return false
  }
}
