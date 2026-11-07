<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listSystemConfigs, resetSystemConfig, updateSystemConfig, type SystemConfigRow } from '@/api/admin'
import { notifyError } from '@/utils/notify'
import AppFormDialog from '@/components/AppFormDialog.vue'

const configs = ref<SystemConfigRow[]>([])
const loading = ref(false)
const editing = ref<SystemConfigRow | null>(null)
const draft = ref<unknown>(null)
const dialogVisible = ref(false)

async function load(): Promise<void> {
  loading.value = true
  try {
    configs.value = await listSystemConfigs()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载配置失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)

const GROUP_LABELS: Record<string, string> = {
  upload: '上传',
  conversion: '文件转换',
  archive: '档案',
  security: '安全',
  system: '系统',
  notify: '提醒与催办',
}

const groups = computed(() => [...new Set(configs.value.map((item) => item.config_group))])

function itemsOf(group: string): SystemConfigRow[] {
  return configs.value.filter((item) => item.config_group === group)
}

function openEdit(row: SystemConfigRow): void {
  editing.value = row
  draft.value = row.value
  dialogVisible.value = true
}

async function submit(): Promise<void> {
  if (!editing.value) return
  try {
    const updated = await updateSystemConfig(editing.value.config_key, draft.value)
    ElMessage.success('配置已更新')
    dialogVisible.value = false
    await load()
    void updated
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '更新失败')
  }
}

/** 8.16 体验项 6：恢复默认（删除覆盖行，生效值回落种子默认）。 */
async function onReset(row: SystemConfigRow): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认把「${row.config_key}」恢复为默认值？`,
      '恢复默认',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await resetSystemConfig(row.config_key)
    ElMessage.success('已恢复默认')
    await load()
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '恢复默认失败')
  }
}
</script>

<template>
  <div class="tams-page" v-loading="loading">
    <el-card v-for="group in groups" :key="group" shadow="never" class="tams-card">
      <template #header>{{ GROUP_LABELS[group] ?? group }}</template>
      <el-table :data="itemsOf(group)" border size="small">
        <el-table-column prop="config_key" label="配置键" width="260" />
        <el-table-column prop="description" label="说明" min-width="220" />
        <el-table-column label="生效值" width="220">
          <template #default="{ row }">
            <span>{{ Array.isArray(row.value) ? row.value.join(', ') : String(row.value) }}</span>
            <el-tag v-if="row.overridden" size="small" type="warning" style="margin-left: 6px">
              已覆盖
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="默认值" width="200">
          <template #default="{ row }">
            {{ Array.isArray(row.default_value) ? row.default_value.join(', ') : String(row.default_value) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="row.overridden" link type="warning" @click="onReset(row)">
              恢复默认
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <AppFormDialog v-model="dialogVisible" :title="editing?.config_key ?? ''" width="520px">
      <el-alert
        type="info"
        :closable="false"
        title="密钥、数据库连接串与对象存储凭据不允许进入配置表，只能走环境变量。"
        style="margin-bottom: 12px"
      />
      <el-form label-width="90px">
        <el-form-item label="值">
          <el-switch
            v-if="editing?.value_type === 'bool'"
            :model-value="Boolean(draft)"
            @update:model-value="(v: boolean) => (draft = v)"
          />
          <el-input-number
            v-else-if="editing?.value_type === 'int'"
            :model-value="Number(draft ?? 0)"
            @update:model-value="(v: number) => (draft = v)"
          />
          <el-input
            v-else-if="editing?.value_type === 'array'"
            :model-value="Array.isArray(draft) ? draft.join(', ') : String(draft ?? '')"
            placeholder="逗号分隔，如 .pdf, .docx"
            @update:model-value="(v: string) => (draft = v.split(',').map((s) => s.trim()).filter(Boolean))"
          />
          <el-input v-else :model-value="String(draft ?? '')" @update:model-value="(v: string) => (draft = v)" />
        </el-form-item>
        <el-form-item label="类型">{{ editing?.value_type }}</el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="submit">保存</el-button>
      </template>
    </AppFormDialog>
  </div>
</template>
