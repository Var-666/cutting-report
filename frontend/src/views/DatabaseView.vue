<script setup lang="ts">
import { can } from '@/state/session'
import { Field, FieldLabel, FieldSet } from '@/components/ui/field'
import { MoreHorizontal, Plus } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Checkbox } from '@/components/ui/checkbox'
import { Switch } from '@/components/ui/switch'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import NumberField from '@/components/common/NumberField.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import AppSheet from '@/components/common/AppSheet.vue'
import ReportCacheSettings from '@/components/settings/ReportCacheSettings.vue'
import MagicBoxSettings from '@/components/settings/MagicBoxSettings.vue'
import DatabaseFaultStrip from '@/components/database/DatabaseFaultStrip.vue'
import DatabaseMonitorDialog from '@/components/database/DatabaseMonitorDialog.vue'
import DatabaseSourceSheet from '@/components/database/DatabaseSourceSheet.vue'
import {
  deleteDatabaseSource,
  getDatabaseConfiguration,
  getDatabaseSource,
  listDatabaseSources,
  saveWeldingConfiguration,
  setDatabaseSourceEnabled,
  testDatabaseConnection,
  testDatabaseSource,
  testWeldingConnection,
} from '@/api/configuration'
import { getProductionLines, saveProductionLines } from '@/api/devices'
import { getContextGeneration, setDeviceCatalog } from '@/state/deviceContext'
import { useConfirm } from '@/composables/useConfirm'
import { useDatabaseStatus } from '@/composables/useDatabaseStatus'
import { useConnectionTest } from '@/composables/useConnectionTest'
import { useDatabaseConfiguration } from '@/composables/useDatabaseConfiguration'
import { MONITOR_REACH_LABELS, useDatabaseMonitors, type MonitorReach } from '@/composables/useDatabaseMonitors'
import { deviceSelection, loadDevices } from '@/state/devices'
import { selectedLineType } from '@/utils/productionLines'
import { toError } from '@/utils/errors'
import { formatTableDateValue } from '@/utils/dateDisplay'
import type { DatabaseMonitor, DatabaseMonitorInput, DatabaseSourceView } from '@/api/generated/types.gen'
import type { WeldingConnection } from '@/types/configuration'
import { computed, onMounted, ref } from 'vue'

type SectionTab = 'sources' | 'runtime'
const activeSection = ref<SectionTab>('sources')
const configurationLine = ref('')
const configurationLines = computed(() => deviceSelection.items.filter(line => line.type !== 'profile_cutting'))
const cuttingLines = computed(() => configurationLines.value.filter(line => line.type === 'cutting'))
const distinctCuttingSources = computed(() => new Set(cuttingLines.value.map(line => line.source_key || line.id)))
const showLineSwitcher = computed(() => distinctCuttingSources.value.size > 1)
const weldingScope = computed(() => selectedLineType(deviceSelection.items, configurationLine.value) === 'welding')
const weldingLine = computed(() => configurationLines.value.find(line => line.type === 'welding') ?? null)
const weldingLineId = computed(() => weldingLine.value?.id ?? '')

const {
  testing, testResult, testError, testSource, testIsWelding, connection, weldingConnection,
  activeTestConnection, runConnectionTest, readRevision, applyStatus, applyWelding,
} = useConnectionTest(configurationLine, weldingScope)
const {
  status, statusLoading, statusError, statusReadAt, unknownStatus,
  sourceName, loadStatus,
} = useDatabaseStatus(readRevision, applyStatus)
const {
  databaseConfiguration, configurationSaving, configurationError, configurationResult, configurationLoading,
  hasUnsavedChanges, editor, editorTitle, editorDirty, canDiscard, savedConnections,
  editConnection, closeEditor, saveEditor, saveConfiguration,
} = useDatabaseConfiguration(configurationLine, weldingScope, loadStatus, applyWelding)

const monitors = useDatabaseMonitors()

// Always load the welding MySQL profile separately when viewing a cutting line,
// because cutting's configuration endpoint returns welding: null.
const weldingQueryKey = computed(() => ['database-configuration-welding', weldingLineId.value])
const { data: weldingConfigData, refetch: refetchWelding } = useQuery({
  queryKey: weldingQueryKey,
  enabled: computed(() => Boolean(weldingLineId.value) && !weldingScope.value),
  queryFn: ({ signal }) => getDatabaseConfiguration(weldingLineId.value, signal),
}, queryClient)
const separateWelding = computed(() => (!weldingScope.value && weldingConfigData.value?.welding) ? weldingConfigData.value.welding : null)
const weldingSaving = ref(false)
const separateWeldingEditor = ref<WeldingConnection | null>(null)
const separateWeldingDirty = ref(false)
const separateWeldingTestMsg = ref('')
const separateWeldingTestErr = ref('')
const separateWeldingTesting = ref(false)
const weldingStatusProfile = computed(() => databaseConfiguration.value?.welding ?? separateWelding.value)

const sourcesQueryKey = ['settings', 'database-sources']
const { data: extData, isFetching: extLoading, error: extReadError, refetch: refetchSources } = useQuery({
  queryKey: sourcesQueryKey,
  queryFn: ({ signal }) => listDatabaseSources(signal),
}, queryClient)
const extSources = computed(() => extData.value?.items ?? [])
// Filter out the auto-registered built-in mirrors of core cutting/welding rows
// so the unified table never shows the same database twice.
const builtInSourceIds = new Set(['cutting-production', 'welding-production', 'worker-hr', 'cutting-file'])
const visibleExtSources = computed(() => extSources.value.filter(row => {
  if (builtInSourceIds.has(row.id)) return false
  if (row.host && savedConnections.value.some(c =>
    c.profile.host === row.host && c.profile.port === row.port && c.profile.database === row.database)) return false
  if (separateWelding.value && row.host
    && separateWelding.value.host === row.host
    && separateWelding.value.port === row.port
    && separateWelding.value.database === row.database) return false
  return true
}))
const sourceActionError = ref('')
const sourceActionMessage = ref('')

const { isPending: sourceBusy, mutateAsync: mutateSource } = useMutation({
  mutationKey: sourcesQueryKey,
  mutationFn: async (action: { type: 'toggle'; id: string; enabled: boolean } | { type: 'remove'; id: string } | { type: 'test'; id: string }) => {
    if (action.type === 'toggle') await setDatabaseSourceEnabled(action.id, action.enabled)
    else if (action.type === 'remove') await deleteDatabaseSource(action.id)
    else {
      const src = await getDatabaseSource(action.id)
      const { password_configured: _p, configured: _c, references: _r, ...fields } = src
      return testDatabaseSource({
        ...fields,
        password: null,
      })
    }
  },
  onSuccess: async (_, action) => {
    if (action.type === 'test') return
    await queryClient.cancelQueries({ queryKey: sourcesQueryKey })
    await queryClient.invalidateQueries({ queryKey: sourcesQueryKey })
  },
}, queryClient)

const confirm = useConfirm()
const canAddCutter03 = computed(() => configurationLines.value.some(line =>
  line.type === 'cutting' && line.id === 'Cutter02' && line.enabled) &&
  !deviceSelection.items.some(line => line.id.toLowerCase() === 'cutter03' || line.machine_no?.toLowerCase() === 'cutter03'))
const registrationMessage = ref('')
const registrationError = ref('')

// In-drawer test state for core connections
const editorTesting = ref(false)
const editorTestMessage = ref('')
const editorTestError = ref('')

// Temp connection test drawer
const readOnly = computed(() => !can('config.write'))
const testDrawerOpen = ref(false)

// Extended source sheet
const sourceSheetOpen = ref(false)
const editingSource = ref<DatabaseSourceView | null>(null)

// Standalone monitor dialog
const monitorDialogOpen = ref(false)
const editingMonitor = ref<DatabaseMonitor | null>(null)
const monitorDialogError = ref('')

const sharedCuttingLabel = computed(() => {
  const names = cuttingLines.value.map(line => line.name.replace(/切割机$/, ''))
  if (names.length <= 1) return '当前切割产线'
  return `${names.join(' / ')} 共用`
})

const matchedMonitorIds = computed(() => {
  const ids = new Set<string>()
  for (const row of savedConnections.value) {
    const m = monitors.matchEndpoint(row.profile.host, row.profile.port)
    if (m) ids.add(m.monitor_id)
  }
  if (separateWelding.value) {
    const m = monitors.matchEndpoint(separateWelding.value.host, separateWelding.value.port)
    if (m) ids.add(m.monitor_id)
  }
  for (const row of visibleExtSources.value) {
    const m = monitors.matchEndpoint(row.host, row.port)
    if (m) ids.add(m.monitor_id)
  }
  return ids
})

const standaloneMonitors = computed(() => monitors.items.value.filter(item => !matchedMonitorIds.value.has(item.monitor_id)))
const totalSourcesCount = computed(() => savedConnections.value.length + (separateWelding.value ? 1 : 0) + visibleExtSources.value.length + standaloneMonitors.value.length)

const connectionStatus = computed(() => {
  if (hasUnsavedChanges.value) return '修改未保存'
  if (weldingScope.value) {
    if (!databaseConfiguration.value) return configurationLoading.value ? '正在检查' : '状态未知'
    return databaseConfiguration.value.welding?.password_configured ? '焊接参数已配置' : '等待配置'
  }
  if (statusError.value) return '状态读取失败'
  if (!status.value) return unknownStatus.value
  return status.value.connection_configured ? '只读连接已配置' : '等待配置'
})

function reachDotClass(reach: MonitorReach) {
  if (reach === 'healthy') return 'bg-(--home-ok)'
  if (reach === 'down') return 'bg-(--home-err)'
  if (reach === 'suspect' || reach === 'recovering') return 'bg-(--home-weld)'
  return 'bg-muted-foreground/45'
}

function reachTextClass(reach: MonitorReach) {
  if (reach === 'healthy') return 'text-(--home-ok-text)'
  if (reach === 'down') return 'text-(--home-err-text) font-medium'
  if (reach === 'suspect' || reach === 'recovering') return 'text-(--home-weld-text)'
  return 'text-muted-foreground'
}

function coreScopeText(key: string) {
  if (key === 'production') return sharedCuttingLabel.value
  if (key === 'worker') return '车间端工号登录'
  if (key === 'file') return '文件派发 / CSS 资料'
  return '独立只读连接'
}

function coreEnabled(key: string): boolean | null {
  const cfg = databaseConfiguration.value
  if (!cfg) return null
  if (key === 'worker') return cfg.worker_database_auth_enabled
  if (key === 'file') return cfg.file_database_enabled
  if (key === 'welding') return cfg.welding?.enabled ?? false
  return null
}

function setCoreEnabled(key: string, checked: boolean) {
  const cfg = databaseConfiguration.value
  if (!cfg) return
  if (key === 'worker') cfg.worker_database_auth_enabled = checked
  else if (key === 'file') cfg.file_database_enabled = checked
  else if (key === 'welding' && cfg.welding) cfg.welding.enabled = checked
  hasUnsavedChanges.value = true
}

function setDataMode(mode: 'demo' | 'sqlserver') {
  const cfg = databaseConfiguration.value
  if (!cfg || cfg.data_source_mode === mode) return
  cfg.data_source_mode = mode
  hasUnsavedChanges.value = true
}

function openSeparateWeldingEditor() {
  const w = separateWelding.value
  if (!w) return
  separateWeldingEditor.value = {
    enabled: w.enabled,
    host: w.host,
    port: w.port,
    database: w.database,
    username: w.username,
    password: null,
    timezone: w.timezone,
  }
  separateWeldingDirty.value = false
  separateWeldingTestMsg.value = ''
  separateWeldingTestErr.value = ''
}

async function testSeparateWelding() {
  const profile = separateWeldingEditor.value
  if (!profile || separateWeldingTesting.value || !weldingLineId.value) return
  separateWeldingTesting.value = true
  separateWeldingTestMsg.value = ''
  separateWeldingTestErr.value = ''
  try {
    const res = await testWeldingConnection({ ...profile }, weldingLineId.value)
    separateWeldingTestMsg.value = `连接成功 · ${res.elapsed_ms} ms（凭据未保存）`
  } catch (caught) {
    separateWeldingTestErr.value = toError(caught).message
  } finally {
    separateWeldingTesting.value = false
  }
}

async function saveSeparateWelding() {
  const profile = separateWeldingEditor.value
  if (!profile || weldingSaving.value || !weldingLineId.value) return
  weldingSaving.value = true
  separateWeldingTestErr.value = ''
  try {
    await saveWeldingConfiguration({ ...profile }, weldingLineId.value)
    separateWeldingEditor.value = null
    separateWeldingDirty.value = false
    toast.success('焊接连接参数已保存')
    await refetchWelding()
    await loadDevices({ force: true, includeLines: true })
  } catch (caught) {
    separateWeldingTestErr.value = toError(caught).message
  } finally {
    weldingSaving.value = false
  }
}

async function toggleSeparateWelding(enabled: boolean) {
  const w = separateWelding.value
  if (!w || weldingSaving.value || !weldingLineId.value) return
  weldingSaving.value = true
  sourceActionError.value = ''
  try {
    await saveWeldingConfiguration({
      enabled,
      host: w.host,
      port: w.port,
      database: w.database,
      username: w.username,
      password: null,
      timezone: w.timezone,
    }, weldingLineId.value)
    toast.success(enabled ? '已启用焊接产线' : '已停用焊接产线')
    await refetchWelding()
    await loadDevices({ force: true, includeLines: true })
  } catch (caught) {
    sourceActionError.value = toError(caught).message
  } finally {
    weldingSaving.value = false
  }
}

function openCoreEditor(key: 'production' | 'worker' | 'file' | 'welding') {
  editorTestMessage.value = ''
  editorTestError.value = ''
  editConnection(key)
}

async function testEditorConnection() {
  if (!editor.value || editorTesting.value) return
  editorTesting.value = true
  editorTestMessage.value = ''
  editorTestError.value = ''
  try {
    const line = configurationLine.value
    if (editor.value.key === 'welding') {
      const profile = editor.value.profile
      const res = await testWeldingConnection({ ...profile, password: profile.password || null }, line)
      editorTestMessage.value = `连接成功 · ${res.elapsed_ms} ms（凭据未保存）`
    } else {
      const password = editor.value.profile.password || ''
      if (!password) {
        editorTestError.value = '测试 SQL Server 连接前请先输入只读密码（留空仅用于保持已保存凭据）'
        return
      }
      const res = await testDatabaseConnection({ ...editor.value.profile, password }, line)
      editorTestMessage.value = `连接成功 · ${res.database} · ${formatCell(res.elapsed_ms)} ms（凭据未保存）`
    }
  } catch (caught) {
    editorTestError.value = toError(caught).message
  } finally {
    editorTesting.value = false
  }
}

function openSourceSheet(source: DatabaseSourceView | null) {
  editingSource.value = source
  sourceSheetOpen.value = true
}

async function handleSourceSaved() {
  await queryClient.invalidateQueries({ queryKey: sourcesQueryKey })
  await loadDevices({ force: true, includeLines: true })
}

async function toggleExtSource(source: DatabaseSourceView, enabled: boolean) {
  if (sourceBusy.value) return
  const action = enabled ? '启用数据源' : '停用数据源'
  if (source.references.length && !await confirm({
    title: `${action}？`,
    content: `“${source.name}”的连接状态将影响以下引用：${source.references.join('、')}。`,
    positiveText: action,
  })) return
  sourceActionError.value = ''
  sourceActionMessage.value = ''
  try {
    await mutateSource({ type: 'toggle', id: source.id, enabled })
    toast.success(enabled ? '数据源已启用' : '数据源已停用')
    await loadDevices({ force: true, includeLines: true })
  } catch (caught) {
    sourceActionError.value = toError(caught).message
  }
}

async function testExtSource(source: DatabaseSourceView) {
  if (sourceBusy.value) return
  sourceActionError.value = ''
  sourceActionMessage.value = ''
  try {
    const res = await mutateSource({ type: 'test', id: source.id })
    if (res) sourceActionMessage.value = `${source.name} · ${res.elapsed_ms} ms · ${res.message}`
  } catch (caught) {
    sourceActionError.value = toError(caught).message
  }
}

async function removeExtSource(source: DatabaseSourceView) {
  if (sourceBusy.value || source.references.length) return
  if (!await confirm({
    title: '删除数据源？',
    content: `删除“${source.name}”后，系统将移除此连接配置。`,
    positiveText: '删除数据源',
  })) return
  sourceActionError.value = ''
  try {
    await mutateSource({ type: 'remove', id: source.id })
    toast.success('数据源已删除')
  } catch (caught) {
    sourceActionError.value = toError(caught).message
  }
}

function openMonitorDialog(target: DatabaseMonitor | null) {
  editingMonitor.value = target
  monitorDialogError.value = ''
  monitorDialogOpen.value = true
}

async function saveMonitor(payload: { input: DatabaseMonitorInput; id?: string }) {
  monitorDialogError.value = ''
  try {
    await monitors.write(payload)
    monitorDialogOpen.value = false
    toast.success('监控目标已保存')
  } catch (caught) {
    monitorDialogError.value = toError(caught).message
  }
}

async function toggleMonitor(item: DatabaseMonitor, enabled: boolean) {
  if (monitors.busy.value) return
  sourceActionError.value = ''
  try {
    await monitors.write({
      id: item.monitor_id,
      input: { name: item.name, ip: item.ip, port: item.port, enabled },
    })
  } catch (caught) {
    sourceActionError.value = toError(caught).message
  }
}

async function removeMonitor(item: DatabaseMonitor) {
  if (monitors.busy.value) return
  if (!await confirm({
    title: '删除监控？',
    content: `删除“${item.name}”后将停止检测，故障历史会保留。`,
    positiveText: '删除监控',
  })) return
  sourceActionError.value = ''
  try {
    await monitors.write({ id: item.monitor_id })
    toast.success('监控目标已删除')
  } catch (caught) {
    sourceActionError.value = toError(caught).message
  }
}

async function addCutter03() {
  if (configurationSaving.value || !canAddCutter03.value) return
  const context = getContextGeneration()
  configurationSaving.value = true
  registrationMessage.value = registrationError.value = ''
  try {
    const { catalog, revision } = await getProductionLines()
    if (context !== getContextGeneration()) return
    const index = catalog.lines.findIndex(line => line.id === 'Cutter02' && line.type === 'cutting' && line.enabled)
    if (index < 0 || catalog.lines.some(line => line.id === 'Cutter03')) {
      await loadDevices({ force: true, includeLines: true })
      return
    }
    const source = catalog.lines[index]
    if (!await confirm({
      title: '接入 40KW切割机？',
      content: `Cutter03 将与 ${source.name} 共用数据源 ${source.source_key}，独立统计生产数据。告警从 2026-10-12 零时开始，暂不绑定能耗仪表。`,
      positiveText: '确认接入',
    })) return
    if (context !== getContextGeneration()) return
    catalog.lines.splice(index + 1, 0, {
      id: 'Cutter03',
      name: '40KW切割机',
      type: 'cutting',
      enabled: true,
      source_key: source.source_key,
      device_id: 'Cutter03',
      machine_no: 'Cutter03',
      production_line_id: 'Cutter03',
      timezone: source.timezone,
      alarm: { start_at: '2026-10-12 00:00:00' },
      energy: null,
    })
    const updated = await saveProductionLines(catalog, revision)
    if (context !== getContextGeneration()) return
    setDeviceCatalog(updated)
    registrationMessage.value = '40KW切割机已加入目录，配置生效后可从切割菜单进入。'
  } catch (caught) {
    registrationError.value = toError(caught).message
  } finally {
    configurationSaving.value = false
  }
}

function formatCell(value: unknown) {
  if (value === null || value === undefined || value === '') return '--'
  if (typeof value === 'number') return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 }).format(value)
  return formatTableDateValue(value)
}

async function selectConfigurationLine(id: string) {
  if (id === configurationLine.value || configurationSaving.value || testing.value) return
  if (!await canDiscard('切换配置对象将丢弃未保存的数据库连接参数。')) return
  configurationLine.value = id
}

onMounted(async () => {
  await loadDevices({ includeLines: true })
  configurationLine.value = (configurationLines.value.find(line => line.type === 'cutting') ?? configurationLines.value.at(0))?.id || ''
  if (!configurationLine.value) await loadStatus()
})
</script>

<template>
  <div class="flex w-full min-w-0 flex-col gap-4 pb-8">
    <!-- 开放式页头 -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="m-0 text-[22px] font-semibold tracking-[-0.025em] text-foreground">数据库</h1>
        <span
          class="inline-flex items-center gap-1.5 text-[12px] font-medium"
          :class="hasUnsavedChanges ? 'text-(--home-weld-text)' : (statusError ? 'text-(--home-err-text)' : 'text-(--home-ok-text)')"
          role="status"
        >
          <span class="size-[6px] rounded-full bg-current" aria-hidden="true" />
          <span>{{ connectionStatus }}</span>
        </span>
      </div>
      <div class="flex items-center gap-2">
        <Button
          v-if="canAddCutter03"
          size="sm"
          variant="outline"
          :disabled="configurationLoading || configurationSaving || testing || hasUnsavedChanges || editorDirty"
          @click="addCutter03"
        >
          接入 40KW切割机
        </Button>
        <Button size="sm" variant="outline" :disabled="readOnly" @click="testDrawerOpen = true">临时测试</Button>
      </div>
    </header>

    <!-- 极简运行状态发丝条 -->
    <section
      aria-label="数据库状态"
      :aria-busy="statusLoading"
      class="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-xl border border-border bg-card px-4 py-2.5 text-[12px]"
    >
      <span class="inline-flex items-center gap-1.5 text-muted-foreground">
        <span class="size-[6px] rounded-full" :class="status ? 'bg-(--home-ok)' : 'bg-muted-foreground/45'" aria-hidden="true" />
        数据源 <strong class="font-medium text-foreground">{{ sourceName }}</strong>
      </span>
      <span class="inline-flex items-center gap-1.5 text-muted-foreground">
        <span class="size-[6px] rounded-full" :class="status ? (status.pyodbc_installed ? 'bg-(--home-ok)' : 'bg-(--home-weld)') : 'bg-muted-foreground/45'" aria-hidden="true" />
        ODBC <strong class="font-medium text-foreground">{{ status ? (status.pyodbc_installed ? '已安装' : '未安装') : unknownStatus }}</strong>
      </span>
      <span class="inline-flex items-center gap-1.5 text-muted-foreground">
        <span class="size-[6px] rounded-full" :class="status ? (status.all_queries_ready ? 'bg-(--home-ok)' : 'bg-(--home-weld)') : 'bg-muted-foreground/45'" aria-hidden="true" />
        SQL 映射 <strong class="font-medium text-foreground">{{ status ? (status.all_queries_ready ? '全部就绪' : '存在占位模板') : unknownStatus }}</strong>
      </span>
      <span v-if="weldingStatusProfile" class="inline-flex items-center gap-1.5 text-muted-foreground">
        <span class="size-[6px] rounded-full" :class="weldingStatusProfile.password_configured ? 'bg-(--home-ok)' : 'bg-muted-foreground/45'" aria-hidden="true" />
        焊接 <strong class="font-medium text-foreground">{{ weldingStatusProfile.password_configured ? '已配置' : '待配置' }}</strong>
      </span>
      <span class="ml-auto hidden text-[11.5px] text-muted-foreground sm:inline">只读查询 · 保存后自动热加载</span>
    </section>

    <div v-if="statusError" class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-(--home-err)/25 bg-(--home-err-soft) px-4 py-2.5 text-xs text-(--home-err-text)" role="alert">
      <span>状态读取失败：{{ statusError }}。{{ status ? `显示上次结果（${statusReadAt}）。` : '当前状态未知。' }}</span>
      <Button size="sm" variant="outline" :disabled="statusLoading" @click="loadStatus">重试</Button>
    </div>
    <div v-if="registrationMessage" class="rounded-xl bg-(--home-ok-soft) px-4 py-2.5 text-xs text-(--home-ok-text)" role="status">{{ registrationMessage }}</div>
    <div v-if="registrationError" class="rounded-xl bg-(--home-err-soft) px-4 py-2.5 text-xs text-(--home-err-text)" role="alert">{{ registrationError }}</div>

    <!-- 2 个正交分组 -->
    <div class="inline-flex self-start rounded-[9px] bg-muted p-[3px]" role="tablist" aria-label="数据库设置分组">
      <button
        type="button"
        role="tab"
        data-slot="db-group-pill"
        :aria-selected="activeSection === 'sources'"
        class="inline-flex items-center gap-1.5 rounded-[7px] px-3 py-1.5 text-[12.5px] transition-colors"
        :class="activeSection === 'sources' ? 'bg-card font-semibold text-foreground shadow-xs' : 'font-medium text-muted-foreground hover:text-foreground'"
        @click="activeSection = 'sources'"
      >
        数据源 <span class="text-[11px] tabular-nums text-muted-foreground">{{ totalSourcesCount }}</span>
      </button>
      <button
        type="button"
        role="tab"
        data-slot="db-group-pill"
        :aria-selected="activeSection === 'runtime'"
        class="inline-flex items-center gap-1.5 rounded-[7px] px-3 py-1.5 text-[12.5px] transition-colors"
        :class="activeSection === 'runtime' ? 'bg-card font-semibold text-foreground shadow-xs' : 'font-medium text-muted-foreground hover:text-foreground'"
        @click="activeSection = 'runtime'"
      >
        缓存与魔盒
      </button>
    </div>

    <!-- ① 统一数据源卡片 -->
    <section v-show="activeSection === 'sources'" class="overflow-hidden rounded-2xl border border-border bg-card">
      <header class="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div class="min-w-0">
          <h2 class="m-0 text-[14px] font-semibold tracking-[-0.01em] text-foreground">数据源</h2>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <!-- 仅当有多套独立切割 source_key 时才显示对象切换器 -->
          <AppSelect
            v-if="showLineSwitcher"
            :model-value="configurationLine"
            :disabled="configurationSaving || testing"
            aria-label="配置对象"
            class="w-40"
            @update:model-value="selectConfigurationLine"
          >
            <option v-for="line in configurationLines" :key="line.id" :value="line.id">{{ line.name }}</option>
          </AppSelect>

          <div v-if="databaseConfiguration && !weldingScope" class="inline-flex items-center gap-1.5" role="group" aria-label="切割数据模式">
            <span class="hidden text-[12px] text-muted-foreground sm:inline">切割模式</span>
            <div class="inline-flex rounded-[7px] bg-muted p-[2px]">
              <button
                type="button"
                :disabled="readOnly" data-slot="data-mode-pill"
                class="rounded-[5px] px-2.5 py-1 text-[11.5px] transition-colors"
                :class="databaseConfiguration.data_source_mode === 'demo' ? 'bg-card font-semibold text-foreground shadow-xs' : 'font-medium text-muted-foreground hover:text-foreground'"
                :aria-pressed="databaseConfiguration.data_source_mode === 'demo'"
                @click="setDataMode('demo')"
              >
                演示
              </button>
              <button
                type="button"
                :disabled="readOnly" data-slot="data-mode-pill"
                class="rounded-[5px] px-2.5 py-1 text-[11.5px] transition-colors"
                :class="databaseConfiguration.data_source_mode === 'sqlserver' ? 'bg-card font-semibold text-foreground shadow-xs' : 'font-medium text-muted-foreground hover:text-foreground'"
                :aria-pressed="databaseConfiguration.data_source_mode === 'sqlserver'"
                @click="setDataMode('sqlserver')"
              >
                现场库
              </button>
            </div>
          </div>

          <Button size="sm" variant="outline" :disabled="readOnly || monitors.busy.value" @click="openMonitorDialog(null)">添加监控</Button>
          <Button size="sm" class="bg-foreground text-background hover:bg-foreground/90" :disabled="readOnly || extLoading || sourceBusy" @click="openSourceSheet(null)">
            <Plus class="size-3.5" />新增
          </Button>
        </div>
      </header>

      <div v-if="sourceActionError || extReadError || monitors.error.value" class="space-y-1.5 border-b border-border bg-(--home-err-soft) px-5 py-2.5 text-xs text-(--home-err-text)" role="alert">
        <p v-if="sourceActionError" class="m-0">{{ sourceActionError }}</p>
        <p v-if="extReadError" class="m-0">扩展数据源读取失败：{{ extReadError.message }} <button type="button" data-slot="inline-retry" class="ml-1 underline" @click="refetchSources()">重试</button></p>
        <p v-if="monitors.error.value" class="m-0">监控状态读取失败：{{ monitors.error.value }} <button type="button" data-slot="inline-retry" class="ml-1 underline" @click="monitors.load()">重试</button></p>
      </div>
      <div v-if="sourceActionMessage" class="border-b border-border bg-(--home-ok-soft) px-5 py-2.5 text-xs text-(--home-ok-text)" role="status">{{ sourceActionMessage }}</div>

      <div class="saved-connection-table overflow-x-auto">
        <table class="w-full table-fixed border-collapse text-[12.5px]" aria-label="业务连接参数">
          <colgroup>
            <col class="w-[27%]" />
            <col class="w-[10%]" />
            <col class="w-[31%]" />
            <col class="w-[11%]" />
            <col class="w-[8%]" />
            <col class="w-[13%]" />
          </colgroup>
          <thead>
            <tr class="border-b border-border text-left text-[11px] font-medium text-muted-foreground">
              <th class="px-4 py-2.5">名称 / 用途</th>
              <th class="px-3 py-2.5">类型</th>
              <th class="px-3 py-2.5">服务器 / 库名</th>
              <th class="px-3 py-2.5">可达状态</th>
              <th class="px-3 py-2.5">启用</th>
              <th class="px-4 py-2.5 text-right" aria-label="操作" />
            </tr>
          </thead>
          <tbody class="divide-y divide-border">
            <tr v-if="configurationLoading && !savedConnections.length">
              <td colspan="6" class="px-5 py-8 text-center text-xs text-muted-foreground">正在读取数据库配置…</td>
            </tr>

            <!-- 核心业务连接 -->
            <tr v-for="row in savedConnections" :key="row.key" class="transition-colors hover:bg-foreground/[0.025]">
              <td class="px-4 py-3 align-middle">
                <div class="flex min-w-0 items-center gap-1.5">
                  <strong class="truncate font-semibold text-foreground" :title="row.label">{{ row.label }}</strong>
                  <span class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[10px] font-medium text-muted-foreground">核心</span>
                </div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground" :title="coreScopeText(row.key)">{{ coreScopeText(row.key) }}</div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap text-muted-foreground">{{ row.engine }}</td>
              <td class="px-3 py-3 align-middle">
                <div class="system-code truncate text-foreground/85" :title="row.profile.host ? `${row.profile.host}:${row.profile.port}` : '--'">{{ row.profile.host ? `${row.profile.host}:${row.profile.port}` : '--' }}</div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground" :title="`${row.profile.database || '--'}${row.profile.username ? ` · ${row.profile.username}` : ''}`">
                  {{ row.profile.database || '--' }}<template v-if="row.profile.username"> · {{ row.profile.username }}</template>
                </div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <span
                  class="inline-flex items-center gap-1.5 text-[12px]"
                  :class="reachTextClass(monitors.reachOf(monitors.matchEndpoint(row.profile.host, row.profile.port)))"
                >
                  <span class="size-[6px] rounded-full" :class="reachDotClass(monitors.reachOf(monitors.matchEndpoint(row.profile.host, row.profile.port)))" aria-hidden="true" />
                  {{ MONITOR_REACH_LABELS[monitors.reachOf(monitors.matchEndpoint(row.profile.host, row.profile.port))] }}
                </span>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <span v-if="coreEnabled(row.key) === null" class="text-[12px] text-muted-foreground">常驻</span>
                <Switch
                  v-else
                  :model-value="Boolean(coreEnabled(row.key))"
                  :disabled="readOnly || configurationSaving"
                  :aria-label="`启用${row.label}`"
                  class="db-switch"
                  @update:model-value="val => setCoreEnabled(row.key, val)"
                />
              </td>
              <td class="px-4 py-3 text-right align-middle whitespace-nowrap">
                <Button size="sm" variant="outline" :disabled="readOnly || configurationSaving" @click="openCoreEditor(row.key)">编辑</Button>
              </td>
            </tr>

            <!-- 独立焊接库（当切割配置接口未内联返回 welding 时自动补充） -->
            <tr v-if="separateWelding" class="transition-colors hover:bg-foreground/[0.025]">
              <td class="px-4 py-3 align-middle">
                <div class="flex min-w-0 items-center gap-1.5">
                  <strong class="truncate font-semibold text-foreground" :title="weldingLine?.name || '小组立焊接线'">{{ weldingLine?.name || '小组立焊接线' }}</strong>
                  <span class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[10px] font-medium text-muted-foreground">核心</span>
                </div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground">焊接生产数据 · 独立只读连接</div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap text-muted-foreground">MySQL</td>
              <td class="px-3 py-3 align-middle">
                <div class="system-code truncate text-foreground/85" :title="separateWelding.host ? `${separateWelding.host}:${separateWelding.port}` : '--'">{{ separateWelding.host ? `${separateWelding.host}:${separateWelding.port}` : '--' }}</div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground" :title="`${separateWelding.database || '--'}${separateWelding.username ? ` · ${separateWelding.username}` : ''}`">
                  {{ separateWelding.database || '--' }}<template v-if="separateWelding.username"> · {{ separateWelding.username }}</template>
                </div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <span
                  class="inline-flex items-center gap-1.5 text-[12px]"
                  :class="reachTextClass(monitors.reachOf(monitors.matchEndpoint(separateWelding.host, separateWelding.port)))"
                >
                  <span class="size-[6px] rounded-full" :class="reachDotClass(monitors.reachOf(monitors.matchEndpoint(separateWelding.host, separateWelding.port)))" aria-hidden="true" />
                  {{ MONITOR_REACH_LABELS[monitors.reachOf(monitors.matchEndpoint(separateWelding.host, separateWelding.port))] }}
                </span>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <Switch
                  :model-value="separateWelding.enabled"
                  :disabled="readOnly || weldingSaving"
                  :aria-label="`启用${weldingLine?.name || '小组立焊接线'}`"
                  class="db-switch"
                  @update:model-value="toggleSeparateWelding"
                />
              </td>
              <td class="px-4 py-3 text-right align-middle whitespace-nowrap">
                <Button size="sm" variant="outline" :disabled="readOnly || weldingSaving" @click="openSeparateWeldingEditor">编辑</Button>
              </td>
            </tr>

            <!-- 扩展数据源 -->
            <tr v-for="row in visibleExtSources" :key="`ext:${row.id}`" class="transition-colors hover:bg-foreground/[0.025]">
              <td class="px-4 py-3 align-middle">
                <div class="flex min-w-0 items-center gap-1.5">
                  <strong class="truncate font-semibold text-foreground" :title="row.name">{{ row.name }}</strong>
                  <span class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[10px] font-medium text-muted-foreground">扩展</span>
                </div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground" :title="`${row.id} · ${row.references.length ? row.references.join('、') : '暂未引用'}`">
                  <span class="system-code">{{ row.id }}</span> · {{ row.references.length ? row.references.join('、') : '暂未引用' }}
                </div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap text-muted-foreground">{{ row.engine === 'mysql' ? 'MySQL' : 'SQL Server' }}</td>
              <td class="px-3 py-3 align-middle">
                <div class="system-code truncate text-foreground/85" :title="`${row.host}:${row.port}`">{{ row.host }}:{{ row.port }}</div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground" :title="row.database">{{ row.database }}</div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <span
                  class="inline-flex items-center gap-1.5 text-[12px]"
                  :class="reachTextClass(monitors.reachOf(monitors.matchEndpoint(row.host, row.port)))"
                >
                  <span class="size-[6px] rounded-full" :class="reachDotClass(monitors.reachOf(monitors.matchEndpoint(row.host, row.port)))" aria-hidden="true" />
                  {{ MONITOR_REACH_LABELS[monitors.reachOf(monitors.matchEndpoint(row.host, row.port))] }}
                </span>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <Switch
                  :model-value="row.enabled"
                  :disabled="readOnly || sourceBusy"
                  :aria-label="`启用${row.name}`"
                  class="db-switch"
                  @update:model-value="val => toggleExtSource(row, val)"
                />
              </td>
              <td class="px-4 py-3 text-right align-middle whitespace-nowrap">
                <div class="inline-flex items-center gap-1">
                  <Button size="sm" variant="outline" :disabled="readOnly || sourceBusy" @click="openSourceSheet(row)">编辑</Button>
                  <DropdownMenu>
                    <DropdownMenuTrigger :disabled="readOnly" as-child>
                      <Button size="icon-sm" variant="ghost" :aria-label="`${row.name}更多操作`">
                        <MoreHorizontal class="size-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem :disabled="readOnly || sourceBusy" @select="testExtSource(row)">测试连接</DropdownMenuItem>
                      <DropdownMenuItem
                        :disabled="readOnly || sourceBusy || row.references.length > 0"
                        class="text-destructive focus:text-destructive"
                        @select="removeExtSource(row)"
                      >
                        删除数据源
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              </td>
            </tr>

            <!-- 未匹配上任何数据源的独立 TCP 监控目标 -->
            <tr v-for="row in standaloneMonitors" :key="`mon:${row.monitor_id}`" class="transition-colors hover:bg-foreground/[0.025]">
              <td class="px-4 py-3 align-middle">
                <div class="flex min-w-0 items-center gap-1.5">
                  <strong class="truncate font-semibold text-foreground" :title="row.name">{{ row.name }}</strong>
                  <span class="shrink-0 rounded-[4px] bg-(--home-weld-soft) px-1.5 py-[1px] text-[10px] font-medium text-(--home-weld-text)">仅监控</span>
                </div>
                <div class="mt-0.5 truncate text-[11.5px] text-muted-foreground">独立端口探针（未接入业务）</div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap text-muted-foreground">TCP</td>
              <td class="px-3 py-3 align-middle">
                <div class="system-code truncate text-foreground/85" :title="`${row.ip}:${row.port}`">{{ row.ip }}:{{ row.port }}</div>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <span class="inline-flex items-center gap-1.5 text-[12px]" :class="reachTextClass(monitors.reachOf(row))">
                  <span class="size-[6px] rounded-full" :class="reachDotClass(monitors.reachOf(row))" aria-hidden="true" />
                  {{ MONITOR_REACH_LABELS[monitors.reachOf(row)] }}
                </span>
              </td>
              <td class="px-3 py-3 align-middle whitespace-nowrap">
                <Switch
                  :model-value="row.enabled"
                  :disabled="readOnly || monitors.busy.value"
                  :aria-label="`启用监控${row.name}`"
                  class="db-switch"
                  @update:model-value="val => toggleMonitor(row, val)"
                />
              </td>
              <td class="px-4 py-3 text-right align-middle whitespace-nowrap">
                <div class="inline-flex items-center gap-1">
                  <Button size="sm" variant="outline" :disabled="readOnly || monitors.busy.value" @click="openMonitorDialog(row)">编辑</Button>
                  <DropdownMenu>
                    <DropdownMenuTrigger :disabled="readOnly" as-child>
                      <Button size="icon-sm" variant="ghost" :aria-label="`${row.name}更多操作`">
                        <MoreHorizontal class="size-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem
                        :disabled="readOnly || monitors.busy.value"
                        class="text-destructive focus:text-destructive"
                        @select="removeMonitor(row)"
                      >
                        删除监控
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 故障记录（平时平静一行，有故障自动展开） -->
      <DatabaseFaultStrip
        :incidents="monitors.incidents.value"
        :total="monitors.total.value"
        :page="monitors.page.value"
        :loading="monitors.loading.value"
        :timezone="monitors.timezone.value"
        :now="monitors.now.value"
        @page-change="monitors.load"
      />

      <!-- 条件出现的保存栏 -->
      <footer
        v-if="hasUnsavedChanges || configurationResult || (configurationError && !editor)"
        class="flex flex-wrap items-center justify-between gap-3 border-t border-border bg-muted/35 px-5 py-3"
      >
        <div class="text-xs">
          <span v-if="configurationError && !editor" class="text-(--home-err-text)" role="alert">{{ configurationError }}</span>
          <span v-else-if="configurationResult" class="text-(--home-ok-text)" role="status">{{ configurationResult.message }}</span>
          <span v-else class="text-muted-foreground">有未保存的连接模式或启用状态更改</span>
        </div>
        <Button
          v-if="hasUnsavedChanges"
          size="sm"
          class="bg-foreground text-background hover:bg-foreground/90"
          :disabled="readOnly || configurationSaving"
          :loading="configurationSaving"
          @click="saveConfiguration(weldingScope)"
        >
          {{ configurationSaving ? '正在保存' : '保存更改' }}
        </Button>
      </footer>
    </section>

    <!-- ② 缓存与魔盒 -->
    <div v-show="activeSection === 'runtime'" class="flex flex-col gap-4">
      <ReportCacheSettings />
      <MagicBoxSettings />
    </div>

    <!-- 核心连接编辑抽屉（内含就地“测试当前连接”） -->
    <AppSheet
      :model-value="Boolean(editor)"
      width="var(--database-drawer-width)"
      :dismiss-outside="false"
      :dismiss-escape="!configurationSaving"
      :title="editorTitle"
      :closable="!configurationSaving"
      @update:model-value="shown => { if (!shown) closeEditor() }"
    >
      <form v-if="editor" id="database-connection-form" class="space-y-4" @submit.prevent="saveEditor" @input.capture="editorDirty = true; editorTestMessage = ''; editorTestError = ''" @change.capture="editorDirty = true; editorTestMessage = ''; editorTestError = ''">
        <FieldSet v-if="editor.key !== 'welding'" class="grid grid-cols-1 gap-4 border-0 p-0 sm:grid-cols-[minmax(0,1fr)_110px]">
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" :disabled="configurationSaving" v-model.trim="editor.profile.host" :name="`${editor.key}_host`" autocomplete="off" spellcheck="false" placeholder="例如：10.0.0.20" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" :disabled="configurationSaving" v-model="editor.profile.port" :name="`${editor.key}_port`" inputmode="numeric" autocomplete="off" :min="1" :max="65535" @update:model-value="editorDirty = true" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">数据库名称</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.database" :name="`${editor.key}_database`" autocomplete="off" spellcheck="false" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">只读账号</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.username" :name="`${editor.key}_username`" autocomplete="off" spellcheck="false" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">密码</FieldLabel>
            <ActionInput :id="controlId" :disabled="configurationSaving" v-model="editor.profile.password" :name="`${editor.key}_password`" type="password" autocomplete="new-password" :placeholder="editor.profile.password_configured ? '连接未变可留空，变更后请重填' : '请输入只读密码'" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">ODBC 驱动</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.driver" :name="`${editor.key}_driver`" autocomplete="off" spellcheck="false" />
          </Field>
          <div class="flex flex-wrap gap-4 sm:col-span-2">
            <FieldLabel class="flex items-center gap-2"><Checkbox :disabled="configurationSaving" v-model="editor.profile.encrypt" :name="`${editor.key}_encrypt`" @update:model-value="editorDirty = true" /><span>加密连接</span></FieldLabel>
            <FieldLabel class="flex items-center gap-2"><Checkbox :disabled="configurationSaving" v-model="editor.profile.trust_server_certificate" :name="`${editor.key}_trust_certificate`" @update:model-value="editorDirty = true" /><span>信任服务器证书</span></FieldLabel>
          </div>
        </FieldSet>
        <FieldSet v-else class="grid grid-cols-1 gap-4 border-0 p-0 sm:grid-cols-[minmax(0,1fr)_110px]">
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" :disabled="configurationSaving" v-model.trim="editor.profile.host" name="weld_host" autocomplete="off" :required="editor.profile.enabled" placeholder="例如 10.147.1.21" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">实际端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" :disabled="configurationSaving" v-model="editor.profile.port" name="weld_port" :min="1" :max="65535" @update:model-value="editorDirty = true" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">数据库</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.database" name="weld_database" :required="editor.profile.enabled" autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">只读账号</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.username" name="weld_username" :required="editor.profile.enabled" autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">密码</FieldLabel>
            <ActionInput :id="controlId" :disabled="configurationSaving" v-model="editor.profile.password" name="weld_password" type="password" :required="editor.profile.enabled && !editor.profile.password_configured" autocomplete="new-password" :placeholder="editor.profile.password_configured ? '连接未变可留空，变更后请重填' : '请输入只读密码'" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">生产时区</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.timezone" name="weld_timezone" autocomplete="off" />
          </Field>
        </FieldSet>
        <p v-if="editorTestMessage" class="m-0 rounded-lg bg-(--home-ok-soft) px-3 py-2 text-xs text-(--home-ok-text)" role="status">{{ editorTestMessage }}</p>
        <p v-if="editorTestError || configurationError" class="m-0 rounded-lg bg-(--home-err-soft) px-3 py-2 text-xs text-(--home-err-text)" role="alert">{{ editorTestError || configurationError }}</p>
      </form>
      <template #footer>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <Button variant="outline" :disabled="configurationSaving || editorTesting" :loading="editorTesting" @click="testEditorConnection">测试当前连接</Button>
          <div class="flex items-center gap-2">
            <Button variant="outline" :disabled="configurationSaving" @click="closeEditor">取消</Button>
            <Button type="submit" form="database-connection-form" class="bg-foreground text-background hover:bg-foreground/90" :disabled="configurationSaving" :loading="configurationSaving">保存连接参数</Button>
          </div>
        </div>
      </template>
    </AppSheet>

    <!-- 临时连接测试抽屉 -->
    <AppSheet :model-value="testDrawerOpen" width="var(--database-drawer-width)" title="临时只读连接测试" :closable="!testing" @update:model-value="val => { testDrawerOpen = val }">
      <p class="mb-4 text-xs text-muted-foreground">只读探活（SELECT 1）；凭据仅用于本次测试，不会被保存。</p>
      <div class="mb-4">
        <Field v-slot="{ controlId }" class="grid gap-1.5">
          <FieldLabel :for="controlId">数据库类型</FieldLabel>
          <AppSelect :id="controlId" v-model="testSource" :disabled="testing" name="test_source">
            <option value="sqlserver">SQL Server</option>
            <option value="welding">小组立焊接线 · MySQL</option>
          </AppSelect>
        </Field>
      </div>
      <form id="temp-connection-test-form" class="connection-form space-y-4" @submit.prevent="runConnectionTest">
        <div class="grid grid-cols-1 gap-4 sm:grid-cols-[minmax(0,1fr)_110px]">
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" v-model="activeTestConnection.host" :disabled="testing" name="test_host" required placeholder="例如：192.168.1.20" autocomplete="off" spellcheck="false" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" v-model="activeTestConnection.port" :disabled="testing" name="test_port" inputmode="numeric" autocomplete="off" :min="1" :max="65535" required />
          </Field>
        </div>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">数据库名称</FieldLabel>
          <Input :id="controlId" v-model="activeTestConnection.database" :disabled="testing" name="test_database" required autocomplete="off" spellcheck="false" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">只读账号</FieldLabel>
          <Input :id="controlId" v-model="activeTestConnection.username" :disabled="testing" name="test_username" required autocomplete="username" spellcheck="false" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">密码</FieldLabel>
          <ActionInput :id="controlId" v-model="activeTestConnection.password" :disabled="testing" name="test_password" type="password" :required="!testIsWelding || !databaseConfiguration?.welding?.password_configured" :placeholder="testIsWelding && databaseConfiguration?.welding?.password_configured ? '连接未变可留空，变更后请重填' : ''" autocomplete="current-password" />
        </Field>
        <Field v-if="testIsWelding" v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">生产时区</FieldLabel>
          <Input :id="controlId" v-model.trim="weldingConnection.timezone" :disabled="testing" name="test_timezone" required autocomplete="off" spellcheck="false" />
        </Field>
        <Field v-else v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">ODBC 驱动</FieldLabel>
          <Input :id="controlId" v-model="connection.driver" :disabled="testing" name="test_driver" required autocomplete="off" spellcheck="false" />
        </Field>
        <div v-if="!testIsWelding" class="flex flex-wrap gap-4">
          <FieldLabel class="flex items-center gap-2"><Checkbox v-model="connection.encrypt" :disabled="testing" name="test_encrypt" /><span>加密连接</span></FieldLabel>
          <FieldLabel class="flex items-center gap-2"><Checkbox v-model="connection.trust_server_certificate" :disabled="testing" name="test_trust_certificate" /><span>信任服务器证书</span></FieldLabel>
        </div>
      </form>
      <div v-if="testResult" class="mt-4 rounded-lg bg-(--home-ok-soft) px-3 py-2 text-xs text-(--home-ok-text)" role="status" aria-live="polite">
        <strong>连接成功</strong> · {{ testResult.database }} · {{ formatCell(testResult.elapsed_ms) }} ms · 凭据未保存
      </div>
      <p v-if="testResult?.message" class="mt-2 text-xs text-muted-foreground">{{ testResult.message }}</p>
      <div v-if="testError" class="mt-4 rounded-lg bg-(--home-err-soft) px-3 py-2 text-xs text-(--home-err-text)" role="alert">
        <strong>连接失败</strong> · {{ testError }}，请核对地址、账号和网络后重试。
      </div>
      <template #footer>
        <div class="flex justify-end gap-2">
          <Button variant="outline" :disabled="testing" @click="testDrawerOpen = false">关闭</Button>
          <Button type="submit" form="temp-connection-test-form" class="bg-foreground text-background hover:bg-foreground/90" :disabled="testing" :loading="testing">{{ testing ? '正在测试' : '测试连接' }}</Button>
        </div>
      </template>
    </AppSheet>

    <!-- 扩展数据源抽屉 -->
    <DatabaseSourceSheet v-model:open="sourceSheetOpen" :source="editingSource" @saved="handleSourceSaved" />

    <!-- 监控目标弹窗 -->
    <DatabaseMonitorDialog v-model:open="monitorDialogOpen" :target="editingMonitor" :busy="monitors.busy.value" :error="monitorDialogError" @save="saveMonitor" />

    <!-- 独立焊接库编辑抽屉 -->
    <AppSheet
      :model-value="Boolean(separateWeldingEditor)"
      width="var(--database-drawer-width)"
      :dismiss-outside="false"
      :dismiss-escape="!weldingSaving"
      :title="`编辑${weldingLine?.name || '小组立焊接线'}`"
      :closable="!weldingSaving"
      @update:model-value="shown => { if (!shown) separateWeldingEditor = null }"
    >
      <form v-if="separateWeldingEditor" id="separate-welding-form" class="space-y-4" @submit.prevent="saveSeparateWelding" @input.capture="separateWeldingDirty = true; separateWeldingTestMsg = ''; separateWeldingTestErr = ''" @change.capture="separateWeldingDirty = true; separateWeldingTestMsg = ''; separateWeldingTestErr = ''">
        <FieldSet class="grid grid-cols-1 gap-4 border-0 p-0 sm:grid-cols-[minmax(0,1fr)_110px]">
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" :disabled="weldingSaving" v-model.trim="separateWeldingEditor.host" name="sep_weld_host" autocomplete="off" :required="separateWeldingEditor.enabled" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">实际端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" :disabled="weldingSaving" v-model="separateWeldingEditor.port" name="sep_weld_port" :min="1" :max="65535" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">数据库</FieldLabel>
            <Input :id="controlId" :disabled="weldingSaving" v-model.trim="separateWeldingEditor.database" name="sep_weld_database" :required="separateWeldingEditor.enabled" autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">只读账号</FieldLabel>
            <Input :id="controlId" :disabled="weldingSaving" v-model.trim="separateWeldingEditor.username" name="sep_weld_username" :required="separateWeldingEditor.enabled" autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">密码</FieldLabel>
            <ActionInput
              :id="controlId"
              :disabled="weldingSaving"
              :model-value="separateWeldingEditor.password ?? ''"
              name="sep_weld_password"
              type="password"
              autocomplete="new-password"
              :required="separateWeldingEditor.enabled && !separateWelding?.password_configured"
              :placeholder="separateWelding?.password_configured ? '连接未变可留空，变更后请重填' : '请输入只读密码'"
              @update:model-value="val => { if (separateWeldingEditor) separateWeldingEditor.password = String(val) || null }"
            />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">生产时区</FieldLabel>
            <Input :id="controlId" :disabled="weldingSaving" v-model.trim="separateWeldingEditor.timezone" name="sep_weld_timezone" autocomplete="off" />
          </Field>
        </FieldSet>
        <p v-if="separateWeldingTestMsg" class="m-0 rounded-lg bg-(--home-ok-soft) px-3 py-2 text-xs text-(--home-ok-text)" role="status">{{ separateWeldingTestMsg }}</p>
        <p v-if="separateWeldingTestErr" class="m-0 rounded-lg bg-(--home-err-soft) px-3 py-2 text-xs text-(--home-err-text)" role="alert">{{ separateWeldingTestErr }}</p>
      </form>
      <template #footer>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <Button variant="outline" :disabled="weldingSaving || separateWeldingTesting" :loading="separateWeldingTesting" @click="testSeparateWelding">测试当前连接</Button>
          <div class="flex items-center gap-2">
            <Button variant="outline" :disabled="weldingSaving" @click="separateWeldingEditor = null">取消</Button>
            <Button type="submit" form="separate-welding-form" class="bg-foreground text-background hover:bg-foreground/90" :disabled="weldingSaving" :loading="weldingSaving">保存连接参数</Button>
          </div>
        </div>
      </template>
    </AppSheet>
  </div>
</template>

<style scoped>
.db-switch[data-state='unchecked'] {
  background: light-dark(#e4e4e7, #323238);
}
.db-switch[data-state='checked'] {
  background: light-dark(#18181b, #10b981);
}
.db-switch :deep([data-slot='switch-thumb']) {
  background: light-dark(#ffffff, #a1a1aa);
}
.db-switch[data-state='checked'] :deep([data-slot='switch-thumb']) {
  background: #ffffff;
}
</style>
