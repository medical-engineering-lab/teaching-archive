<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  listAcademicYears,
  createAcademicYear,
  updateAcademicYear,
  setCurrentYear,
  deleteAcademicYear,
  type AcademicYear,
} from '@/api/admin'
import { useAuthStore } from '@/stores/auth'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'
import { usePagedRows } from '@/composables/usePagedRows'
import { filterRowsByKeyword, useClientTableSort } from '@/composables/useTableSort'
import TablePager from '@/components/TablePager.vue'

const authStore = useAuthStore()
const years = ref<AcademicYear[]>([])
/** Phase 348：全量排序 + 关键字筛选后再分页切片。 */
const yearKeyword = ref('')
const { onSortChange: onYearSortChange, sortedRows: sortedYears } =
  useClientTableSort<AcademicYear>(years)
const filteredYears = computed(() =>
  filterRowsByKeyword(sortedYears.value, yearKeyword.value, ['label', 'start_date', 'end_date']),
)
const { page: yearsPage, pageRows: yearPageRows } = usePagedRows(() => filteredYears.value)
const loading = ref(false)
const dialogVisible = ref(false)
const editingYear = ref<number | null>(null)
const saving = ref(false)

const canEdit = computed(() => authStore.hasPermission('system:config'))

interface TermRow {
  term: 1 | 2
  label: string
  start_date: string
  end_date: string
  deadline: string | null
  is_current: boolean
}

const form = reactive({
  start_year: 2026,
  label: '',
  start_date: '',
  end_date: '',
  term1_start_date: '',
  term1_end_date: '',
  term1_deadline: '',
  term2_start_date: '',
  term2_end_date: '',
  term2_deadline: '',
  current_term: 0,
})

function termRows(row: AcademicYear): TermRow[] {
  return [
    {
      term: 1,
      label: '第一学期',
      start_date: row.term1_start_date,
      end_date: row.term1_end_date,
      deadline: row.term1_deadline,
      is_current: row.current_term === 1,
    },
    {
      term: 2,
      label: '第二学期',
      start_date: row.term2_start_date,
      end_date: row.term2_end_date,
      deadline: row.term2_deadline,
      is_current: row.current_term === 2,
    },
  ]
}

function currentTermLabel(row: AcademicYear): string {
  if (row.current_term === 1) return '第一学期'
  if (row.current_term === 2) return '第二学期'
  return '未指定'
}

async function load(): Promise<void> {
  loading.value = true
  try {
    years.value = await listAcademicYears()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载学年与学期失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)

function openCreate(): void {
  const now = new Date().getFullYear()
  const year = new Date().getMonth() + 1 >= 9 ? now : now - 1
  editingYear.value = null
  form.start_year = year
  form.label = `${year}-${year + 1}`
  form.start_date = `${year}-09-01`
  form.end_date = `${year + 1}-08-31`
  form.term1_start_date = form.start_date
  form.term1_end_date = `${year + 1}-01-31`
  form.term1_deadline = form.term1_end_date
  form.term2_start_date = `${year + 1}-02-01`
  form.term2_end_date = form.end_date
  form.term2_deadline = form.end_date
  form.current_term = 0
  dialogVisible.value = true
}

function openEdit(row: AcademicYear): void {
  editingYear.value = row.start_year
  form.start_year = row.start_year
  form.label = row.label
  form.start_date = row.start_date
  form.end_date = row.end_date
  form.term1_start_date = row.term1_start_date
  form.term1_end_date = row.term1_end_date
  form.term1_deadline = row.term1_deadline ?? ''
  form.term2_start_date = row.term2_start_date
  form.term2_end_date = row.term2_end_date
  form.term2_deadline = row.term2_deadline ?? ''
  form.current_term = row.current_term
  dialogVisible.value = true
}

function payload() {
  return {
    label: form.label || null,
    start_date: form.start_date || null,
    end_date: form.end_date || null,
    term1_start_date: form.term1_start_date || null,
    term1_end_date: form.term1_end_date || null,
    term1_deadline: form.term1_deadline || null,
    term2_start_date: form.term2_start_date || null,
    term2_end_date: form.term2_end_date || null,
    term2_deadline: form.term2_deadline || null,
    current_term: form.current_term,
  }
}

async function submit(): Promise<void> {
  if (!form.start_year) {
    ElMessage.warning('请填写学年起始年')
    return
  }
  saving.value = true
  try {
    if (editingYear.value) {
      await updateAcademicYear(editingYear.value, payload())
      ElMessage.success('学年与学期已更新')
    } else {
      await createAcademicYear({ start_year: form.start_year, ...payload() })
      ElMessage.success('学年与学期已创建')
    }
    dialogVisible.value = false
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function onSetCurrentYear(row: AcademicYear): Promise<void> {
  await setCurrentYear(row.start_year)
  ElMessage.success('已设为当前学年')
  await load()
}

async function onSetCurrentTerm(row: AcademicYear, term: 1 | 2): Promise<void> {
  if (!canEdit.value) return
  await updateAcademicYear(row.start_year, { current_term: term })
  ElMessage.success(`已设为当前${term === 1 ? '第一学期' : '第二学期'}`)
  await load()
}

async function onDelete(row: AcademicYear): Promise<void> {
  await ElMessageBox.confirm(`确认删除学年 ${row.label}？有引用时会被拒绝。`, '提示', {
    type: 'warning',
  })
  try {
    await deleteAcademicYear(row.start_year)
    ElMessage.success('已删除')
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '删除失败')
  }
}
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <template #header>
        <div class="header-row">
          <div>
            <span class="title">学年与学期管理</span>
            <span class="hint">展开学年可查看、设置第一/第二学期</span>
          </div>
          <div class="header-actions">
            <el-input
              v-model="yearKeyword"
              clearable
              size="small"
              placeholder="搜索学年 / 日期"
              style="width: 200px"
            />
            <el-button v-if="canEdit" type="primary" @click="openCreate">新增学年</el-button>
          </div>
        </div>
      </template>

      <el-table
        v-loading="loading"
        :data="yearPageRows"
        row-key="start_year"
        border
        size="small"
        @sort-change="onYearSortChange"
      >
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="term-panel">
              <el-table :data="termRows(row)" border size="small">
                <el-table-column prop="label" label="学期" width="120" />
                <el-table-column prop="start_date" label="开始" width="130" />
                <el-table-column prop="end_date" label="结束" width="130" />
                <el-table-column prop="deadline" label="截止" width="130">
                  <template #default="{ row: term }">{{ term.deadline || '-' }}</template>
                </el-table-column>
                <el-table-column label="当前学期" width="110">
                  <template #default="{ row: term }">
                    <el-tag v-if="term.is_current" size="small" type="success">当前</el-tag>
                    <span v-else>-</span>
                  </template>
                </el-table-column>
                <el-table-column v-if="canEdit" label="操作" width="140">
                  <template #default="{ row: term }">
                    <el-button
                      v-if="!term.is_current"
                      link
                      type="primary"
                      @click="onSetCurrentTerm(row, term.term)"
                    >
                      设为当前学期
                    </el-button>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="label" label="学年" width="140" sortable="custom" />
        <el-table-column prop="start_date" label="学年开始" width="120" sortable="custom" />
        <el-table-column prop="end_date" label="学年结束" width="120" sortable="custom" />
        <el-table-column label="当前学年" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.is_current" size="small" type="success">当前</el-tag>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label="当前学期" width="120">
          <template #default="{ row }">{{ currentTermLabel(row) }}</template>
        </el-table-column>
        <el-table-column v-if="canEdit" label="操作" width="260">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="!row.is_current" link type="primary" @click="onSetCurrentYear(row)">
              设为当前学年
            </el-button>
            <el-button link type="danger" @click="onDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <TablePager v-model:page="yearsPage" :total="filteredYears.length" />
    </el-card>

    <AppFormDialog
      v-model="dialogVisible"
      :title="editingYear ? '编辑学年与学期' : '新增学年与学期'"
      width="780px"
    >
      <el-form label-width="100px">
        <el-divider content-position="left">学年信息</el-divider>
        <el-row :gutter="12">
          <el-col :span="10">
            <el-form-item label="起始年">
              <el-input-number
                v-model="form.start_year"
                :min="2000"
                :max="2100"
                :disabled="!!editingYear"
              />
            </el-form-item>
          </el-col>
          <el-col :span="14">
            <el-form-item label="显示名称">
              <el-input v-model="form.label" placeholder="如：2026-2027" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="学年开始">
              <el-date-picker v-model="form.start_date" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="学年结束">
              <el-date-picker v-model="form.end_date" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider content-position="left">第一学期</el-divider>
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="开始">
              <el-date-picker v-model="form.term1_start_date" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="结束">
              <el-date-picker v-model="form.term1_end_date" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="截止">
              <el-date-picker v-model="form.term1_deadline" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider content-position="left">第二学期</el-divider>
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="开始">
              <el-date-picker v-model="form.term2_start_date" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="结束">
              <el-date-picker v-model="form.term2_end_date" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="截止">
              <el-date-picker v-model="form.term2_deadline" type="date" value-format="YYYY-MM-DD" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item label="当前学期">
          <el-radio-group v-model="form.current_term">
            <el-radio :value="0">未指定</el-radio>
            <el-radio :value="1">第一学期</el-radio>
            <el-radio :value="2">第二学期</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </AppFormDialog>
  </div>
</template>

<style scoped>
.header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.title {
  font-weight: 600;
}

.hint {
  margin-left: 10px;
  color: #909399;
  font-size: 12px;
}

.term-panel {
  padding: 8px 18px 12px 48px;
  background: #fafcff;
}
</style>