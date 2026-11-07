<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import {
  listOperationLogs,
  getOperationLog,
  listLoginLogs,
  exportLogs,
  type OperationLogRow,
  type OperationLogDetail,
  type LoginLogRow,
} from '@/api/logs'
import { saveBlob, fileNameFromHeader } from '@/utils/download'
import { notifyError } from '@/utils/notify'

const tab = ref<'operation' | 'login'>('operation')
const loading = ref(false)
const page = ref(1)
const pageSize = ref(20)

const operationRows = ref<OperationLogRow[]>([])
const operationTotal = ref(0)
const loginRows = ref<LoginLogRow[]>([])
const loginTotal = ref(0)
const detailVisible = ref(false)
const detail = ref<OperationLogDetail | null>(null)

const filters = reactive({
  username: '',
  module: '',
  operation_type: '',
  event_type: '',
  result: '',
})

async function load(): Promise<void> {
  loading.value = true
  try {
    if (tab.value === 'operation') {
      const result = await listOperationLogs({
        username: filters.username || undefined,
        module: filters.module || undefined,
        operation_type: filters.operation_type || undefined,
        result: filters.result || undefined,
        page: page.value,
        page_size: pageSize.value,
      })
      operationRows.value = result.items
      operationTotal.value = result.total
    } else {
      const result = await listLoginLogs({
        username: filters.username || undefined,
        event_type: filters.event_type || undefined,
        result: filters.result || undefined,
        page: page.value,
        page_size: pageSize.value,
      })
      loginRows.value = result.items
      loginTotal.value = result.total
    }
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '加载日志失败')
  } finally {
    loading.value = false
  }
}

async function openDetail(logId: number): Promise<void> {
  detail.value = await getOperationLog(logId)
  detailVisible.value = true
}

async function onExport(): Promise<void> {
  try {
    const response = await exportLogs({
      username: filters.username || undefined,
      module: filters.module || undefined,
      event_type: filters.event_type || undefined,
      result: filters.result || undefined,
    })
    saveBlob(response, fileNameFromHeader(undefined, 'logs.xlsx'))
  } catch (err) {
    notifyError(err instanceof Error ? err.message : '导出失败')
  }
}

onMounted(load)
</script>

<template>
  <div class="tams-page">
    <el-card shadow="never" class="tams-card">
      <el-form :inline="true" @submit.prevent="load">
        <el-form-item label="用户名">
          <el-input v-model="filters.username" clearable style="width: 140px" />
        </el-form-item>
        <el-form-item v-if="tab === 'operation'" label="模块">
          <el-input v-model="filters.module" clearable style="width: 120px" />
        </el-form-item>
        <el-form-item v-if="tab === 'operation'" label="动作">
          <el-input v-model="filters.operation_type" clearable style="width: 140px" />
        </el-form-item>
        <el-form-item v-else label="事件">
          <el-select v-model="filters.event_type" clearable placeholder="全部" style="width: 120px">
            <el-option label="登录" value="LOGIN" />
            <el-option label="退出" value="LOGOUT" />
            <el-option label="刷新" value="REFRESH" />
          </el-select>
        </el-form-item>
        <el-form-item label="结果">
          <el-select v-model="filters.result" clearable placeholder="全部" style="width: 120px">
            <el-option label="成功" value="SUCCESS" />
            <el-option label="失败" value="FAILED" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load">查询</el-button>
          <el-button @click="onExport">导出</el-button>
        </el-form-item>
      </el-form>

      <el-tabs v-model="tab" @tab-change="load">
        <el-tab-pane label="操作日志" name="operation">
          <el-table v-loading="loading" :data="operationRows" border size="small">
            <el-table-column prop="username" label="用户" width="110" />
            <el-table-column prop="module" label="模块" width="110" />
            <el-table-column prop="operation_type" label="动作" width="140" />
            <el-table-column prop="target_name" label="对象" min-width="160" show-overflow-tooltip />
            <el-table-column label="结果" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="row.result === 'SUCCESS' ? 'success' : 'danger'">
                  {{ row.result }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="request_ip" label="IP" width="130" />
            <el-table-column label="时间" width="160">
              <template #default="{ row }">
                {{ String(row.created_at).slice(0, 19).replace('T', ' ') }}
              </template>
            </el-table-column>
            <el-table-column label="操作" width="80">
              <template #default="{ row }">
                <el-button link type="primary" @click="openDetail(row.id)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :total="operationTotal"
            layout="total, prev, pager, next"
            @current-change="load"
          />
        </el-tab-pane>

        <el-tab-pane label="登录日志" name="login">
          <el-table v-loading="loading" :data="loginRows" border size="small">
            <el-table-column prop="username" label="用户" width="120" />
            <el-table-column prop="event_type" label="事件" width="100" />
            <el-table-column label="结果" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="row.result === 'SUCCESS' ? 'success' : 'danger'">
                  {{ row.result }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="failure_reason" label="失败原因" min-width="160" />
            <el-table-column prop="request_ip" label="IP" width="130" />
            <el-table-column label="时间" width="160">
              <template #default="{ row }">
                {{ String(row.created_at).slice(0, 19).replace('T', ' ') }}
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :total="loginTotal"
            layout="total, prev, pager, next"
            @current-change="load"
          />
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="detailVisible" title="操作日志详情" width="640px">
      <el-descriptions v-if="detail" :column="2" border size="small">
        <el-descriptions-item label="用户">{{ detail.username }}</el-descriptions-item>
        <el-descriptions-item label="模块">{{ detail.module }}</el-descriptions-item>
        <el-descriptions-item label="动作">{{ detail.operation_type }}</el-descriptions-item>
        <el-descriptions-item label="结果">{{ detail.result }}</el-descriptions-item>
        <el-descriptions-item label="IP">{{ detail.request_ip }}</el-descriptions-item>
        <el-descriptions-item label="请求 ID">{{ detail.request_id }}</el-descriptions-item>
      </el-descriptions>
      <pre v-if="detail?.detail" class="detail-json">{{
        JSON.stringify(detail.detail, null, 2)
      }}</pre>
    </el-dialog>
  </div>
</template>

<style scoped>
.detail-json {
  margin-top: 12px;
  padding: 8px;
  background: #f5f7fa;
  border-radius: 4px;
  max-height: 260px;
  overflow: auto;
  font-size: 12px;
}
</style>
