/**
 * 档案详情 → 在线表格的跳转（Phase 67）。
 *
 * 「编辑内容 / 继续填写」（维护档案年度记录）与「编辑表格」（项目档案原表）都要
 * 打开 `FormFillView`。维护档案这条路的调用方是档案详情抽屉 `ArchiveDetailDrawer`
 * （经「材料清单」页签 `ArchiveContentTab`）—— 抽在这里**避免第二套跳转逻辑**
 * （口径见 `docs/phase67-archive-detail-ia-v2.md` §7 差异表第 3 条）。
 *
 * Phase 73 补丁 2（2026-10-07）：原并列调用方「年度记录」弹窗 `ArchiveEntryPanel`
 * 已下线（教师端列表改为直接开详情抽屉），本函数只剩详情这一条链路。
 */
import type { NavigationFailure, Router } from 'vue-router'
import { openArchiveFormInstance } from '@/api/archives'
import type { ArchiveTabKey } from '@/utils/archiveActions'

/** 只用到 `push`，便于单测传轻量桩。 */
type RouterLike = Pick<Router, 'push'>

/**
 * 打开某个年度记录的在线表格。
 *
 * 后端 `GET /archives/{id}/form-instance` 负责解析 / 校验实例（传 `formInstanceId`
 * 打开指定那张表），前端只负责跳转；失败时抛错，由调用方提示。
 *
 * Phase 73 补丁：`readonly` 为真时带上 `review=1` —— 填报页据此进入**只读预览**
 * （`FormFillView` 早已支持该 query：加载后强制 `editable=false`）。
 * 用于材料列表的「查看」在**无归档 PDF** 时预览当前内容，而不是置灰报错。
 */
export async function openArchiveEntryForm(
  router: RouterLike,
  options: {
    archiveId: number
    formInstanceId?: number | null
    readonly?: boolean
    returnTab?: ArchiveTabKey
    /** 保存/删除后回到哪个页面（默认档案中心；项目中心传 /task-center?tab=my-maintenance）。 */
    returnPath?: string
  },
): Promise<NavigationFailure | void | undefined> {
  const instance = await openArchiveFormInstance(
    options.archiveId,
    options.formInstanceId ?? null,
  )
  const instanceId = (instance as { id?: number }).id
  return router.push({
    path: `/forms/instances/${instanceId}`,
    query: {
      archive_id: String(options.archiveId),
      ...(options.returnTab ? { return_tab: options.returnTab } : {}),
      ...(options.returnPath ? { return_path: options.returnPath } : {}),
      ...(options.readonly ? { review: '1' } : {}),
    },
  })
}
