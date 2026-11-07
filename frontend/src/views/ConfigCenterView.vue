<script setup lang="ts">
/**
 * 配置中心（Phase 23 阶段五，整改方案 7.3）。
 * 表格库（85 张表目录 + 主题多对多，阶段六 6.1）/ 学年与周期。
 * 2026-09-30：**「栏目管理」页已删除** —— 栏目（主题）只作为表格库的分类属性，
 * 不再单独维护一棵 85 行的树；下发任务时的绑表选择即完成栏目配置。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  fetchFormDetail,
  fetchFormEmptyPdf,
  listForms,
  replaceFormTopics,
  type FormDef,
  type FormDetail,
  type FormFieldDef,
} from '@/api/forms'
import { fetchCategoryTree, type CategoryNode } from '@/api/business'
import { natCompare, themeNoOf } from '@/utils/naturalSort'
import { useAuthStore } from '@/stores/auth'
import AcademicYearsView from '@/views/AcademicYearsView.vue'
import RolesView from '@/views/RolesView.vue'
import ReviewGrantsView from '@/views/ReviewGrantsView.vue'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
import FormRenderer from '@/components/FormRenderer.vue'

const authStore = useAuthStore()
const route = useRoute()
const canForms = computed(() => authStore.hasPermission('form:view'))
const canRoles = computed(() => authStore.hasPermission('role:view'))
const canGrants = computed(() => authStore.hasPermission('review:grant:view'))
const canEditTopics = computed(() => authStore.hasPermission('archive_category:update'))
const canYears = computed(() => authStore.hasPermission('form:view'))

const FORM_TYPE_LABELS: Record<string, string> = {
  doc: '文字/制度',
  repeating: '重复表',
  rich: '富文本',
  semester_table: '学期业务表',
  matrix: '统计/矩阵',
  composite: '综合表',
}

const FIELD_TYPE_LABELS: Record<string, string> = {
  text: '文本',
  textarea: '多行文本',
  date: '日期',
  number: '数字',
  select: '下拉选择',
  radio: '单选',
  checkbox: '多选',
  attachment: '附件',
  table: '表格',
  matrix: '矩阵',
}

const CONFIG_TABS = new Set(['forms', 'roles', 'grants', 'years'])
function tabFromRoute(): string {
  return typeof route.query.tab === 'string' && CONFIG_TABS.has(route.query.tab)
    ? route.query.tab
    : 'forms'
}

const activeTab = ref(tabFromRoute())
watch(
  () => route.query.tab,
  () => {
    activeTab.value = tabFromRoute()
  },
)
const forms = ref<FormDef[]>([])

const loading = ref(false)
const keyword = ref('')

/**
 * Phase 42：本地过滤 —— 支持 **主题编号 `S1`**、**表格编号 `S1-1`**、表名、旧 `form_no`。
 * （后端关键词只覆盖表号/表名，`display_no` 是新生成的，必须在前端一起匹配。）
 */
const filteredForms = computed<FormDef[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return forms.value
  return forms.value.filter((form) =>
    [form.display_no ?? '', form.theme_code ?? '', form.form_no, form.name]
      .join(' ')
      .toLowerCase()
      .includes(kw),
  )
})

/** 主题展示名：`S1 基本建设`；无主题归属的旧表落到「未归类」。 */
function topicTitleOf(form: FormDef): string {
  if (!form.theme_code) return '未归类'
  const topic = (form.topics ?? [])[0]
  return topic?.name ? `${form.theme_code} ${topic.name}` : form.theme_code
}

/**
 * Phase 42/48：**按主题分组**——一个主题只出现一次，下面挂它所有的表
 * （`theme_code` 由迁移 0038 按一级主题名称回填，同名主题共用编号）。
 * 分组顺序：主题编号数字序（S1 → S2 → … → S10），「未归类」永远最后。
 */
const formGroups = computed(() => {
  const groups = new Map<string, { code: string; title: string; forms: FormDef[] }>()
  for (const form of filteredForms.value) {
    const code = form.theme_code ?? '__unclassified__'
    let group = groups.get(code)
    if (!group) {
      group = { code, title: topicTitleOf(form), forms: [] }
      groups.set(code, group)
    }
    group.forms.push(form)
  }
  return [...groups.values()].sort((a, b) => {
    if (a.code === '__unclassified__') return 1
    if (b.code === '__unclassified__') return -1
    return natCompare(a.code, b.code)
  })
})

/**
 * Phase 48：折叠展开状态 —— **一个主题一个折叠区**，不把所有主题所有表一次铺开。
 * 默认只展开第一个主题；搜索命中时自动展开所有命中的主题。
 */
const expandedGroups = ref<string[]>([])

watch(
  [formGroups, keyword],
  () => {
    const kw = keyword.value.trim()
    if (kw) {
      // 搜索命中：自动展开对应主题，只保留命中主题和命中表格
      expandedGroups.value = formGroups.value.map((g) => g.code)
      return
    }
    const first = formGroups.value[0]?.code
    expandedGroups.value = first ? [first] : []
  },
  { immediate: true },
)

function toggleAllGroups(expand: boolean): void {
  expandedGroups.value = expand ? formGroups.value.map((g) => g.code) : []
}

async function loadForms(): Promise<void> {
  if (!canForms.value) return
  loading.value = true
  try {
    // Phase 42：一次拉全量，**前端本地过滤**才能支持「S1 / S1-1」这类编号搜索
    const rows = await listForms()
    // Phase 48：**自然排序**（主题编号数字序 S1→S2→S10，主题内按 theme_seq 数字序），
    // 杜绝 1、10、2 的字符串序；无主题归属的旧表排最后。
    forms.value = [...rows].sort((a, b) => {
      const ta = themeNoOf(a.theme_code)
      const tb = themeNoOf(b.theme_code)
      if (ta !== tb) return ta - tb
      return (a.theme_seq ?? 0) - (b.theme_seq ?? 0) || natCompare(a.display_no ?? '', b.display_no ?? '')
    })
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载表格库失败')
  } finally {
    loading.value = false
  }
}

const previewVisible = ref(false)
const previewLoading = ref(false)
const previewDetail = ref<FormDetail | null>(null)
const previewForm = ref<FormDef | null>(null)
const previewPdfUrl = ref('')
const previewPdfError = ref('')

/**
 * 结构类型的「人话」（Phase 173）：列表里仍用 `formTypeLabel` 的短标签，
 * 预览弹窗顶部要一句能让老师看懂的说明 —— 这里不出现 `repeating`/`composite` 字面量。
 */
const FORM_TYPE_HINTS: Record<string, string> = {
  doc: '整篇文字，一张空白书写框',
  repeating: '表格，可增删多行',
  semester_table: '学期业务表，每学期一份',
  rich: '固定信息 + 大段文字记录',
  matrix: '统计表格，按行列填数',
  composite: '多个区块组合',
}

function formTypeLabel(value: string): string {
  return FORM_TYPE_LABELS[value] ?? value
}

function formTypeHint(value: string): string {
  return FORM_TYPE_HINTS[value] ?? '其它结构'
}

function fieldTypeLabel(value: string): string {
  return FIELD_TYPE_LABELS[value] ?? value
}

/** 弹窗标题 = 表名（用户在表格库里点的就是这个名字）。 */
const previewTitle = computed(
  () => previewDetail.value?.name || previewForm.value?.name || '表格预览',
)

/** 顶部一行：`表 23 · S4 教学建设 · 固定信息 + 大段文字记录`。 */
const previewSubtitle = computed(() => {
  const detail = previewDetail.value
  if (!detail) return ''
  const topics = (detail.topics ?? []).map((topic) => `${topic.code} ${topic.name}`)
  return [
    `表 ${detail.display_no || detail.form_no}`,
    topics.length ? topics.join('、') : '未关联主题',
    formTypeHint(detail.form_type),
  ].join(' · ')
})

/** 「需要填写的内容」里的填写方式：矩阵要报行列数，其余就是控件类型。 */
function fieldShape(field: FormFieldDef): string {
  if (field.field_type === 'matrix') {
    const options = field.options ?? {}
    const rows = Array.isArray(options.rows) ? options.rows.length : 0
    const columns = Array.isArray(options.columns) ? options.columns.length : 0
    return `矩阵（${rows} 行 × ${columns} 列）`
  }
  return fieldTypeLabel(field.field_type)
}

/** 字段的填写提示（`options.ui_hint`）；这是给填写人看的，不是字段标题。 */
function fieldHint(field: FormFieldDef): string {
  const value = (field.options ?? {}).ui_hint
  return typeof value === 'string' ? value.trim() : ''
}

/** 预览用的空内容：表单渲染器只读展示，不需要任何数据。 */
const PREVIEW_CONTENT = null

function releasePreviewPdf(): void {
  if (previewPdfUrl.value) URL.revokeObjectURL(previewPdfUrl.value)
  previewPdfUrl.value = ''
}

function closePreview(): void {
  releasePreviewPdf()
  previewPdfError.value = ''
  previewDetail.value = null
  previewForm.value = null
}

async function openPreview(row: FormDef): Promise<void> {
  previewVisible.value = true
  previewLoading.value = true
  previewForm.value = row
  previewDetail.value = null
  previewPdfError.value = ''
  releasePreviewPdf()
  try {
    previewDetail.value = await fetchFormDetail(row.id)
    const pdf = await fetchFormEmptyPdf(row.id)
    previewPdfUrl.value = URL.createObjectURL(pdf)
  } catch (err) {
    // 没装 LibreOffice / 后端转换失败时不该给红条：下方还有在线表单结构可看
    previewPdfError.value = err instanceof Error ? err.message : '暂时无法生成空白表 PDF'
  } finally {
    previewLoading.value = false
  }
}

onBeforeUnmount(closePreview)

// ---- 6.1：表 ↔ 主题多对多 ----
const topics = ref<CategoryNode[]>([]) // 顶层主题（栏目树 level==1）
const topicVisible = ref(false)
const topicForm = reactive<{ form: FormDef | null; ids: number[] }>({ form: null, ids: [] })
const topicSaving = ref(false)

async function loadTopics(): Promise<void> {
  if (topics.value.length > 0) return
  try {
    const tree = await fetchCategoryTree()
    topics.value = (tree ?? []).filter((node) => node.level === 1)
  } catch {
    /* 主题列表加载失败不阻塞页面 */
  }
}

function openTopicDialog(row: FormDef): void {
  topicForm.form = row
  topicForm.ids = (row.topics ?? []).map((t) => t.id)
  topicVisible.value = true
  void loadTopics()
}

async function saveTopics(): Promise<void> {
  if (!topicForm.form) return
  topicSaving.value = true
  try {
    const updated = await replaceFormTopics(topicForm.form.id, topicForm.ids)
    topicForm.form.topics = updated
    ElMessage.success('主题已更新')
    topicVisible.value = false
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存主题失败')
  } finally {
    topicSaving.value = false
  }
}

onMounted(() => {
  void loadForms()
  void loadTopics()
})
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <template #header>配置中心</template>
      <el-tabs v-model="activeTab">
        <!-- 2026-09-30：角色权限 / 审核授权 由「组织与权限」迁入配置中心 -->
        <el-tab-pane v-if="canRoles" label="角色权限" name="roles">
          <RolesView />
        </el-tab-pane>
        <el-tab-pane v-if="canGrants" label="审核授权" name="grants">
          <ReviewGrantsView />
        </el-tab-pane>

        <el-tab-pane v-if="canForms" label="表格库" name="forms">
          <div class="forms-toolbar">
            <el-input
              v-model="keyword"
              placeholder="主题编号 S1 / 表号 S1-1 / 表名"
              clearable
              style="width: 260px"
              @keyup.enter="loadForms"
            />
            <el-button type="primary" @click="loadForms">查询</el-button>
            <el-button plain size="small" @click="toggleAllGroups(true)">展开全部</el-button>
            <el-button plain size="small" @click="toggleAllGroups(false)">收起全部</el-button>
            <span class="hint">
              共 {{ forms.length }} 张表 / {{ formGroups.length }} 个主题（一个主题一个折叠区）
            </span>
          </div>
          <!--
            Phase 48：**一个主题一个折叠区**（S1 基本建设 ▼ → S1-1 / S1-2 …），
            不再把所有主题所有表一次铺开；主题只出现在分组标题里，
            表格列只保留 表号 / 表名 / 类型 / 操作（不再每行重复主题）。
          -->
          <el-collapse v-model="expandedGroups" class="form-collapse">
            <el-collapse-item v-for="group in formGroups" :key="group.code" :name="group.code">
              <template #title>
                <span class="form-group-title">
                  {{ group.title }}（{{ group.forms.length }} 张）
                </span>
              </template>
              <el-table v-loading="loading" :data="group.forms" size="small" border>
                <!-- 主编号是后端给的 display_no（S1-1）；旧 form_no 只作内部兼容 -->
                <el-table-column prop="display_no" label="表号" width="110" />
                <el-table-column prop="name" label="表名" min-width="240" show-overflow-tooltip />
                <el-table-column label="类型" width="140">
                  <template #default="{ row }">{{ formTypeLabel(row.form_type) }}</template>
                </el-table-column>
                <el-table-column label="操作" width="140" fixed="right">
                  <template #default="{ row }">
                    <el-button link type="primary" @click="openPreview(row)">预览</el-button>
                    <el-button
                      v-if="canEditTopics"
                      link
                      type="primary"
                      @click="openTopicDialog(row)"
                    >
                      主题
                    </el-button>
                  </template>
                </el-table-column>
              </el-table>
            </el-collapse-item>
          </el-collapse>
          <el-empty v-if="!formGroups.length" description="没有匹配的表格" :image-size="60" />

          <el-dialog
            v-model="previewVisible"
            class="tams-simsun"
            :title="previewTitle"
            width="900px"
            @closed="closePreview"
          >
            <div v-loading="previewLoading" class="preview-body">
              <template v-if="previewDetail">
                <p class="preview-subtitle">{{ previewSubtitle }}</p>

                <div class="preview-section-head">
                  <div class="preview-section-title">空白表样式</div>
                  <span class="preview-paper-badge">A4 纸</span>
                </div>
                <iframe
                  v-if="previewPdfUrl"
                  :src="previewPdfUrl"
                  class="form-preview-frame"
                  title="空白表 PDF 预览"
                />
                <p v-else class="preview-note">
                  {{ previewPdfError ? '暂时无法生成空白表 PDF，下方可查看在线表单结构。' : '暂无空白表 PDF' }}
                </p>

                <div class="preview-section-title">在线表单</div>
                <div class="preview-form">
                  <FormRenderer
                    :fields="previewDetail.fields"
                    :form-type="previewDetail.form_type"
                    :model-value="PREVIEW_CONTENT"
                    :editable="false"
                    preview
                  />
                </div>

                <div class="preview-section-title">需要填写的内容</div>
                <el-table :data="previewDetail.fields" size="small" border max-height="320">
                  <el-table-column type="index" label="序号" width="64" align="center" />
                  <el-table-column
                    prop="label"
                    label="名称"
                    min-width="170"
                    show-overflow-tooltip
                  />
                  <el-table-column label="填写方式" width="150">
                    <template #default="{ row }">{{ fieldShape(row) }}</template>
                  </el-table-column>
                  <el-table-column label="提示" min-width="240">
                    <template #default="{ row }">
                      <span v-if="fieldHint(row)">{{ fieldHint(row) }}</span>
                      <span v-else class="hint">—</span>
                    </template>
                  </el-table-column>
                </el-table>
                <el-empty
                  v-if="previewDetail.fields.length === 0"
                  description="该表暂无字段定义"
                  :image-size="70"
                />
              </template>
            </div>
            <template #footer>
              <el-button @click="previewVisible = false">关闭</el-button>
            </template>
          </el-dialog>

          <AppFormDialog v-model="topicVisible" title="编辑主题" width="420px">
            <p v-if="topicForm.form" class="hint" style="margin-top: 0">
              {{ topicForm.form.form_no }} {{ topicForm.form.name }}
            </p>
            <el-checkbox-group v-model="topicForm.ids">
              <el-checkbox v-for="t in topics" :key="t.id" :value="t.id">
                {{ t.code }} {{ t.name }}
              </el-checkbox>
            </el-checkbox-group>
            <p class="hint">主题为栏目树顶层节点；一张表可归属多个主题。</p>
            <template #footer>
              <el-button @click="topicVisible = false">取消</el-button>
              <el-button type="primary" :loading="topicSaving" @click="saveTopics">保存</el-button>
            </template>
          </AppFormDialog>
        </el-tab-pane>

        <el-tab-pane v-if="canYears" label="学年与周期" name="years">
          <AcademicYearsView />
        </el-tab-pane>
      </el-tabs>
    </el-card>
  </div>
</template>

<style scoped>
.forms-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.hint {
  color: #909399;
  font-size: 12px;
}

.preview-body {
  min-height: 160px;
}

/* 顶部一行：表号 · 主题 · 结构说明（Phase 173 起不再用 el-descriptions 摊技术字段） */
.preview-subtitle {
  margin: 0 0 4px;
  color: #606266;
  font-size: 13px;
}

.preview-note {
  margin: 0;
  padding: 12px 14px;
  border: 1px dashed #dcdfe6;
  border-radius: 4px;
  color: #909399;
  font-size: 13px;
}

.preview-form {
  padding: 12px 14px;
  border: 1px solid #e4e7ed;
  border-radius: 4px;
}

.preview-section-title {
  margin: 14px 0 8px;
  font-weight: 600;
}

.preview-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.preview-section-head .preview-section-title {
  margin-bottom: 8px;
}

.preview-paper-badge {
  margin-bottom: 8px;
  padding: 2px 8px;
  border: 1px solid #c8d6ee;
  border-radius: 999px;
  background: #f3f7ff;
  color: #46689c;
  font-size: 12px;
  line-height: 20px;
}

.form-preview-frame {
  width: 100%;
  height: 520px;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  background: #fff;
}
</style>
