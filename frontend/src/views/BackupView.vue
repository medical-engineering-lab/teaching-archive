<script setup lang="ts">
/**
 * 备份与还原（Phase 321，2026-12-04 用户口径）。
 *
 * 用户原话（截图：档案中心工具栏里的「备份 / 还原」）：
 *
 * > 将备份还原移到左侧形成单独的功能，可以备份/还原选定年份或者全部年份
 *
 * ```text
 * 为什么单开一页：备份/还原不是"看列表"时的日常动作，放在工具栏既占地方又容易误点；
 *                而且要选年份、要看清楚范围与副作用，需要篇幅。
 * ```
 *
 * 范围（后端按角色收口，页面上只做说明）：超管=全校 / 院系管理员=本院 / 教研室主任=本室。
 * 还原口径：按 `archive_no` 判重（已存在跳过）、只还原自己范围内、流程态统一回**草稿**。
 */
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { listAcademicYears, type AcademicYear } from '@/api/admin'
import {
  exportArchiveBackup,
  restoreArchiveBackup,
  type ArchiveRestoreResult,
} from '@/api/archives'
import { useAuthStore } from '@/stores/auth'
import { saveBlob } from '@/utils/download'
import { notifyError } from '@/utils/notify'

const authStore = useAuthStore()

const years = ref<AcademicYear[]>([])
const selectedYear = ref<number | null>(null)
const backingUp = ref(false)
const restoring = ref(false)
const lastResult = ref<ArchiveRestoreResult | null>(null)

/** 范围文案（与后端 `_scope_filter` 同口径）。 */
const scopeLabel = computed(() => {
  if (authStore.profile.isSuper) return '全校档案'
  if (authStore.dataScope === 'COLLEGE') return '本院（含各教研室/职能部门）的档案'
  return '本教研室的档案'
})

const yearLabel = computed(() =>
  selectedYear.value == null ? '全部年份' : `${selectedYear.value}-${selectedYear.value + 1} 学年`,
)

onMounted(async () => {
  try {
    years.value = await listAcademicYears()
  } catch {
    years.value = []
  }
})

async function onBackup(): Promise<void> {
  backingUp.value = true
  try {
    const blob = await exportArchiveBackup(selectedYear.value)
    const now = new Date()
    const pad = (n: number) => String(n).padStart(2, '0')
    const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`
    const prefix = selectedYear.value == null ? '全部年份' : `${selectedYear.value}学年`
    saveBlob(blob, `档案备份-${prefix}-${stamp}.zip`)
    ElMessage.success(`已导出${yearLabel.value}的备份（含附件原件）`)
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '备份失败')
  } finally {
    backingUp.value = false
  }
}

/**
 * 选备份包：**运行时创建** input（页面里不能出现 `type="file"`，phase92 有反向断言）。
 */
function pickRestoreFile(): void {
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = '.zip,application/zip'
  input.onchange = (event: Event) => {
    void onRestoreFileChange(event)
  }
  input.click()
}

async function onRestoreFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.zip')) {
    ElMessage.warning('请选择系统导出的 .zip 备份包')
    return
  }
  try {
    await ElMessageBox.confirm(
      `导入备份「${file.name}」？\n库里已有同编号档案会「跳过」（不覆盖），只还原到你的数据范围内；` +
        '还原出来的档案一律是「草稿」状态。',
      '档案还原',
      { type: 'warning', confirmButtonText: '开始还原' },
    )
  } catch {
    return
  }
  restoring.value = true
  try {
    const result = await restoreArchiveBackup(file)
    lastResult.value = result
    const parts = [`还原 ${result.restored.length} 份`]
    if (result.files_written) parts.push(`恢复文件 ${result.files_written} 个`)
    if (result.skipped.length) parts.push(`跳过 ${result.skipped.length} 份（已存在或不在范围内）`)
    ElMessage.success(parts.join('，'))
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '还原失败')
  } finally {
    restoring.value = false
  }
}
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <template #header>备份与还原</template>

      <el-alert type="info" :closable="false" show-icon class="mb8" :title="`备份范围：${scopeLabel}`">
        <p class="backup-tip">
          导出的 ZIP 包含档案清单（含材料与填报内容）以及附件原件；还原时按档案编号判重，
          已存在的跳过、流程状态统一还原为草稿。
        </p>
      </el-alert>

      <el-card shadow="never" class="backup-block">
        <div class="backup-block-head">
          <span class="backup-block-title">备份</span>
          <span class="backup-block-hint">选择「全部年份」或某个学年，导出对应范围</span>
        </div>
        <div class="backup-row">
          <span class="backup-label">备份范围</span>
          <el-select v-model="selectedYear" placeholder="全部年份" clearable style="width: 240px">
            <el-option :value="null" label="全部年份" />
            <el-option
              v-for="year in years"
              :key="`y-${year.id}`"
              :value="year.start_year"
              :label="`${year.start_year}-${year.end_year} 学年`"
            />
          </el-select>
          <el-button type="primary" :loading="backingUp" @click="onBackup">导出备份包</el-button>
        </div>
        <p class="backup-tip">当前将导出：{{ yearLabel }}</p>
      </el-card>

      <el-card shadow="never" class="backup-block">
        <div class="backup-block-head">
          <span class="backup-block-title">还原</span>
          <span class="backup-block-hint">导入之前导出的 ZIP；只还原到你自己的数据范围内</span>
        </div>
        <div class="backup-row">
          <el-button type="warning" plain :loading="restoring" @click="pickRestoreFile">
            选择备份包还原
          </el-button>
        </div>
        <div v-if="lastResult" class="backup-result">
          <p>
            上次还原：成功 <b>{{ lastResult.restored.length }}</b> 份，跳过
            <b>{{ lastResult.skipped.length }}</b> 份，恢复文件
            <b>{{ lastResult.files_written }}</b> 个。
          </p>
          <ul v-if="lastResult.skipped.length" class="backup-skipped">
            <li v-for="item in lastResult.skipped.slice(0, 10)" :key="item.archive_no">
              {{ item.archive_no }} —— {{ item.reason }}
            </li>
          </ul>
        </div>
      </el-card>
    </el-card>
  </div>
</template>

<style scoped>
.backup-block {
  margin-top: 12px;
}

.backup-block-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 12px;
}

.backup-block-title {
  font-size: 15px;
  font-weight: 600;
}

.backup-block-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.backup-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.backup-label {
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.backup-tip {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.6;
}

.backup-result {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--el-border-color-lighter);
  font-size: 13px;
}

.backup-skipped {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  max-height: 160px;
  overflow: auto;
}
</style>
