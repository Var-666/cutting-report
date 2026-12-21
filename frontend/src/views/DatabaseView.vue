<script setup lang="ts">
import { Field, FieldLabel, FieldSet } from '@/components/ui/field'
import { ArrowDown, Database } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Checkbox } from '@/components/ui/checkbox'
import StatusBadge from '@/components/common/StatusBadge.vue'
import NumberField from '@/components/common/NumberField.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import AppSheet from '@/components/common/AppSheet.vue'
import { toError } from '../utils/errors'
import { getProductionLines, saveProductionLines } from '../api/devices'
import { getContextGeneration, setDeviceCatalog } from '../state/deviceContext'
import { useConfirm } from '../composables/useConfirm'
import { selectedLineType } from '../utils/productionLines.ts'
import { computed, onMounted, ref, useTemplateRef } from 'vue'
import { useDatabaseStatus } from '../composables/useDatabaseStatus'
import { useConnectionTest } from '../composables/useConnectionTest'
import { useDatabaseConfiguration } from '../composables/useDatabaseConfiguration'
import { deviceSelection, loadDevices } from '../state/devices.ts'
import { formatTableDateValue } from '../utils/dateDisplay.ts'
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import DatabaseSourcesPanel from '@/components/database/DatabaseSourcesPanel.vue'
import ReportCacheSettings from '@/components/settings/ReportCacheSettings.vue'
import MagicBoxSettings from '@/components/settings/MagicBoxSettings.vue'

const statusSection = useTemplateRef<HTMLElement>('statusSection')
const configurationLine = ref('')
const testSection = ref<HTMLElement | null>(null)
const configurationLines = computed(() => deviceSelection.items.filter(line => line.type !== 'profile_cutting'))
const weldingScope = computed(() => selectedLineType(deviceSelection.items, configurationLine.value) === 'welding')

const {
  testing, testResult, testError, testSource, testIsWelding, connection, weldingConnection,
  activeTestConnection, runConnectionTest, readRevision, applyStatus, applyWelding,
} = useConnectionTest(configurationLine, weldingScope)
const {
  status, statusLoading, statusError, statusReadAt, dataSources, unknownStatus,
  sourceName, sourceDescription, loadStatus,
} = useDatabaseStatus(readRevision, applyStatus)
const {
  databaseConfiguration, configurationSaving, configurationError, configurationResult, configurationLoading,
  hasUnsavedChanges, editor, editorTitle, editorDirty, canDiscard, savedConnections,
  editConnection, closeEditor, saveEditor, saveConfiguration,
} = useDatabaseConfiguration(configurationLine, weldingScope, loadStatus, applyWelding)

const canAddCutter03 = computed(() => configurationLines.value.some(line =>
  line.type === 'cutting' && line.id === 'Cutter02' && line.enabled) &&
  !deviceSelection.items.some(line => line.id.toLowerCase() === 'cutter03' || line.machine_no?.toLowerCase() === 'cutter03'))
const confirm = useConfirm()
const registrationMessage = ref('')
const registrationError = ref('')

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
      id: 'Cutter03', name: '40KW切割机', type: 'cutting', enabled: true, source_key: source.source_key,
      device_id: 'Cutter03', machine_no: 'Cutter03', production_line_id: 'Cutter03', timezone: source.timezone,
      alarm: { start_at: '2026-10-12 00:00:00' }, energy: null,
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

const connectionStatus = computed(() => {
  if (weldingScope.value) {
    if (!databaseConfiguration.value) return configurationLoading.value ? '正在检查' : '状态未知'
    return databaseConfiguration.value.welding?.password_configured ? '焊接参数已配置' : '等待配置'
  }
  if (statusError.value) return '状态读取失败'
  if (!status.value) return unknownStatus.value
  return status.value.connection_configured ? '只读连接已配置' : '等待配置'
})
const connectionColumns = [
  { key: 'c1', title: '业务用途', align: 'left' },
  { key: 'c2', title: '数据库类型', align: 'left' },
  { key: 'c3', className: 'code-column', title: '服务器', align: 'left' },
  { key: 'c4', title: '数据库', align: 'left' },
  { key: 'c5', title: '只读账号', align: 'left' },
  { key: 'c6', title: '密码', align: 'center' },
  { key: 'c7', title: '操作', align: 'center' },
] as const

function formatCell(value: unknown) {
  if (value === null || value === undefined || value === '') return '--'
  if (typeof value === 'number') return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 }).format(value)
  return formatTableDateValue(value)
}

async function retryStatus() {
  if (statusLoading.value) return
  await loadStatus()
  if (!statusError.value) statusSection.value?.focus()
}

onMounted(async () => {
  await loadDevices({ includeLines: true })
  configurationLine.value = (configurationLines.value.find(line => line.type === 'cutting') ?? configurationLines.value.at(0))?.id || ''
  if (!configurationLine.value) await loadStatus()
})
async function selectConfigurationLine(id: string) {
  if (id === configurationLine.value || configurationSaving.value || testing.value) return
  if (!await canDiscard('切换配置对象将丢弃未保存的数据库连接参数。')) return
  configurationLine.value = id
}
</script>

<template>
  <div class="management-page database-page">
  <ManagementPageHero title="数据库配置" :icon="Database">
    <template #status>
      <StatusBadge v-if="hasUnsavedChanges" severity="warning" role="status">修改未保存</StatusBadge>
      <StatusBadge v-else>{{ connectionStatus }}</StatusBadge>
    </template>
    <template #actions>
      <Button size="sm" variant="outline" @click="testSection?.focus()"><ArrowDown />定位连接测试</Button>
    </template>
  </ManagementPageHero>

  <section class="panel saved-database-config">
    <div class="configuration-target"><FieldLabel for="configuration-line">配置对象</FieldLabel>
      <AppSelect id="configuration-line" :model-value="configurationLine" :disabled="configurationSaving || testing" aria-label="配置对象" @update:model-value="selectConfigurationLine">
        <option v-for="line in configurationLines" :key="line.id" :value="line.id">{{ line.name }}</option>
      </AppSelect>
      <Button size="sm" variant="outline" v-if="canAddCutter03" :disabled="configurationLoading || configurationSaving || testing || hasUnsavedChanges || editorDirty" @click="addCutter03">接入 40KW切割机</Button>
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
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">生产数据模式</FieldLabel>
          <AppSelect :id="controlId" v-model="databaseConfiguration.data_source_mode" name="data_source_mode" @change="hasUnsavedChanges = true"><option value="demo">演示数据</option><option value="sqlserver">SQL Server</option></AppSelect>
        </Field>
        <FieldLabel class="check-label flex items-center gap-2"><Checkbox v-model="databaseConfiguration.worker_database_auth_enabled" name="worker_database_auth_enabled" @update:model-value="hasUnsavedChanges = true" /><span>启用工人 HR 库登录</span></FieldLabel>
        <FieldLabel class="check-label flex items-center gap-2"><Checkbox v-model="databaseConfiguration.file_database_enabled" name="file_database_enabled" @update:model-value="hasUnsavedChanges = true" /><span>启用切割文件库</span></FieldLabel>
        </template>
        <FieldLabel class="check-label flex items-center gap-2" v-if="databaseConfiguration.welding"><Checkbox v-model="databaseConfiguration.welding.enabled" name="weld_enabled" @update:model-value="hasUnsavedChanges = true" /><span>启用焊接产线</span></FieldLabel>
      </div>
      <div class="saved-connection-table">
        <AppReportTable :items="savedConnections" :columns="connectionColumns" :row-key="row => row.key" :paginate="false" aria-label="业务连接参数">
          <template #c1="{ row }"><strong :title="row.description">{{ row.label }}</strong></template>
          <template #c2="{ row }">{{ row.engine }}</template>
          <template #c3="{ row }">{{ row.profile.host ? `${row.profile.host}:${row.profile.port}` : '--' }}</template>
          <template #c4="{ row }">{{ row.profile.database || '--' }}</template>
          <template #c5="{ row }">{{ row.profile.username || '--' }}</template>
          <template #c6="{ row }"><StatusBadge :severity="row.profile.password_configured ? 'success' : 'default'">{{ row.profile.password_configured ? '已配置' : '未配置' }}</StatusBadge></template>
          <template #c7="{ row }"><Button size="sm" variant="outline" type="button" :disabled="configurationSaving" @click="editConnection(row.key)">编辑</Button></template>
        </AppReportTable>
      </div>
      <div class="configuration-actions">
        <span>连接参数通过表格中的“编辑”修改；模式和启用状态修改后请保存。</span>
        <Button type="submit" :disabled="configurationSaving" :loading="configurationSaving">{{ configurationSaving ? '正在保存' : '保存数据库配置' }}</Button>
      </div>
    </form>
    <div v-if="configurationResult" class="inline-result success" role="status" aria-live="polite"><strong>配置已写入</strong><span>{{ configurationResult.message }}</span></div>
    <div v-if="configurationError && !editor" class="inline-result error" role="alert"><strong>配置操作失败</strong><span>{{ configurationError }}，请检查连接参数后重试。</span></div>
  </section>

  <AppSheet :model-value="Boolean(editor)" width="var(--database-drawer-width)" :dismiss-outside="false" :dismiss-escape="!configurationSaving" @update:model-value="shown => { if (!shown) closeEditor() }" :title="editorTitle" :closable="!configurationSaving">
    <form v-if="editor" id="database-connection-form" @submit.prevent="saveEditor" @input.capture="editorDirty = true" @change.capture="editorDirty = true">
      <FieldSet v-if="editor.key !== 'welding'" class="connection-editor-fields">
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" :disabled="configurationSaving" v-model.trim="editor.profile.host" :name="`${editor.key}_host`" autocomplete="off" spellcheck="false" placeholder="例如：10.0.0.20…" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" :disabled="configurationSaving" v-model="editor.profile.port" :name="`${editor.key}_port`" inputmode="numeric" autocomplete="off" :min="1" :max="65535" @update:model-value="editorDirty = true" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">数据库名称</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.database" :name="`${editor.key}_database`" autocomplete="off" spellcheck="false" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">只读账号</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.username" :name="`${editor.key}_username`" autocomplete="off" spellcheck="false" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">密码</FieldLabel>
            <ActionInput :id="controlId" :disabled="configurationSaving" v-model="editor.profile.password" :name="`${editor.key}_password`" type="password" autocomplete="new-password" :placeholder="editor.profile.password_configured ? '连接未变可留空，变更后请重填' : '请输入只读密码…'" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">ODBC 驱动</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.driver" :name="`${editor.key}_driver`" autocomplete="off" spellcheck="false" />
          </Field>
          <div class="saved-connection-options"><FieldLabel class="check-label flex items-center gap-2"><Checkbox :disabled="configurationSaving" v-model="editor.profile.encrypt" :name="`${editor.key}_encrypt`" @update:model-value="editorDirty = true" /><span>加密连接</span></FieldLabel><FieldLabel class="check-label flex items-center gap-2"><Checkbox :disabled="configurationSaving" v-model="editor.profile.trust_server_certificate" :name="`${editor.key}_trust_certificate`" @update:model-value="editorDirty = true" /><span>信任服务器证书</span></FieldLabel></div>
      </FieldSet>
      <FieldSet v-else class="connection-editor-fields">
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" :disabled="configurationSaving" v-model.trim="editor.profile.host" name="weld_host" autocomplete="off" :required="editor.profile.enabled" placeholder="请输入地址，例如 10.147.1.21" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">实际端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" :disabled="configurationSaving" v-model="editor.profile.port" name="weld_port" :min="1" :max="65535" @update:model-value="editorDirty = true" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">数据库</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.database" name="weld_database" :required="editor.profile.enabled" autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">只读账号</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.username" name="weld_username" :required="editor.profile.enabled" autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">密码</FieldLabel>
            <ActionInput :id="controlId" :disabled="configurationSaving" v-model="editor.profile.password" name="weld_password" type="password" :required="editor.profile.enabled && !editor.profile.password_configured" autocomplete="new-password" :placeholder="editor.profile.password_configured ? '连接未变可留空，变更后请重填' : '请输入只读密码'" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">生产时区</FieldLabel>
            <Input :id="controlId" :disabled="configurationSaving" v-model.trim="editor.profile.timezone" name="weld_timezone" autocomplete="off" />
          </Field>
      </FieldSet>
      <p v-if="configurationError" class="connection-editor-error" role="alert">{{ configurationError }}</p>
    </form>
    <template #footer>
      <div class="connection-editor-actions"><Button variant="outline" :disabled="configurationSaving" @click="closeEditor">取消</Button><Button type="submit" form="database-connection-form" :disabled="configurationSaving" :loading="configurationSaving">保存连接参数</Button></div>
    </template>

  </AppSheet>

  <section class="panel database-sources-panel">
    <div class="panel-title"><div><h2>业务数据源</h2></div></div>
    <div class="database-source-list">
      <article v-for="source in dataSources" :key="source.source">
        <div><strong>{{ source.label }}</strong><span :class="{ incomplete: source.enabled && !source.configured }">{{ !source.enabled ? '未启用' : source.configured ? '已配置' : '配置不完整' }}</span></div>
        <dl><div><dt>服务器</dt><dd class="system-code">{{ source.host ? `${source.host}:${source.port}` : '--' }}</dd></div><div><dt>数据库</dt><dd>{{ source.database || '--' }}</dd></div></dl>
      </article>
    </div>
  </section>

  <div v-if="statusError" class="global-error" role="alert">
    <strong>状态读取失败</strong>
    <span>{{ statusError }}。{{ status ? `以下显示上次结果，读取于 ${statusReadAt}（北京时间）。` : '当前数据库状态未知。' }}</span>
    <Button size="sm" variant="outline" :aria-disabled="statusLoading || undefined" @click="retryStatus">{{ statusLoading ? '正在读取状态…' : '重试读取状态' }}</Button>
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
    <div class="connection-test-source"><Field v-slot="{ controlId }">
  <FieldLabel :for="controlId">数据库类型</FieldLabel>
  <AppSelect :id="controlId" v-model="testSource" :disabled="testing" name="test_source"><option value="sqlserver">SQL Server</option><option value="welding">小组立焊接线 · MySQL</option></AppSelect>
</Field></div>
    <form class="connection-form" @submit.prevent="runConnectionTest">
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">服务器地址</FieldLabel>
        <Input :id="controlId" class="system-code" v-model="activeTestConnection.host" :disabled="testing" name="test_host" required placeholder="例如：192.168.1.20…" autocomplete="off" spellcheck="false" />
      </Field>
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">端口</FieldLabel>
        <NumberField :id="controlId" class="system-code" v-model="activeTestConnection.port" :disabled="testing" name="test_port" inputmode="numeric" autocomplete="off" :min="1" :max="65535" required />
      </Field>
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">数据库名称</FieldLabel>
        <Input :id="controlId" v-model="activeTestConnection.database" :disabled="testing" name="test_database" required autocomplete="off" spellcheck="false" />
      </Field>
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">只读账号</FieldLabel>
        <Input :id="controlId" v-model="activeTestConnection.username" :disabled="testing" name="test_username" required autocomplete="username" spellcheck="false" />
      </Field>
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">密码</FieldLabel>
        <ActionInput :id="controlId" v-model="activeTestConnection.password" :disabled="testing" name="test_password" type="password" :required="!testIsWelding || !databaseConfiguration?.welding?.password_configured" :placeholder="testIsWelding && databaseConfiguration?.welding?.password_configured ? '连接未变可留空，变更后请重填' : ''" autocomplete="current-password" />
      </Field>
      <Field v-if="testIsWelding" class="driver-field" v-slot="{ controlId }">
        <FieldLabel :for="controlId">生产时区</FieldLabel>
        <Input :id="controlId" v-model.trim="weldingConnection.timezone" :disabled="testing" name="test_timezone" required autocomplete="off" spellcheck="false" />
      </Field>
      <Field v-else class="driver-field" v-slot="{ controlId }">
        <FieldLabel :for="controlId">ODBC 驱动</FieldLabel>
        <Input :id="controlId" v-model="connection.driver" :disabled="testing" name="test_driver" required autocomplete="off" spellcheck="false" />
      </Field>
      <div v-if="!testIsWelding" class="connection-options">
        <FieldLabel class="check-label flex items-center gap-2"><Checkbox v-model="connection.encrypt" :disabled="testing" name="test_encrypt" /><span>加密连接</span></FieldLabel>
        <FieldLabel class="check-label flex items-center gap-2"><Checkbox v-model="connection.trust_server_certificate" :disabled="testing" name="test_trust_certificate" /><span>信任服务器证书</span></FieldLabel>
      </div>
      <Button class="primary test-button" type="submit" :disabled="testing" :loading="testing">
        {{ testing ? '正在测试' : '测试连接' }}
      </Button>
    </form>
    <div v-if="testResult" class="inline-result success" role="status" aria-live="polite"><strong>连接成功</strong><span>{{ testResult.database }} · {{ formatCell(testResult.elapsed_ms) }} ms · 凭据未保存</span></div>
    <p v-if="testResult?.message" class="connection-test-note">{{ testResult.message }}</p>
    <div v-if="testError" class="inline-result error" role="alert"><strong>连接失败</strong><span>{{ testError }}，请核对地址、账号和网络后重试。</span></div>
  </section>

  </div>
</template>

<style scoped>
.configuration-target { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-3); padding:var(--space-3) var(--space-4); }
.configuration-target>.app-select { width:220px; max-width:100%; }
.configuration-target>span { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.database-page > .db-status-grid,
.database-page > .global-error { margin-bottom:0; }
.configuration-loading { padding:34px var(--space-6); color:var(--muted-foreground); }
.configuration-switches { display:flex; flex-wrap:wrap; align-items:flex-end; gap:var(--panel-stack-gap); padding:var(--space-3) var(--space-4); border-bottom:var(--border-width) solid var(--line); }
.configuration-switches > [data-slot="field"]:first-child { min-width:190px; }
.configuration-switches .check-label,.saved-connection-options .check-label { display:flex; align-items:center; gap:var(--gap-action); }.configuration-switches .check-label span,.saved-connection-options .check-label span { margin:0; }
.saved-connection-table { padding:var(--space-3) var(--space-4); }
.connection-editor-fields { min-width:0; display:grid; grid-template-columns:minmax(0,1fr) 100px; gap:var(--space-4); margin:0; padding:0; border:0; }
.connection-editor-fields > [data-slot="field"] { min-width:0; }
.connection-editor-fields > [data-slot="field"]:nth-of-type(n+3),.saved-connection-options { grid-column:1/-1; }
.saved-connection-options { display:flex; flex-wrap:wrap; gap:var(--space-3); padding-top:var(--space-1); }
.connection-editor-actions { display:flex; justify-content:flex-end; gap:var(--space-2); margin-top:var(--space-6); }
.connection-editor-error { color:rgb(var(--error-color)); font-size:var(--font-auxiliary); }
@media(max-width:560px) { .saved-connection-table { padding:var(--space-4); }.connection-editor-fields { grid-template-columns:minmax(0,1fr); } }
.configuration-actions { display:flex; align-items:center; justify-content:space-between; gap:var(--space-5); padding:0 var(--space-4) var(--space-4); }.configuration-actions > span { color:var(--muted-foreground); font-size:var(--font-auxiliary); }
.database-source-list { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--inset-compact); padding:var(--space-4); }
.database-source-list--welding { grid-template-columns:1fr; }
.connection-test-source { padding:var(--space-5) var(--space-6) 0; }
.connection-test-source [data-slot="field"] { display:block; max-width:320px; }
.connection-test-source [data-slot="field-label"] { display:block; margin-bottom:var(--form-label-gap); color:var(--muted-foreground); font-size:var(--font-auxiliary); font-weight:500; }
.connection-test-note { margin:0 var(--space-6) var(--space-4); color:var(--text-color-3); font-size:var(--font-auxiliary); line-height:1.6; }
.database-source-list article { min-width:0; padding:var(--space-3); border-radius:var(--radius-lg); background:var(--theme-table-header-color); }
.database-source-list article > div { display:flex; align-items:center; justify-content:space-between; gap:var(--gap-content); }
.database-source-list strong { color:var(--navy); font-size:var(--font-body); }
.database-source-list article > div > span { color:var(--text-color-2); font-size:var(--font-auxiliary); white-space:nowrap; }
.database-source-list .incomplete { color:rgb(var(--warning-color)); font-weight:600; }
.database-source-list dl { margin:var(--space-2) 0 0; }
.database-source-list dl div { display:grid; grid-template-columns:58px minmax(0,1fr); gap:var(--space-2); padding:var(--space-1) 0; font-size:var(--font-auxiliary); }
.database-source-list dt { color:var(--muted-foreground); }.database-source-list dd { overflow:hidden; margin:0; color:var(--text-color-2); text-overflow:ellipsis; white-space:nowrap; }
.database-source-list small { color:var(--text-color-3); line-height:1.5; }.database-source-list .source-warning { color:rgb(var(--warning-color)); }
@media (max-width:900px) { .database-source-list { grid-template-columns:1fr; }.configuration-switches,.configuration-actions { align-items:stretch; flex-direction:column; } }
</style>
