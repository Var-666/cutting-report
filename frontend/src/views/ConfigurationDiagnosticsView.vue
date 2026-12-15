<script setup lang="ts">
import type { TagProps } from 'naive-ui'
import type { ConfigurationDiagnostics, DiagnosticStatus } from '../types/configuration'

import { formatChineseDateTime } from '../utils/dateDisplay'
import { toError } from '../utils/errors'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NAlert, NButton, NCard, NInput, NTag } from 'naive-ui'
import { getConfigurationDiagnostics } from '../api/configuration.ts'
import AppSelect from '../components/AppSelect.vue'
import AppReportTable from '../components/AppReportTable.vue'
import ManagementPageHero from '../components/ManagementPageHero.vue'

const report = ref<ConfigurationDiagnostics | null>(null)
const loading = ref(false)
const error = ref('')
const category = ref('')
const search = ref('')
const selectedStatus = ref<'error' | 'pending' | 'unknown'>('error')
const page = ref(1)
const pageSize = 10
const roles = ['web', 'worker', 'scheduler', 'automation'] as const
const labels = { web: 'Web', worker: 'Consumer', scheduler: 'Scheduler', automation: 'Automation' }
const consumerVersions = computed(() => Object.entries(report.value?.processes.consumers || {}))
const processRoles = computed(() => roles.filter(role => role !== 'worker' || !consumerVersions.value.length))
const statuses = { effective: '已生效', pending: '待生效', unknown: '无法核实', error: '配置异常', unconfigured: '未配置' }
const tones: Record<DiagnosticStatus, TagProps['type']> = { effective: 'success', pending: 'warning', unknown: 'default', error: 'error', unconfigured: 'default' }
const errorCount = computed(() => report.value?.items.filter(item => item.status === 'error').length ?? 0)
const pendingCount = computed(() => report.value?.items.filter(item => item.status === 'pending').length ?? 0)
const unknownCount = computed(() => report.value?.items.filter(item => item.status === 'unknown').length ?? 0)
const rows = computed(() => (report.value?.items || []).filter(item =>
  item.status === selectedStatus.value
  && (!category.value || item.category === category.value)
  && item.key.toLowerCase().includes(search.value.trim().toLowerCase()),
))
const visibleRows = computed(() => rows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([category, search, selectedStatus, report], () => { page.value = 1 })
let controller: AbortController | undefined
let sequence = 0

function processTime(value: string | null | undefined) {
  return formatChineseDateTime(value, '未知', 'Asia/Shanghai')
}

function display(value: unknown) {
  if (value === null || value === undefined) return '未配置'
  if (typeof value === 'boolean') return value ? '启用' : '关闭'
  return Array.isArray(value) ? value.join('、') : String(value)
}

async function load() {
  const current = ++sequence
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  error.value = ''
  try {
    const data = await getConfigurationDiagnostics({ signal: controller.signal })
    if (current === sequence) report.value = data
  } catch (caught) {
    const exception = toError(caught)
    if (current === sequence && exception.name !== 'AbortError') error.value = '配置诊断读取失败，请稍后重试。'
  } finally {
    if (current === sequence) loading.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { sequence++; controller?.abort() })
const diagnosticsTableColumns = [
  { key: 'c0', title: '配置项', width: 260, align: 'left', fixed: 'left' },
  { key: 'c1', title: 'Web 当前生效值 / 来源', minWidth: 320, align: 'left' },
  { key: 'c2', title: '各 Consumer 当前生效值 / 来源', minWidth: 320, align: 'left' },
  { key: 'c3', title: 'Scheduler 当前生效值 / 来源', minWidth: 320, align: 'left' },
  { key: 'c4', title: 'Automation 当前生效值 / 来源', minWidth: 320, align: 'left' },
  { key: 'c5', title: '已保存目标 / 来源', minWidth: 280, align: 'left' },
  { key: 'c6', title: '生效状态及规则', minWidth: 340, align: 'left' },
] as const
</script>

<template>
  <div class="management-page configuration-diagnostics-page" :aria-busy="loading">
    <ManagementPageHero title="配置诊断" />
    <NAlert v-if="error" type="error" role="alert">{{ error }}<span v-if="report">以下保留上次结果。</span><NButton :disabled="loading" @click="load">重试</NButton></NAlert>
    <p v-if="loading" role="status">正在读取配置快照…</p>
    <template v-if="report">
      <NAlert v-for="message in report.errors" :key="message" type="error" role="alert">{{ message }}</NAlert>
      <template v-for="role in roles.filter(item => item !== 'web')" :key="role"><NAlert v-if="!report.processes[role]?.available" type="warning" role="status">{{ labels[role] }} 快照不可用（{{ report.processes[role]?.state || 'missing' }}），请检查对应进程与心跳。</NAlert></template>
      <NCard :bordered="false" title="进程加载状态">
        <p>已保存修订：{{ report.saved_revision ?? '未知' }}</p>
        <div class="processes">
          <div v-for="role in processRoles" :key="role"><strong>{{ labels[role] }}</strong><p>已观察 {{ report.processes[role]?.observed_revision ?? '未知' }} / 已处理 {{ report.processes[role]?.processed_revision ?? '未知' }} · 实例版本 {{ report.processes[role]?.version || '未知' }}</p><p>启动加载：{{ processTime(report.processes[role]?.loaded_at) }}</p><p>热更新：{{ processTime(report.processes[role]?.hot_loaded_at) }} · 修订 {{ report.processes[role]?.hot_revision ?? '未知' }}</p></div>
          <div v-for="[id, snapshot] in consumerVersions" :key="id"><strong>Consumer {{ id }} · {{ snapshot.state }}</strong><p>已观察 {{ snapshot.observed_revision ?? '未知' }} / 已处理 {{ snapshot.processed_revision ?? '未知' }} · 实例版本 {{ snapshot.version || '未知' }}</p><p>启动加载：{{ processTime(snapshot.loaded_at) }}</p><p>热更新：{{ processTime(snapshot.hot_loaded_at) }} · 修订 {{ snapshot.hot_revision ?? '未知' }}</p><p v-if="!snapshot.available && snapshot.state !== 'stopped'" role="status">此实例配置快照不可用，请检查心跳。</p></div>
        </div>
      </NCard>
      <NCard :bordered="false" title="异常配置项">
        <div class="diagnostics-status-filter" role="group" aria-label="按配置状态查看">
          <NButton size="small" :type="selectedStatus === 'error' ? 'primary' : 'default'" :secondary="selectedStatus === 'error'"
            :aria-pressed="selectedStatus === 'error'" @click="selectedStatus = 'error'">配置异常 {{ errorCount }}</NButton>
          <NButton size="small" :type="selectedStatus === 'pending' ? 'primary' : 'default'" :secondary="selectedStatus === 'pending'"
            :aria-pressed="selectedStatus === 'pending'" @click="selectedStatus = 'pending'">待生效 {{ pendingCount }}</NButton>
          <NButton v-if="unknownCount" size="small" :type="selectedStatus === 'unknown' ? 'primary' : 'default'"
            :aria-pressed="selectedStatus === 'unknown'" @click="selectedStatus = 'unknown'">无法核实 {{ unknownCount }}</NButton>
        </div>
        <div class="diagnostics-filters">
          <label><span>配置分类</span><AppSelect v-model="category" aria-label="配置分类"><option value="">全部分类</option><option v-for="item in report.categories" :key="item" :value="item">{{ item }}</option></AppSelect></label>
          <label><span>配置项名称</span><NInput v-model:value="search" placeholder="搜索配置项名称" :input-props="{ 'aria-label': '配置项名称' }" clearable /></label>
          <NButton :loading="loading" :disabled="loading" @click="load">刷新快照</NButton>
        </div>
        <div class="diagnostics-table">
          <AppReportTable :columns="diagnosticsTableColumns" :items="visibleRows" :row-key="row => row.key" :total="rows.length" :page="page" :page-size="pageSize" :loading="loading" aria-label="各应用实例配置来源和生效状态及异常配置项分页" @page="page = $event">
            <template #c0="{ row }"><div class="diagnostic-cell"><strong :title="row.key">{{ row.key }}</strong><small :title="row.category">{{ row.category }}</small></div></template>
            <template v-for="(role, index) in roles" :key="role" #[`c${index+1}`]="{ row }">
              <div v-if="role === 'worker' && Object.keys(row.processes.consumers || {}).length" class="diagnostic-consumers">
                <div v-for="(snapshot, id) in row.processes.consumers" :key="id" class="diagnostic-cell"><strong>{{ id }}</strong><NTag size="small" :type="tones[snapshot.status]">{{ statuses[snapshot.status] }}</NTag><span class="diagnostic-value">{{ display(snapshot.value) }}</span><small class="diagnostic-source">来源：{{ snapshot.source }}</small></div>
              </div>
              <div v-else class="diagnostic-cell"><NTag size="small" :type="tones[(row.processes[role]?.status || 'error')]">{{ statuses[(row.processes[role]?.status || 'error')] }}</NTag><span class="diagnostic-value" :title="display(row.processes[role]?.value)">{{ display(row.processes[role]?.value) }}</span><small class="diagnostic-source" :title="row.processes[role]?.source">来源：{{ row.processes[role]?.source }}</small></div>
            </template>
            <template #c5="{ row }"><div class="diagnostic-cell"><span class="diagnostic-value" :title="display(row.saved_value)">{{ display(row.saved_value) }}</span><small class="diagnostic-source" :title="row.saved_source">来源：{{ row.saved_source }}</small></div></template>
            <template #c6="{ row }"><div class="diagnostic-cell"><NTag size="small" :type="tones[row.status]">{{ statuses[row.status] }}</NTag><small v-if="row.process_mismatch">后台进程与 Web 配置不一致</small><small v-if="!row.valid">目标配置无效，请核对对应配置项</small><small :title="row.rule">{{ row.rule }}</small></div></template>
            <template #empty>
              <span role="status">{{ selectedStatus === 'error'
                ? (category || search ? '没有符合条件的异常配置项。' : '暂无异常配置项。')
                : selectedStatus === 'unknown' ? '没有符合条件的待核实项。' : (category || search ? '没有符合条件的待生效配置项。' : '暂无待生效配置项。') }}</span>
            </template>
          </AppReportTable>
        </div>
      </NCard>
    </template>
    <NButton v-else-if="!loading && !error" @click="load">读取配置诊断</NButton>
  </div>
</template>

<style scoped>
.diagnostics-status-filter { display:flex; flex-wrap:wrap; gap:var(--space-2); margin-bottom:var(--space-3); }
.configuration-diagnostics-page{display:grid;gap:var(--space-4);min-width:0}.diagnostics-filters{display:grid;grid-template-columns:1fr 2fr auto;gap:var(--space-3);align-items:end;margin-bottom:var(--space-4)}.diagnostics-filters label{min-width:0}.diagnostics-filters label>span{display:block;margin-bottom:var(--form-label-gap);color:var(--text-color-3);font-size:var(--font-body)}.processes{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--space-4)}.processes p{overflow-wrap:anywhere;color:var(--text-color-3);font-size:var(--font-auxiliary)}.diagnostics-table{min-width:0}.diagnostic-consumers{display:inline-flex;align-items:center;gap:var(--space-6);white-space:nowrap}.diagnostic-cell{display:inline-flex;align-items:center;white-space:nowrap;gap:var(--space-3)}.diagnostic-cell>strong,.diagnostic-cell>small{white-space:nowrap}.diagnostic-cell>small{color:var(--text-color-3);font-size:var(--font-auxiliary)}.diagnostic-source{border-left:var(--border-width) solid var(--theme-border-color);padding-left:var(--gap-content)}.diagnostic-value{white-space:nowrap}.diagnostic-cell :deep(.n-tag){flex-shrink:0}
@media(max-width:900px){.diagnostics-filters{grid-template-columns:repeat(2,minmax(0,1fr))}}
.processes strong{overflow-wrap:anywhere}
@media(max-width:560px){.diagnostics-filters,.processes{grid-template-columns:1fr}}
</style>
