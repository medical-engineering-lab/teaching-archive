<script setup lang="ts">
/**
 * 档案详情「材料清单」页签（Phase 66 建立，仅维护档案）。
 *
 * **薄外壳**：真正的年度记录逻辑仍在 `ArchiveEntryContent.vue`（详情抽屉与管理端
 * 「年度记录」弹窗共用同一个组件，不复制第二套逻辑）。
 *
 * 本组件只做两件事：
 * 1. 页签标题与说明文案；
 * 2. 把内容区的事件转给外层 —— 当前材料变化（顶部主操作要用）、`edit-content`
 *    （进在线表格改内容，由外层负责路由跳转）、`view-content`（无 PDF 时的只读预览）。
 *
 * Phase 75 §2.3：内层的`go-attachments` / `go-history` 两个行内入口**已下线**
 * （附件 / 历史改由**页签**直达），故本外壳不再转发这两个事件。
 *
 * Phase 73 补丁：新增 `view-content` 透传 —— 材料列表「查看」在**无归档 PDF** 时
 * 走只读内容预览（外层以 `readonly` 打开填报页），与 `edit-content` 同一条路由通道。
 *
 * Phase 75 §2.2：详情顶部主操作改为「提交」（**整档提交**），不再需要本外壳
 * 转发「新增材料」弹窗 —— Phase 74 的 `defineExpose({ openAdd })` 已撤销。
 *
 * 维护档案的**默认页签就是本页签**，因此「打开详情即幂等 `ensure` 补建年度记录」
 * 的 Phase 65 口径**不变**（见 `docs/phase66-...` §4.3）。
 */
import ArchiveEntryContent from '@/components/ArchiveEntryContent.vue'
import type { ArchiveEntrySummary } from '@/utils/archiveActions'

const props = withDefaults(
  defineProps<{
    archiveId: number | null
    /** 外部刷新信号。 */
    refreshToken?: number
    /**
     * Phase 88 §2.4：该档案是否配置在线表格（`ArchiveDetail.has_form`）——
     * 透传给 `ArchiveEntryContent`。
     *
     * ⚠️ **Phase 240 起内层已不消费它**（`+ 新增材料 ▾` 入口下线后不再按它分流文案），
     * 保留透传只为不改调用方形状。下面的默认值陷阱说明仍然成立 —— 别顺手删成 `false`。
     *
     * ⚠️ 显式默认 `undefined`：Vue 的 `Boolean` prop「缺省即 `false`」会把**未传**
     * 当成 `false`（仅附件档案），再透传给内层就会误显示「上传文件」。
     */
    hasForm?: boolean
    /**
     * Phase 91 §2.7：档案类型（`ArchiveDetail.archive_type`）—— 横幅文案按类型分流；
     * 缺省（老调用方未传）回落维护档案原文案（向后兼容）。
     */
    archiveType?: string | null
    /**
     * Phase 105 §三：档案状态（`ArchiveDetail.status`）—— 材料清单要据此决定
     * 「已归档后不再显示未确认」等展示口径（§四.6）。
     */
    archiveStatus?: string | null
    /** Phase 273：档案归属（判断"院系级"，决定要不要显示「汇总」）。 */
    collegeId?: number | null
    departmentId?: number | null
    /**
     * Phase 130 §A5：档案 `review_kind`（`ArchiveDetail.review_kind`）—— 透传给材料清单，
     * 处于 `ARCHIVE_AMEND_DRAFT`（归档后修改中）时顶部提示「本档案有未提交的修改」。
     */
    reviewKind?: string | null
    // ⚠️ Phase 197：材料清单的「文件版本」列 / 弹窗已下线 —— `versions` prop 随之移除，
    // 文件版本对比与逐版本操作改由「历史记录」页签承载（同样吃 `detail.versions`）。
    /** Phase 105 §三：归档后「申请修改」入口（原在归档文件页签）—— 存在才渲染。 */
    canRequestAmend?: boolean
    // ⚠️ Phase 197：`deleteMode` 同理移除（文件版本删除只在历史页签的管理入口出现）。
    /** Phase 105 §三：档案负责人（代传上传时材料归属他）。 */
    responsibleUserId?: number | null
    responsibleName?: string | null
    /**
     * Phase 106 §六.4：管理端口径（抽屉的 `isManagement`）—— 透传给材料行内的「历史」
     * 块，使其与「历史记录」页签**同口径**（管理端不显示 `save`）。
     */
    management?: boolean
    /**
     * Phase 107：**整档提交时未填写的材料 id**（`ArchiveDetail.submit_maintenance_missing_entry_ids`）——
     * 透传给材料清单，只对命中的材料行打「未填写」标记（非空时才生效）。
     */
    missingEntryIds?: number[]
    /**
     * Phase 222：栏目编码 + 有没有 word 空白表模板（`ArchiveDetail.category_code` /
     * `has_template`）—— 透传给材料清单，用它渲染「下载空白表模板」入口。
     */
    categoryCode?: string | null
    hasTemplate?: boolean
    /**
     * Phase 234：**只读查看**（档案中心的分配视图 + 不是本人负责的档案）。
     * 透传给材料清单：保留预览 / 下载 / 下载空白表模板，关掉新增 / 修改 / 删除 / 改名。
     */
    readonly?: boolean
  }>(),
  {
    hasForm: undefined,
    archiveType: null,
    archiveStatus: null,
    reviewKind: null,
    canRequestAmend: false,
    responsibleUserId: null,
    responsibleName: null,
    management: false,
    missingEntryIds: () => [],
    categoryCode: null,
    hasTemplate: false,
    readonly: false,
  },
)

const emit = defineEmits<{
  'entry-change': [summary: ArchiveEntrySummary | null]
  /** Phase 67：进在线表格编辑内容（参数为 `form_instance_id`）。 */
  'edit-content': [formInstanceId: number]
  /** Phase 73 补丁：「查看」无归档 PDF → 只读预览该材料内容（同样传 `form_instance_id`）。 */
  'view-content': [formInstanceId: number]
  /** Phase 92 §7：内层新增材料 / 上传文件成功 → 透传给详情抽屉刷新详情。 */
  changed: []
  /** Phase 105 §三：材料清单头部「申请修改」→ 抽屉开修改申请弹窗。 */
  'request-amend': []
}>()

/**
 * 2026-12-02（Phase 260 用户裁决）：「去掉灰色的解释文字」——
 * 原先这里有一条 `el-alert` 横幅（Phase 91 §2.7 的分流文案），已整体下线。
 *
 * 口径本身没有变，只是不再占版面：
 * - 项目档案：协作人各自确认 → 负责人汇总提交 → 有审核人进审核，无审核人直接归档；
 * - 仅文件项目（`hasForm === false`）：每位成员交一份文件材料，负责人汇总提交；
 * - 维护档案：不走审核，保存即生成内容版本，可随时回退；作废只改状态。
 * 需要时读 `resolvePrimaryAction()` 的能力位与抽屉顶部主操作即可，不靠一句话说明。
 */

</script>

<template>
  <div class="content-tab">
    <ArchiveEntryContent
      :key="archiveId ?? 0"
      :archive-id="archiveId"
      :refresh-token="refreshToken"
      :has-form="hasForm"
      :archive-type="archiveType"
      :archive-status="archiveStatus"
      :college-id="collegeId ?? null"
      :department-id="departmentId ?? null"
      :review-kind="reviewKind"
      :can-request-amend="canRequestAmend"
      :responsible-user-id="responsibleUserId"
      :responsible-name="responsibleName"
      :management="management"
      :missing-entry-ids="missingEntryIds"
      :category-code="categoryCode"
      :has-template="hasTemplate"
      :readonly="readonly"
      @entry-change="emit('entry-change', $event)"
      @edit-content="emit('edit-content', $event)"
      @view-content="emit('view-content', $event)"
      @request-amend="emit('request-amend')"
      @changed="emit('changed')"
    />
  </div>
</template>

<style scoped>
.tip {
  margin-bottom: 12px;
}
</style>
