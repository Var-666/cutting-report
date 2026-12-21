<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Activity, Plus, RefreshCw } from '@lucide/vue'
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import NumberField from '@/components/common/NumberField.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import { reportAsyncError } from '@/api/browserObservations.ts'

import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import DatabaseMonitorTable from './DatabaseMonitorTable.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { DatabaseMonitor, DatabaseMonitorInput, DatabaseMonitorIncident } from '@/api/generated/types.gen'
import { listDatabaseMonitors, saveDatabaseMonitor, deleteDatabaseMonitor, listDatabaseMonitorIncidents } from '@/api/databaseMonitors'
import { toError } from '@/utils/errors'
import { formatUnixSeconds } from '@/utils/dateDisplay'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'

const queryKey = ['database-monitors']
const requestedPage = ref(1)
const { data, dataUpdatedAt, isFetching: loading, error: readError, refetch } = useQuery({
  queryKey: [...queryKey, requestedPage],
  queryFn: async ({ signal }) => {
    const [targets, history] = await Promise.all([
      listDatabaseMonitors({ signal }), listDatabaseMonitorIncidents(requestedPage.value, { signal }),
    ])
    return { targets, history }
  },
  refetchInterval: 15_000,
  refetchIntervalInBackground: true,
}, queryClient)
const shown = shallowRef(data.value)
watch(data, value => { if (value) shown.value = value })
const items = computed(() => shown.value?.targets.items ?? [])
const timezone = computed(() => shown.value?.targets.timezone ?? 'Asia/Shanghai')
const incidents = computed(() => shown.value?.history.items ?? [])
const total = computed(() => shown.value?.history.total ?? 0)
const page = computed(() => shown.value?.history.page ?? 1)
const error = computed(() => readError.value?.message)
function load(target = page.value) {
  if (loading.value) return
  if (target === requestedPage.value) return refetch()
  requestedPage.value = target
}
const { mutateAsync: write, isPending: busy } = useMutation({
  mutationKey: queryKey,
  mutationFn: async ({ input, id }: { input: DatabaseMonitorInput; id?: string } | { input?: never; id: string }) => {
    if (input) await saveDatabaseMonitor(input, id)
    else await deleteDatabaseMonitor(id)
  },
  onSuccess: async () => {
    await queryClient.cancelQueries({ queryKey })
    await queryClient.invalidateQueries({ queryKey })
  },
}, queryClient)
const operationError = ref('')
const editorError = ref('')
const editingId = ref<string>()
const showEditor = ref(false)
const dirty = ref(false)
const draft = ref({ name: '', ip: '', port: null as number | null })
const now = computed(() => dataUpdatedAt.value / 1000 || Date.now() / 1000)
const canDiscard = useUnsavedChanges(dirty, '离开将丢弃未保存的监控目标。', busy)
const addButton = ref<InstanceType<typeof Button> | null>(null)
const summary = computed(() => `共 ${items.value.length} 个监控目标，${items.value.filter(item => !item.enabled).length} 个已暂停`)
const historyColumns = [
  { key: 'c0', title: '监控名称', align: 'left' }, { key: 'c1', title: 'IP / 端口', className: 'code-column', align: 'left' },
  { key: 'c2', title: '故障开始', align: 'left' }, { key: 'c3', title: '结束时间', align: 'left' },
  { key: 'c4', title: '持续时长', align: 'right' }, { key: 'c5', title: '状态', align: 'center' },
  { key: 'c6', title: '失败原因', align: 'left' },
] as const
const endLabels = { recovered: '已恢复', paused: '已暂停监控', changed: '目标已变更', deleted: '已删除监控' }
function duration(item: DatabaseMonitorIncident) {
  const minutes = Math.max(0, Math.floor(((item.ended_at ?? now.value) - item.started_at) / 60))
  return minutes < 60 ? `${minutes} 分钟` : `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分钟`
}
function open(item?: DatabaseMonitor) {
  if (busy.value || showEditor.value) return
  editingId.value = item?.monitor_id
  draft.value = { name: item?.name ?? '', ip: item?.ip ?? '', port: item?.port ?? null }
  editorError.value = ''
  dirty.value = false
  showEditor.value = true
}
async function close() {
  if (!showEditor.value || !await canDiscard('关闭将丢弃未保存的监控目标。')) return
  showEditor.value = false
  dirty.value = false
}
async function save() {
  if (busy.value) return
  if (!draft.value.name.trim() || !draft.value.ip.trim() || draft.value.port === null) {
    editorError.value = '请填写名称、IP 地址和端口'
    return
  }
  editorError.value = ''
  try {
    const existing = items.value.find(item => item.monitor_id === editingId.value)
    await write({ input: { ...draft.value, port: draft.value.port, enabled: existing?.enabled ?? true }, id: editingId.value })
    dirty.value = false
    showEditor.value = false
    toast.success('监控目标已保存')
  } catch (caught) { editorError.value = toError(caught).message }
}
async function toggle(item: DatabaseMonitor) {
  if (busy.value) return
  operationError.value = ''
  try {
    const input: DatabaseMonitorInput = { name: item.name, ip: item.ip, port: item.port, enabled: !item.enabled }
    await write({ input, id: item.monitor_id })
  } catch (caught) { operationError.value = toError(caught).message }
}
async function remove(item: DatabaseMonitor) {
  if (busy.value) return false
  operationError.value = ''
  try {
    await write({ id: item.monitor_id })
    toast.success('监控目标已删除')
    return true
  } catch (caught) {
    operationError.value = toError(caught).message
    return false
  } finally {
    if (!items.value.some(target => target.monitor_id === item.monitor_id)) {
      nextTick(() => addButton.value?.$el?.focus()).catch(reportAsyncError)
    }
  }
}
</script>

<template>
  <div class="management-page">
    <ManagementPageHero title="数据库监控" :icon="Activity">
      <template #actions>
        <Button size="sm" variant="outline" :loading="loading" :disabled="busy" @click="load()"><RefreshCw v-if="!loading" />刷新</Button>
        <Button size="sm" ref="addButton" :disabled="busy" @click="open()"><Plus />添加监控</Button>
      </template>
    </ManagementPageHero>
    <section class="panel">
      <header class="panel-title"><h2>监控目标</h2><p v-if="shown">{{ summary }}</p></header>
      <div class="grid min-w-0 gap-3 p-4">
        <details class="monitor-note"><summary class="w-fit cursor-pointer hover:text-foreground">TCP 检测规则</summary><p>每分钟检测一次端口。连续失败 3 次告警，连续成功 2 次恢复。端口可用不代表业务查询一定成功。</p></details>
        <FeedbackAlert v-if="error" severity="error" role="alert" title="监控数据读取失败">{{ error }}；当前连接状态无法确认。<Button size="sm" variant="outline" :loading="loading" @click="load()">重试</Button></FeedbackAlert>
        <FeedbackAlert v-if="operationError" severity="error" role="alert" title="监控操作失败">{{ operationError }}</FeedbackAlert>
        <DatabaseMonitorTable :items="items" :loading="loading" :busy="busy" :now="now" :timezone="timezone" :unavailable="Boolean(error)" @edit="open" @toggle="toggle" :remove="remove" />
      </div>
    </section>
    <section class="panel">
      <header class="panel-title"><h2>故障记录</h2></header>
      <div class="p-4">
        <AppReportTable :columns="historyColumns" :items="incidents" :paginate="total > 0" :loading="loading" :total="total" :page="page" :page-size="10" :row-key="item => item.incident_id" aria-label="数据库故障记录" @page="load">
          <template #c0="{ row }">{{ row.name }}</template>
          <template #c1="{ row }">{{ row.ip.includes(':') ? `[${row.ip}]:${row.port}` : `${row.ip}:${row.port}` }}</template>
          <template #c2="{ row }">{{ formatUnixSeconds(row.started_at, timezone) }}</template>
          <template #c3="{ row }">{{ formatUnixSeconds(row.ended_at, timezone) }}</template>
          <template #c4="{ row }">{{ duration(row) }}</template>
          <template #c5="{ row }">{{ row.end_reason ? endLabels[row.end_reason] : '未恢复' }}</template>
          <template #c6="{ row }">{{ row.last_error }}</template>
          <template #empty>{{ error ? '故障记录暂不可用' : '暂无故障记录' }}</template>
        </AppReportTable>
      </div>
    </section>
    <AppDialog :model-value="showEditor" :title="editingId ? '编辑监控' : '添加监控'" style="width:min(var(--dialog-width-small), var(--overlay-width-limit))" :dismiss-outside="false" :dismiss-escape="!busy" :closable="!busy" @update:model-value="shown => { if (!shown) close() }">
      <form class="grid gap-4" @submit.prevent="save">
        <Field><FieldLabel for="monitor-name">名称</FieldLabel><Input v-model="draft.name" id="monitor-name" :maxlength="80" :disabled="busy" placeholder="例如：切割生产数据库" @update:model-value="dirty = true" /></Field>
        <Field><FieldLabel for="monitor-ip">IP 地址</FieldLabel><Input class="system-code" v-model="draft.ip" id="monitor-ip" :disabled="busy" placeholder="例如：192.168.1.10" @update:model-value="dirty = true" /></Field>
        <Field><FieldLabel for="monitor-port">数据库端口</FieldLabel><NumberField class="system-code" v-model="draft.port" style="width:100%" id="monitor-port" :min="1" :max="65535" :disabled="busy" placeholder="填写实际端口" @update:model-value="dirty = true" /></Field>
        <FeedbackAlert v-if="editorError" severity="error" role="alert">{{ editorError }}</FeedbackAlert>
        <footer class="monitor-toolbar"><Button variant="outline" :disabled="busy" @click="close">取消</Button><Button type="submit" :disabled="busy" :loading="busy">保存监控</Button></footer>
      </form>
    </AppDialog>
  </div>
</template>

<style scoped>
.monitor-note { color:var(--muted-foreground); font-size:var(--font-auxiliary); }
.monitor-note p { margin-top:var(--space-2); }
.monitor-toolbar { display:flex; gap:var(--space-2); justify-content:flex-end; }
</style>
