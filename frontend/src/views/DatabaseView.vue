<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'

import type { ConnectionTestResult, DatabaseConfiguration, DatabaseSource, DatabaseStatus, SaveResult, SqlConnection, WeldingConnection } from '../types/configuration'

import { toError } from '../utils/errors'
import { getProductionLines, saveProductionLines } from '../api/devices'
import { setDeviceCatalog } from '../api/deviceContext'
import { useConfirm } from '../composables/useConfirm'
import { selectedLineType } from '../utils/productionLines.ts'
import { computed, onMounted, reactive, ref, useTemplateRef, watch } from 'vue'
import { getDatabaseConfiguration, getDatabaseStatus, saveDatabaseConfiguration, testDatabaseConnection, testWeldingConnection, saveWeldingConfiguration } from '../api/configuration.ts'
import { deviceSelection, loadDevices } from '../state/devices.ts'
import { formatChineseDateTime, formatTableDateValue } from '../utils/dateDisplay.ts'
import ManagementPageHero from '../components/ManagementPageHero.vue'
import AppReportTable from '../components/AppReportTable.vue'
import { NButton, NCheckbox, NInput, NInputNumber, NDrawer, NDrawerContent, NTag } from 'naive-ui'
import DatabaseSourcesPanel from '../components/DatabaseSourcesPanel.vue'
import ReportCacheSettings from '../components/ReportCacheSettings.vue'
import MagicBoxSettings from '../components/MagicBoxSettings.vue'
import { useUnsavedChanges } from '../composables/useUnsavedChanges.ts'

const status = ref<DatabaseStatus | null>(null)
const statusError = ref('')
const statusLoading = ref(true)
const statusReadAt = ref('')
const statusSection = useTemplateRef<HTMLElement>('statusSection')
let statusRequest = 0
const databaseConfiguration = ref<DatabaseConfiguration | null>(null)
const configurationLoading = ref(false)
const configurationSaving = ref(false)
const configurationError = ref('')
const configurationResult = ref<SaveResult | null>(null)
const testing = ref(false)
const testResult = ref<ConnectionTestResult | null>(null)
const testError = ref('')
const configurationLine = ref('')
const testSection = ref<HTMLElement | null>(null)
const configurationLines = computed(() => deviceSelection.items.filter(line => line.type !== 'profile_cutting'))
const canAddCutter03 = computed(() => configurationLines.value.some(line =>
  line.type === 'cutting' && line.id === 'Cutter02' && line.enabled) &&
  !deviceSelection.items.some(line => line.id.toLowerCase() === 'cutter03' || line.machine_no?.toLowerCase() === 'cutter03'))
const confirm = useConfirm()
const registrationMessage = ref('')
const registrationError = ref('')

async function addCutter03() {
  if (configurationSaving.value || !canAddCutter03.value) return
  configurationSaving.value = true
  registrationMessage.value = registrationError.value = ''
  try {
    const { catalog, revision } = await getProductionLines()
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
    catalog.lines.splice(index + 1, 0, {
      id: 'Cutter03', name: '40KW切割机', type: 'cutting', enabled: true, source_key: source.source_key,
      device_id: 'Cutter03', machine_no: 'Cutter03', production_line_id: 'Cutter03', timezone: source.timezone,
      alarm: { start_at: '2026-10-12 00:00:00' }, energy: null,
    })
    setDeviceCatalog(await saveProductionLines(catalog, revision))
    registrationMessage.value = '40KW切割机已加入目录，配置生效后可从切割菜单进入。'
  } catch (caught) {
    registrationError.value = toError(caught).message
  } finally {
    configurationSaving.value = false
  }
}

let configurationRequest = 0
const weldingScope = computed(() => selectedLineType(deviceSelection.items, configurationLine.value) === 'welding')
const testSource = ref('sqlserver')
const testIsWelding = computed(() => testSource.value === 'welding')
const dataSources = computed(() => status.value?.data_sources || [])
const unknownStatus = computed(() => statusLoading.value ? '正在检查' : '状态未知')
const connectionStatus = computed(() => {
  if (weldingScope.value) {
    if (!databaseConfiguration.value) return configurationLoading.value ? '正在检查' : '状态未知'
    return databaseConfiguration.value.welding?.password_configured ? '焊接参数已配置' : '等待配置'
  }
  if (statusError.value) return '状态读取失败'
  if (!status.value) return unknownStatus.value
  return status.value.connection_configured ? '只读连接已配置' : '等待配置'
})
const hasUnsavedChanges = ref(false)
type ConnectionEditor = { key: DatabaseSource; profile: SqlConnection } | { key: 'welding'; profile: WeldingConnection }
const editor = ref<ConnectionEditor | null>(null)
const editorDirty = ref(false)
const canDiscard = useUnsavedChanges(
  computed(() => hasUnsavedChanges.value || editorDirty.value),
  '离开将丢弃未保存的数据库连接参数。',
  configurationSaving,
)

const configurationSources: { key: DatabaseSource; label: string; description: string }[] = [
  { key: 'production', label: '生产报表库', description: '当前切割产线绑定的数据源 · dbo.task 等生产数据' },
  { key: 'worker', label: '工人 HR 库', description: 'WORKER_SOURCE_KEY · dbo.HRbase_userInfo' },
  { key: 'file', label: '切割文件库', description: 'FILE_SOURCE_KEY · PDM 文件索引/内容' },
]
const savedConnections = computed(() => {
  const configuration = databaseConfiguration.value
  if (!configuration) return []
  return [
    ...(!weldingScope.value ? configurationSources.map(source => ({ ...source, engine: 'SQL Server', profile: configuration[source.key] })) : []),
    ...(configuration.welding ? [{ key: 'welding' as const, label: '小组立焊接线', description: '焊接生产数据 · 独立只读连接', engine: 'MySQL', profile: configuration.welding }] : []),
  ]
})
const connectionColumns = [
  { key: 'c1', title: '业务用途', align: 'left' },
  { key: 'c2', title: '数据库类型', align: 'left' },
  { key: 'c3', title: '服务器', align: 'left' },
  { key: 'c4', title: '数据库', align: 'left' },
  { key: 'c5', title: '只读账号', align: 'left' },
  { key: 'c6', title: '密码', align: 'center' },
  { key: 'c7', title: '操作', align: 'center', ellipsis: false },
] as const
const editorTitle = computed(() => `编辑${savedConnections.value.find(source => source.key === editor.value?.key)?.label || '连接参数'}`)

const connection = reactive({
  host: '',
  port: 1433,
  database: '',
  username: '',
  password: '',
  driver: 'ODBC Driver 18 for SQL Server',
  encrypt: true,
  trust_server_certificate: true,
})
const weldingConnection = reactive({ host: '', port: 3306, database: 'weld_production_data', username: '', password: '', timezone: 'Asia/Shanghai' })
const activeTestConnection = computed(() => testIsWelding.value ? weldingConnection : connection)
watch(configurationLine, () => {
  editor.value = null
  editorDirty.value = false
  hasUnsavedChanges.value = false
  databaseConfiguration.value = null
  configurationResult.value = null
  testResult.value = null
  testError.value = ''
  testSource.value = weldingScope.value ? 'welding' : 'sqlserver'
  if (configurationLine.value) { loadConfiguration().catch(reportAsyncError); loadStatus().catch(reportAsyncError) }
})
let testRevision = 0
watch(() => ({ ...activeTestConnection.value }), () => {
  testRevision += 1
  testResult.value = null
  testError.value = ''
}, { flush: 'sync' })

const sourceLabels: Record<string, string> = { demo: '演示数据', sqlserver: 'SQL Server' }
const sourceName = computed(() => status.value ? sourceLabels[status.value.mode] || '状态未知' : unknownStatus.value)
const sourceDescription = computed(() => {
  if (status.value?.mode === 'sqlserver') return '生产查询模式'
  return '尚未连接生产库'
})
function formatCell(value: unknown) {
  if (value === null || value === undefined || value === '') return '--'
  if (typeof value === 'number') return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 }).format(value)
  return formatTableDateValue(value)
}

async function loadStatus() {
  const line = configurationLine.value
  const current = ++statusRequest
  const revision = testRevision
  statusLoading.value = true
  try {
    const result = await getDatabaseStatus()
    if (current !== statusRequest) return
    status.value = result
    statusError.value = ''
    statusReadAt.value = formatChineseDateTime(new Date(), '--', 'Asia/Shanghai')
    if (line !== configurationLine.value || revision !== testRevision) return
    connection.driver = status.value.driver
    connection.host = status.value.configured_host || ''
    connection.database = status.value.configured_database || ''
  } catch (caught) {
    const exception = toError(caught)
    if (current === statusRequest) statusError.value = exception.message
  } finally {
    if (current === statusRequest) statusLoading.value = false
  }
}

async function retryStatus() {
  if (statusLoading.value) return
  await loadStatus()
  if (!statusError.value) statusSection.value?.focus()
}

async function loadConfiguration() {
  const line = configurationLine.value
  const sequence = ++configurationRequest
  configurationLoading.value = true
  configurationError.value = ''
  try {
    const result = await getDatabaseConfiguration(line)
    if (line !== configurationLine.value || sequence !== configurationRequest) return
    databaseConfiguration.value = result
    for (const source of configurationSources) {
      databaseConfiguration.value[source.key].password = ''
    }
    if (databaseConfiguration.value.welding) {
      databaseConfiguration.value.welding.password = ''
      for (const key of Object.keys(weldingConnection)) Object.assign(weldingConnection, { [key]: databaseConfiguration.value.welding[key as keyof WeldingConnection] })
    }
    hasUnsavedChanges.value = false
  } catch (caught) {
    const exception = toError(caught)
    if (line === configurationLine.value && sequence === configurationRequest) configurationError.value = exception.message
  } finally {
    if (line === configurationLine.value && sequence === configurationRequest) configurationLoading.value = false
  }
}

function editConnection(key: DatabaseSource | 'welding') {
  const configuration = databaseConfiguration.value
  if (!configuration || configurationSaving.value || editor.value) return
  if (key === 'welding') {
    if (!configuration.welding) return
    editor.value = { key, profile: { ...configuration.welding, password: '' } }
  } else editor.value = { key, profile: { ...configuration[key], password: '' } }
  editorDirty.value = false
  configurationError.value = ''
}

async function closeEditor() {
  if (!editor.value || !await canDiscard('关闭将丢弃未保存的连接参数。', editorDirty.value)) return
  editor.value = null
  editorDirty.value = false
}

async function saveEditor() {
  if (!editor.value || configurationSaving.value) return
  if (await saveConfiguration(editor.value.key === 'welding', editor.value)) {
    editor.value = null
    editorDirty.value = false
  }
}

async function saveConfiguration(weldingOnly = false, edited: ConnectionEditor | null = null) {
  if (configurationSaving.value) return false
  const line = configurationLine.value
  const keepSharedDraft = weldingOnly && !weldingScope.value && hasUnsavedChanges.value
  configurationSaving.value = true
  configurationError.value = ''
  configurationResult.value = null
  const currentConfiguration = () => databaseConfiguration.value
  try {
    const settings = currentConfiguration()
    if (!settings) return false
    const weldingProfile = edited?.key === 'welding' ? edited.profile : settings.welding
    const payload: DatabaseConfiguration = {
      production: settings.production, worker: settings.worker, file: settings.file,
      data_source_mode: settings.data_source_mode,
      worker_database_auth_enabled: settings.worker_database_auth_enabled,
      file_database_enabled: settings.file_database_enabled,
      welding: weldingProfile ? { ...weldingProfile, password: weldingProfile.password || null } : null,
    }
    for (const source of configurationSources) {
      const value = edited && edited.key === source.key ? edited.profile : settings[source.key]
      payload[source.key] = {
        host: value.host,
        port: value.port,
        database: value.database,
        username: value.username,
        password: value.password || null,
        driver: value.driver,
        encrypt: value.encrypt,
        trust_server_certificate: value.trust_server_certificate,
      }
    }
    const result = weldingOnly && payload.welding ? await saveWeldingConfiguration(payload.welding, line) : await saveDatabaseConfiguration(payload, line)
    const saved = currentConfiguration()
    if (!saved || line !== configurationLine.value) return false
    configurationResult.value = result
    for (const source of configurationSources) {
      const value = saved[source.key]
      if (value.password) value.password_configured = true
      value.password = ''
    }
    hasUnsavedChanges.value = false
    await Promise.all([loadStatus(), loadConfiguration()])
    const reloaded = currentConfiguration()
    if (keepSharedDraft && reloaded && line === configurationLine.value) {
      Object.assign(reloaded, {
        data_source_mode: payload.data_source_mode,
        worker_database_auth_enabled: payload.worker_database_auth_enabled,
        file_database_enabled: payload.file_database_enabled,
      })
      hasUnsavedChanges.value = true
    }
    await loadDevices({ force: true })
    return true
  } catch (caught) {
    const exception = toError(caught)
    if (line === configurationLine.value) configurationError.value = exception.message
    return false
  } finally {
    configurationSaving.value = false
  }
}

async function runConnectionTest() {
  if (testing.value) return
  const line = configurationLine.value
  const welding = testIsWelding.value
  const revision = testRevision
  const isCurrent = () => line === configurationLine.value && welding === testIsWelding.value && revision === testRevision
  const weldingProfile = { ...weldingConnection }
  const sqlProfile = { ...connection }
  testing.value = true
  testResult.value = null
  testError.value = ''
  try {
    const result = welding
      ? { ...await testWeldingConnection({ ...weldingProfile, password: weldingProfile.password || null }, line), database: weldingProfile.database }
      : await testDatabaseConnection(sqlProfile, line)
    if (isCurrent()) testResult.value = result
  } catch (caught) {
    const exception = toError(caught)
    if (isCurrent()) testError.value = exception.message
  } finally {
    testing.value = false
  }
}

onMounted(async () => {
  await loadDevices({ includeLines: true })
  configurationLine.value = (configurationLines.value.find(line => line.type === 'cutting') ?? configurationLines.value.at(0))?.id || ''
  if (!configurationLine.value) loadStatus().catch(reportAsyncError)
})
async function selectConfigurationLine(id: string) {
  if (id === configurationLine.value || configurationSaving.value || testing.value) return
  if (!await canDiscard('切换配置对象将丢弃未保存的数据库连接参数。')) return
  configurationLine.value = id
}
</script>

<template>
  <div class="management-page database-page">
  <ManagementPageHero title="数据库配置">
    <template #actions><NButton text type="primary" @click="testSection?.focus()">定位连接测试</NButton><NTag size="small" :bordered="false" type="info">{{ connectionStatus }}</NTag></template>
  </ManagementPageHero>

  <section class="panel saved-database-config">
    <div class="configuration-target"><label for="configuration-line">配置对象</label>
      <AppSelect id="configuration-line" :model-value="configurationLine" :disabled="configurationSaving || testing" aria-label="配置对象" @update:model-value="selectConfigurationLine">
        <option v-for="line in configurationLines" :key="line.id" :value="line.id">{{ line.name }}</option>
      </AppSelect>
      <NButton v-if="canAddCutter03" size="small" :disabled="configurationLoading || configurationSaving || testing || hasUnsavedChanges || editorDirty" @click="addCutter03">接入 40KW切割机</NButton>
      <span>共享连接修改会影响全部引用产线</span>
    </div>
    <div v-if="registrationMessage" class="inline-result success" role="status">{{ registrationMessage }}</div>
    <div v-if="registrationError" class="inline-result error" role="alert">{{ registrationError }}</div>
    <div class="panel-title"><div><h2>连接参数</h2></div><p>保存后自动热加载 · 无需重启容器</p></div>
    <div v-if="configurationLoading" class="configuration-loading">正在读取数据库配置…</div>
    <p v-else-if="!configurationLine" role="status">{{ deviceSelection.error || '暂无可配置产线' }}</p>
    <form v-else-if="databaseConfiguration" :inert="configurationSaving" @submit.prevent="saveConfiguration(weldingScope)" @input.capture="hasUnsavedChanges = true" @change.capture="hasUnsavedChanges = true">
      <div class="configuration-switches">
        <template v-if="!weldingScope">
        <label><span>生产数据模式</span><AppSelect v-model="databaseConfiguration.data_source_mode" name="data_source_mode" @change="hasUnsavedChanges = true"><option value="demo">演示数据</option><option value="sqlserver">SQL Server</option></AppSelect></label>
        <NCheckbox v-model:checked="databaseConfiguration.worker_database_auth_enabled" name="worker_database_auth_enabled" @update:checked="hasUnsavedChanges = true" class="check-label"><span>启用工人 HR 库登录</span></NCheckbox>
        <NCheckbox v-model:checked="databaseConfiguration.file_database_enabled" name="file_database_enabled" @update:checked="hasUnsavedChanges = true" class="check-label"><span>启用切割文件库</span></NCheckbox>
        </template>
        <NCheckbox v-model:checked="databaseConfiguration.welding.enabled" name="weld_enabled" @update:checked="hasUnsavedChanges = true" v-if="databaseConfiguration.welding" class="check-label"><span>启用焊接产线</span></NCheckbox>
      </div>
      <div class="saved-connection-table">
        <AppReportTable :items="savedConnections" :columns="connectionColumns" :row-key="row => row.key" :paginate="false" aria-label="业务连接参数">
          <template #c1="{ row }"><strong :title="row.description">{{ row.label }}</strong></template>
          <template #c2="{ row }">{{ row.engine }}</template>
          <template #c3="{ row }">{{ row.profile.host ? `${row.profile.host}:${row.profile.port}` : '--' }}</template>
          <template #c4="{ row }">{{ row.profile.database || '--' }}</template>
          <template #c5="{ row }">{{ row.profile.username || '--' }}</template>
          <template #c6="{ row }"><NTag size="small" :type="row.profile.password_configured ? 'success' : 'default'">{{ row.profile.password_configured ? '已配置' : '未配置' }}</NTag></template>
          <template #c7="{ row }"><NButton attr-type="button" size="small" :disabled="configurationSaving" @click="editConnection(row.key)">编辑</NButton></template>
        </AppReportTable>
      </div>
      <div class="configuration-actions">
        <span>连接参数通过表格中的“编辑”修改；模式和启用状态修改后请保存。</span>
        <NButton class="primary" attr-type="submit" :disabled="configurationSaving" type="primary" :loading="configurationSaving">{{ configurationSaving ? '正在保存' : '保存数据库配置' }}</NButton>
      </div>
    </form>
    <div v-if="configurationResult" class="inline-result success" role="status" aria-live="polite"><strong>配置已写入</strong><span>{{ configurationResult.message }}</span></div>
    <div v-if="configurationError && !editor" class="inline-result error" role="alert"><strong>配置操作失败</strong><span>{{ configurationError }}，请检查连接参数后重试。</span></div>
  </section>

  <NDrawer :show="Boolean(editor)" width="var(--database-drawer-width)" :aria-label="editorTitle" :mask-closable="false" :close-on-esc="!configurationSaving" @update:show="shown => { if (!shown) closeEditor() }">
    <NDrawerContent :title="editorTitle" :closable="!configurationSaving">
    <form v-if="editor" id="database-connection-form" @submit.prevent="saveEditor" @input.capture="editorDirty = true" @change.capture="editorDirty = true">
      <fieldset v-if="editor.key !== 'welding'" class="connection-editor-fields">
          <label><span>服务器地址</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.host" :name="`${editor.key}_host`" autocomplete="off" spellcheck="false" placeholder="例如：10.0.0.20…" :input-props="{ 'name': `${editor.key}_host`, 'autocomplete': 'off', 'spellcheck': false }" /></label>
          <label><span>端口</span><NInputNumber :disabled="configurationSaving" v-model:value="editor.profile.port" :name="`${editor.key}_port`" inputmode="numeric" autocomplete="off" :min="1" :max="65535" :input-props="{ 'name': `${editor.key}_port`, 'inputmode': 'numeric', 'autocomplete': 'off' }" @update:value="editorDirty = true" :precision="0" /></label>
          <label><span>数据库名称</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.database" :name="`${editor.key}_database`" autocomplete="off" spellcheck="false" :input-props="{ 'name': `${editor.key}_database`, 'autocomplete': 'off', 'spellcheck': false }" /></label>
          <label><span>只读账号</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.username" :name="`${editor.key}_username`" autocomplete="off" spellcheck="false" :input-props="{ 'name': `${editor.key}_username`, 'autocomplete': 'off', 'spellcheck': false }" /></label>
          <label><span>密码</span><NInput :disabled="configurationSaving" v-model:value="editor.profile.password" :name="`${editor.key}_password`" type="password" show-password-on="click" autocomplete="new-password" :placeholder="editor.profile.password_configured ? '已配置，留空则保留原密码…' : '请输入只读密码…'" :input-props="{ 'name': `${editor.key}_password`, 'autocomplete': 'new-password' }" /></label>
          <label><span>ODBC 驱动</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.driver" :name="`${editor.key}_driver`" autocomplete="off" spellcheck="false" :input-props="{ 'name': `${editor.key}_driver`, 'autocomplete': 'off', 'spellcheck': false }" /></label>
          <div class="saved-connection-options"><NCheckbox :disabled="configurationSaving" v-model:checked="editor.profile.encrypt" :name="`${editor.key}_encrypt`" @update:checked="editorDirty = true" class="check-label"><span>加密连接</span></NCheckbox><NCheckbox :disabled="configurationSaving" v-model:checked="editor.profile.trust_server_certificate" :name="`${editor.key}_trust_certificate`" @update:checked="editorDirty = true" class="check-label"><span>信任服务器证书</span></NCheckbox></div>
      </fieldset>
      <fieldset v-else class="connection-editor-fields">
          <label><span>服务器地址</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.host" name="weld_host" autocomplete="off" :required="editor.profile.enabled" placeholder="请输入地址，例如 10.147.1.21" :input-props="{ 'name': 'weld_host', 'autocomplete': 'off', 'required': editor.profile.enabled }" /></label>
          <label><span>实际端口</span><NInputNumber :disabled="configurationSaving" v-model:value="editor.profile.port" name="weld_port" :min="1" :max="65535" :input-props="{ 'name': 'weld_port' }" @update:value="editorDirty = true" :precision="0" /></label>
          <label><span>数据库</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.database" name="weld_database" :required="editor.profile.enabled" autocomplete="off" :input-props="{ 'name': 'weld_database', 'required': editor.profile.enabled, 'autocomplete': 'off' }" /></label>
          <label><span>只读账号</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.username" name="weld_username" :required="editor.profile.enabled" autocomplete="off" :input-props="{ 'name': 'weld_username', 'required': editor.profile.enabled, 'autocomplete': 'off' }" /></label>
          <label><span>密码</span><NInput :disabled="configurationSaving" v-model:value="editor.profile.password" name="weld_password" type="password" show-password-on="click" :required="editor.profile.enabled && !editor.profile.password_configured" autocomplete="new-password" :placeholder="editor.profile.password_configured ? '已配置，留空保留原密码' : '请输入只读密码'" :input-props="{ 'name': 'weld_password', 'required': editor.profile.enabled && !editor.profile.password_configured, 'autocomplete': 'new-password' }" /></label>
          <label><span>生产时区</span><NInput :disabled="configurationSaving" v-model:value.trim="editor.profile.timezone" name="weld_timezone" autocomplete="off" :input-props="{ 'name': 'weld_timezone', 'autocomplete': 'off' }" /></label>
      </fieldset>
      <p v-if="configurationError" class="connection-editor-error" role="alert">{{ configurationError }}</p>
    </form>
    <template #footer>
      <div class="connection-editor-actions"><NButton :disabled="configurationSaving" @click="closeEditor">取消</NButton><NButton attr-type="submit" form="database-connection-form" type="primary" :disabled="configurationSaving" :loading="configurationSaving">保存连接参数</NButton></div>
    </template>
    </NDrawerContent>
  </NDrawer>

  <section class="panel database-sources-panel">
    <div class="panel-title"><div><h2>业务数据源</h2></div></div>
    <div class="database-source-list">
      <article v-for="source in dataSources" :key="source.source">
        <div><strong>{{ source.label }}</strong><span :class="source.enabled && source.configured ? 'ready' : 'muted'">{{ !source.enabled ? '未启用' : source.configured ? '已配置' : '配置不完整' }}</span></div>
        <dl><div><dt>服务器</dt><dd>{{ source.host ? `${source.host}:${source.port}` : '--' }}</dd></div><div><dt>数据库</dt><dd>{{ source.database || '--' }}</dd></div></dl>
      </article>
    </div>
  </section>

  <div v-if="statusError" class="global-error" role="alert">
    <strong>状态读取失败</strong>
    <span>{{ statusError }}。{{ status ? `以下显示上次结果，读取于 ${statusReadAt}（北京时间）。` : '当前数据库状态未知。' }}</span>
    <NButton size="small" :aria-disabled="statusLoading || undefined" @click="retryStatus">{{ statusLoading ? '正在读取状态…' : '重试读取状态' }}</NButton>
  </div>

  <section ref="statusSection" class="db-status-grid" aria-label="数据库状态" :aria-busy="statusLoading" tabindex="-1">
    <article class="db-status-card">
      <span>当前数据源</span>
      <strong>{{ sourceName }}</strong>
      <small v-if="status">{{ sourceDescription }}</small>
    </article>
    <article class="db-status-card">
      <span>ODBC 驱动</span>
      <strong :class="status && (status.pyodbc_installed ? 'ok-text' : 'warn-text')">{{ status ? (status.pyodbc_installed ? '已安装' : '未安装') : unknownStatus }}</strong>
      <small v-if="status?.driver">{{ status.driver }}</small>
    </article>
    <article class="db-status-card">
      <span>连接配置</span>
      <strong :class="status && (status.connection_configured ? 'ok-text' : 'warn-text')">{{ status ? (status.connection_configured ? '已配置' : '待配置') : unknownStatus }}</strong>
      <small v-if="status">{{ status.configured_database || '未填写数据库名称' }}</small>
    </article>
    <article class="db-status-card">
      <span>SQL 映射</span>
      <strong :class="status && (status.all_queries_ready ? 'ok-text' : 'warn-text')">{{ status ? (status.all_queries_ready ? '全部就绪' : '存在占位模板') : unknownStatus }}</strong>
      <small>车间 / 汇总 / 设备</small>
    </article>
  </section>

  <ReportCacheSettings />
  <MagicBoxSettings />
  <DatabaseSourcesPanel @changed="loadDevices({ force: true, includeLines: true })" />

  <section ref="testSection" tabindex="-1" class="panel db-panel">
    <div class="panel-title"><div><h2>连接测试</h2><small>{{ configurationLines.find(line => line.id === configurationLine)?.name }}</small></div><p>只读连接测试 · 凭据仅用于本次测试</p></div>
    <div class="connection-test-source"><label><span>数据库类型</span><AppSelect v-model="testSource" :disabled="testing" name="test_source"><option value="sqlserver">SQL Server</option><option value="welding">小组立焊接线 · MySQL</option></AppSelect></label></div>
    <form class="connection-form" @submit.prevent="runConnectionTest">
      <label><span>服务器地址</span><NInput v-model:value="activeTestConnection.host" :disabled="testing" name="test_host" required placeholder="例如：192.168.1.20…" autocomplete="off" spellcheck="false" :input-props="{ 'name': 'test_host', 'required': true, 'autocomplete': 'off', 'spellcheck': false }" /></label>
      <label><span>端口</span><NInputNumber v-model:value="activeTestConnection.port" :disabled="testing" name="test_port" inputmode="numeric" autocomplete="off" :min="1" :max="65535" required :input-props="{ 'name': 'test_port', 'inputmode': 'numeric', 'autocomplete': 'off', 'required': true }" :precision="0" /></label>
      <label><span>数据库名称</span><NInput v-model:value="activeTestConnection.database" :disabled="testing" name="test_database" required autocomplete="off" spellcheck="false" :input-props="{ 'name': 'test_database', 'required': true, 'autocomplete': 'off', 'spellcheck': false }" /></label>
      <label><span>只读账号</span><NInput v-model:value="activeTestConnection.username" :disabled="testing" name="test_username" required autocomplete="username" spellcheck="false" :input-props="{ 'name': 'test_username', 'required': true, 'autocomplete': 'username', 'spellcheck': false }" /></label>
      <label><span>密码</span><NInput v-model:value="activeTestConnection.password" :disabled="testing" name="test_password" type="password" show-password-on="click" :required="!testIsWelding || !databaseConfiguration?.welding?.password_configured" :placeholder="testIsWelding && databaseConfiguration?.welding?.password_configured ? '已配置，留空使用原密码' : ''" autocomplete="current-password" :input-props="{ 'name': 'test_password', 'required': !testIsWelding || !databaseConfiguration?.welding?.password_configured, 'autocomplete': 'current-password' }" /></label>
      <label v-if="testIsWelding" class="driver-field"><span>生产时区</span><NInput v-model:value.trim="weldingConnection.timezone" :disabled="testing" name="test_timezone" required autocomplete="off" spellcheck="false" :input-props="{ 'name': 'test_timezone', 'required': true, 'autocomplete': 'off', 'spellcheck': false }" /></label>
      <label v-else class="driver-field"><span>ODBC 驱动</span><NInput v-model:value="connection.driver" :disabled="testing" name="test_driver" required autocomplete="off" spellcheck="false" :input-props="{ 'name': 'test_driver', 'required': true, 'autocomplete': 'off', 'spellcheck': false }" /></label>
      <div v-if="!testIsWelding" class="connection-options">
        <NCheckbox v-model:checked="connection.encrypt" :disabled="testing" name="test_encrypt"  class="check-label"><span>加密连接</span></NCheckbox>
        <NCheckbox v-model:checked="connection.trust_server_certificate" :disabled="testing" name="test_trust_certificate"  class="check-label"><span>信任服务器证书</span></NCheckbox>
      </div>
      <NButton class="primary test-button" attr-type="submit" :disabled="testing" type="primary" :loading="testing">
        {{ testing ? '正在测试' : '测试连接' }}
      </NButton>
    </form>
    <div v-if="testResult" class="inline-result success" role="status" aria-live="polite"><strong>连接成功</strong><span>{{ testResult.database }} · {{ formatCell(testResult.elapsed_ms) }} ms · 凭据未保存</span></div>
    <p v-if="testResult?.message" class="connection-test-note">{{ testResult.message }}</p>
    <div v-if="testError" class="inline-result error" role="alert"><strong>连接失败</strong><span>{{ testError }}，请核对地址、账号和网络后重试。</span></div>
  </section>

  </div>
</template>

<style scoped>
.configuration-target { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-3); padding:var(--space-4) var(--space-6); }
.configuration-target>.app-select { width:220px; max-width:100%; }
.configuration-target>span { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.database-page > .db-status-grid,
.database-page > .global-error { margin-bottom:0; }
.configuration-loading { padding:34px var(--space-6); color:var(--muted); }
.configuration-switches { display:flex; flex-wrap:wrap; align-items:flex-end; gap:var(--panel-stack-gap); padding:var(--space-5) var(--space-6); border-bottom:var(--border-width) solid var(--line); }
.configuration-switches > label:first-child { min-width:190px; }.configuration-switches label > span,.connection-editor-fields label > span { display:block; margin-bottom:var(--form-label-gap); color:var(--text-color-2); font-size:var(--font-auxiliary); font-weight:700; }
.configuration-switches .check-label,.saved-connection-options .check-label { display:flex; align-items:center; gap:var(--gap-action); }.configuration-switches .check-label span,.saved-connection-options .check-label span { margin:0; }
.saved-connection-table { padding:var(--space-4) var(--space-6); }
.connection-editor-fields { min-width:0; display:grid; grid-template-columns:minmax(0,1fr) 100px; gap:var(--space-4); margin:0; padding:0; border:0; }
.connection-editor-fields > label { min-width:0; }
.connection-editor-fields > label:nth-of-type(n+3),.saved-connection-options { grid-column:1/-1; }
.saved-connection-options { display:flex; flex-wrap:wrap; gap:var(--space-3); padding-top:var(--space-1); }
.connection-editor-actions { display:flex; justify-content:flex-end; gap:var(--space-2); margin-top:var(--space-6); }
.connection-editor-error { color:rgb(var(--error-color)); font-size:var(--font-auxiliary); }
@media(max-width:560px) { .saved-connection-table { padding:var(--space-4); }.connection-editor-fields { grid-template-columns:minmax(0,1fr); } }
.configuration-actions { display:flex; align-items:center; justify-content:space-between; gap:var(--space-5); padding:0 var(--space-6) var(--space-6); }.configuration-actions > span { color:var(--muted); font-size:var(--font-auxiliary); }
.database-source-list { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--inset-compact); padding:var(--space-5) var(--space-6) var(--space-6); }
.database-source-list--welding { grid-template-columns:1fr; }
.connection-test-source { padding:var(--space-5) var(--space-6) 0; }
.connection-test-source label { display:block; max-width:320px; }
.connection-test-source label > span { display:block; margin-bottom:var(--form-label-gap); color:var(--text-color-2); font-size:var(--font-auxiliary); font-weight:700; }
.connection-test-note { margin:0 var(--space-6) var(--space-4); color:var(--text-color-3); font-size:var(--font-auxiliary); line-height:1.6; }
.database-source-list article { min-width:0; padding:var(--space-4); border:var(--border-width) solid var(--theme-border-color); background:rgb(var(--info-color) / .1); }
.database-source-list article > div { display:flex; align-items:center; justify-content:space-between; gap:var(--gap-content); }
.database-source-list strong { color:var(--navy); font-size:var(--font-body); }
.database-source-list article > div > span { padding:3px 7px; border-radius:var(--radius-pill); font-size:var(--font-auxiliary); white-space:nowrap; }
.database-source-list .ready { color:rgb(var(--success-color)); background:rgb(var(--success-color) / .1); }
.database-source-list .muted { color:var(--text-color-2); background:rgb(var(--warning-color) / .1); }
.database-source-list dl { margin:var(--inset-compact) 0 var(--gap-content); }
.database-source-list dl div { display:grid; grid-template-columns:58px minmax(0,1fr); gap:var(--space-2); padding:5px 0; border-top:var(--border-width) solid var(--theme-border-color); font-size:var(--font-auxiliary); }
.database-source-list dt { color:var(--muted); }.database-source-list dd { overflow:hidden; margin:0; color:var(--text-color-2); text-overflow:ellipsis; white-space:nowrap; }
.database-source-list small { color:var(--text-color-3); line-height:1.5; }.database-source-list .source-warning { color:rgb(var(--warning-color)); }
@media (max-width:900px) { .database-source-list { grid-template-columns:1fr; }.configuration-switches,.configuration-actions { align-items:stretch; flex-direction:column; } }
</style>
