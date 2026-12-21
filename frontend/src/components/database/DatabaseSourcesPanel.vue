<script setup lang="ts">
import { Field, FieldLabel, FieldSet } from '@/components/ui/field'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Checkbox } from '@/components/ui/checkbox'
import StatusBadge from '@/components/common/StatusBadge.vue'
import NumberField from '@/components/common/NumberField.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import AppSheet from '@/components/common/AppSheet.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { useQuery, useMutation } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { reportAsyncError } from '@/api/browserObservations.ts'

import type { DatabaseSourceRequestWritable, DatabaseSourceView, ConnectionTestResult } from '@/api/generated/types.gen'
import { computed, nextTick, ref, watch } from 'vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import { listDatabaseSources, getDatabaseSource, saveDatabaseSource, setDatabaseSourceEnabled, deleteDatabaseSource, testDatabaseSource } from '@/api/configuration.ts'
import { toError } from '@/utils/errors'
import { useConfirm } from '@/composables/useConfirm.ts'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges.ts'

const emit = defineEmits<{ changed: [] }>()
type Draft = Required<DatabaseSourceRequestWritable>
const queryKey = ['settings', 'database-sources']
const { data, isFetching: loading, error: readError, refetch } = useQuery({
  queryKey, queryFn: ({ signal }) => listDatabaseSources(signal),
}, queryClient)
const sources = computed(() => data.value?.items ?? [])
const operationError = ref('')
const error = computed(() => operationError.value || readError.value?.message)
const { isPending: busy, mutateAsync: run } = useMutation({
  mutationKey: queryKey,
  mutationFn: async (action: { type: 'save' } | { type: 'toggle'; id: string; enabled: boolean }
    | { type: 'remove'; id: string } | { type: 'test'; id?: string }) => {
    if (action.type === 'save') await saveDatabaseSource({ ...draft.value, password: draft.value.password || null }, !editing.value)
    else if (action.type === 'toggle') await setDatabaseSourceEnabled(action.id, action.enabled)
    else if (action.type === 'remove') await deleteDatabaseSource(action.id)
    else {
      const payload = action.id ? fromSource(await getDatabaseSource(action.id)) : draft.value
      result.value = await testDatabaseSource({ ...payload, password: payload.password || null })
    }
  },
  onSuccess: async (_, action) => {
    if (action.type === 'test') return
    await queryClient.cancelQueries({ queryKey })
    await queryClient.invalidateQueries({ queryKey })
  },
}, queryClient)
const editorError = ref('')
const result = ref<ConnectionTestResult | null>(null)
const showEditor = ref(false)
const editing = ref(false)
const passwordConfigured = ref(false)
const dirty = ref(false)
const confirm = useConfirm()
const canDiscard = useUnsavedChanges(dirty, '离开将丢弃未保存的数据源连接参数。', busy)
const addButton = ref<InstanceType<typeof Button> | null>(null)
const columns = [
  { key: 'c1', title: '名称 / ID', width: 180, align: 'left' as const },
  { key: 'c2', title: '数据库类型', width: 120, align: 'left' as const },
  { key: 'c3', title: '服务器 / 数据库', width: 230, align: 'left' as const },
  { key: 'c4', title: '状态', width: 200, align: 'left' as const },
  { key: 'c6', title: '引用', minWidth: 220, align: 'left' as const },
  { key: 'c5', title: '操作', width: 300, align: 'center' as const },
]
function defaults(engine: Draft['engine'] = 'sqlserver'): Draft {
  return { id: '', name: '', engine, enabled: true, host: '', port: engine === 'mysql' ? 3306 : 1433,
    database: '', username: '', password: '', connect_timeout: 5, query_timeout: 120,
    driver: 'ODBC Driver 18 for SQL Server', encrypt: true, trust_server_certificate: true, legacy_tls: false,
    pool_size: 4, sql_max_concurrent: null, charset: 'utf8mb4', readonly: true, isolation_level: 'REPEATABLE READ' }
}
const draft = ref<Draft>(defaults())
watch(draft, () => { result.value = null }, { deep: true })
const title = computed(() => editing.value ? '编辑数据源' : '新增数据源')
function fromSource(source: DatabaseSourceView): Draft {
  const { password_configured, configured, references, ...fields } = source
  return { ...defaults(source.engine), ...fields, password: '' }
}
function load() {
  operationError.value = ''
  return refetch()
}
function open(source?: DatabaseSourceView) {
  if (busy.value || showEditor.value) return
  draft.value = source ? fromSource(source) : defaults()
  editing.value = Boolean(source)
  passwordConfigured.value = source?.password_configured ?? false
  editorError.value = ''
  result.value = null
  dirty.value = false
  showEditor.value = true
}
function changeEngine(engine: Draft['engine']) {
  draft.value.engine = engine
  if (engine !== 'sqlserver') draft.value.legacy_tls = false
  draft.value.port = engine === 'mysql' ? 3306 : 1433
  result.value = null
  dirty.value = true
}
async function close() {
  if (!showEditor.value || !await canDiscard('关闭将丢弃未保存的数据源连接参数。')) return
  showEditor.value = false
  draft.value.password = ''
  dirty.value = false
}
async function save() {
  if (busy.value) return
  editorError.value = ''
  result.value = null
  try {
    await run({ type: 'save' })
    dirty.value = false
    draft.value.password = ''
    showEditor.value = false
    toast.success('数据源已保存')
    emit('changed')
  } catch (caught) { editorError.value = toError(caught).message }
}
async function testConnection(source?: DatabaseSourceView) {
  if (busy.value) return
  if (source) operationError.value = ''
  else editorError.value = ''
  result.value = null
  try {
    await run({ type: 'test', id: source?.id })
  } catch (caught) {
    if (source) operationError.value = toError(caught).message
    else editorError.value = toError(caught).message
  }
}
async function toggle(source: DatabaseSourceView) {
  const enabled = !source.enabled
  const action = enabled ? '启用数据源' : '停用数据源'
  const isBusy = () => busy.value
  if (isBusy()) return
  if (source.references.length && !await confirm({
    title: `${action}？`,
    content: `“${source.name}”的连接状态将影响以下引用：${source.references.join('、')}。`,
    positiveText: action,
  })) return
  if (isBusy()) return
  operationError.value = ''
  try {
    await run({ type: 'toggle', id: source.id, enabled })
    toast.success(enabled ? '数据源已启用' : '数据源已停用')
    emit('changed')
  }
  catch (caught) { operationError.value = toError(caught).message }
}
async function remove(source: DatabaseSourceView) {
  if (busy.value || source.references.length) return false
  operationError.value = ''
  try {
    await run({ type: 'remove', id: source.id })
    toast.success('数据源已删除')
    return true
  } catch (caught) {
    operationError.value = toError(caught).message
    return false
  } finally {
    if (!sources.value.some(item => item.id === source.id)) nextTick(() => addButton.value?.$el?.focus()).catch(reportAsyncError)
  }
}
</script>

<template>
  <section class="panel sources-panel" :aria-busy="loading || busy">
    <div class="sources-heading">
      <div><h2>其他数据源</h2><p>登记 SQL Server 或 MySQL 连接；业务接入后由对应模块使用。</p></div>
      <Button ref="addButton" :disabled="loading || busy" @click="open()">新增数据源</Button>
    </div>
    <div v-if="error" class="source-message error" role="alert">{{ error }} <Button variant="link" :disabled="loading || busy" @click="load">重新加载</Button></div>
    <div v-if="result && !showEditor" class="source-message" role="status">{{ result.database }} · {{ result.elapsed_ms }} ms · {{ result.message }}</div>
    <AppReportTable :items="sources" :columns="columns" :row-key="row => row.id" :loading="loading" :paginate="false">
      <template #c1="{ row }"><strong>{{ row.name }}</strong><small class="source-secondary system-code">{{ row.id }}</small></template>
      <template #c2="{ row }">{{ row.engine === 'mysql' ? 'MySQL' : 'SQL Server' }}</template>
      <template #c3="{ row }"><span class="system-code">{{ row.host }}:{{ row.port }}</span><small class="source-secondary">{{ row.database }}</small></template>
      <template #c4="{ row }"><StatusBadge>{{ row.enabled ? '已启用' : '已停用' }}</StatusBadge><small class="source-secondary">{{ row.configured ? '参数已配置' : '缺少密码' }}</small></template>
      <template #c5="{ row }"><div class="source-actions">
        <Button size="sm" variant="outline" :disabled="busy" @click="testConnection(row)">测试连接</Button>
        <Button size="sm" variant="outline" :disabled="busy" @click="open(row)">编辑</Button>
        <Button size="sm" variant="outline" :disabled="busy" @click="toggle(row)">{{ row.enabled ? '停用' : '启用' }}</Button>
        <ConfirmDelete action="删除数据源" @confirm="() => remove(row)" :disabled="busy">
          <template #trigger><Button size="sm" variant="outline" :disabled="busy || row.references.length > 0" :aria-label="`删除数据源 ${row.name}`">删除</Button></template>
          删除“{{ row.name }}”后，系统将移除此连接配置。
        </ConfirmDelete>
      </div></template>
      <template #c6="{ row }">{{ row.references.length ? row.references.join('、') : '—' }}</template>
      <template #empty>{{ loading ? '正在读取数据源…' : '暂无其他数据源，点击“新增数据源”登记连接。' }}</template>
    </AppReportTable>
    <AppSheet :model-value="showEditor" width="var(--database-drawer-width)" :dismiss-outside="false" :dismiss-escape="!busy" @update:model-value="value => { if (!value) close() }" :title="title" :closable="!busy">
      <form id="database-source-form" class="source-form" @submit.prevent="save" @input.capture="dirty = true; result = null" @change.capture="dirty = true; result = null">
        <FieldSet :disabled="busy" class="source-fields">
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">数据源 ID</FieldLabel>
            <Input :id="controlId" v-model="draft.id" :disabled="editing || busy" aria-label="数据源 ID" required pattern="[a-z][a-z0-9_-]{0,63}" placeholder="例如 quality" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">名称</FieldLabel>
            <Input :id="controlId" :disabled="busy" v-model="draft.name" :maxlength="128" aria-label="名称" required />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">数据库类型</FieldLabel>
            <AppSelect :id="controlId" aria-label="数据库类型" :disabled="busy" :model-value="draft.engine" @update:model-value="changeEngine"><option value="sqlserver">SQL Server</option><option value="mysql">MySQL</option></AppSelect>
          </Field>
          <FieldLabel class="source-checkbox"><Checkbox :disabled="busy" v-model="draft.enabled" @update:model-value="dirty = true"  />启用数据源</FieldLabel>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">服务器地址</FieldLabel>
            <Input :id="controlId" class="system-code" :disabled="busy" v-model="draft.host" aria-label="服务器地址" required autocomplete="off" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">端口</FieldLabel>
            <NumberField :id="controlId" class="system-code" :disabled="busy" v-model="draft.port" aria-label="端口" :min="1" :max="65535" @update:model-value="dirty = true" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">数据库名称</FieldLabel>
            <Input :id="controlId" :disabled="busy" v-model="draft.database" aria-label="数据库名称" required />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">只读账号</FieldLabel>
            <Input :id="controlId" :disabled="busy" v-model="draft.username" aria-label="只读账号" required autocomplete="off" />
          </Field>
          <Field class="source-full" v-slot="{ controlId }">
            <FieldLabel :for="controlId">密码</FieldLabel>
            <ActionInput :id="controlId" :disabled="busy" v-model="draft.password" type="password" autocomplete="new-password" :placeholder="passwordConfigured ? '连接未变可留空，变更后请重填' : '请输入密码'" aria-label="密码" :required="draft.enabled && !passwordConfigured" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">连接超时（秒）</FieldLabel>
            <NumberField :id="controlId" :disabled="busy" v-model="draft.connect_timeout" aria-label="连接超时（秒）" :min="1" :max="60" @update:model-value="dirty = true" />
          </Field>
          <Field v-slot="{ controlId }">
            <FieldLabel :for="controlId">查询超时（秒）</FieldLabel>
            <NumberField :id="controlId" :disabled="busy" v-model="draft.query_timeout" aria-label="查询超时（秒）" :min="1" :max="300" @update:model-value="dirty = true" />
          </Field>
          <template v-if="draft.engine === 'sqlserver'">
            <Field class="source-full" v-slot="{ controlId }">
              <FieldLabel :for="controlId">ODBC 驱动</FieldLabel>
              <Input :id="controlId" :disabled="busy" v-model="draft.driver" aria-label="ODBC 驱动" required />
            </Field>
            <FieldLabel class="source-checkbox"><Checkbox :disabled="busy" v-model="draft.encrypt" @update:model-value="dirty = true"  />加密连接</FieldLabel>
            <FieldLabel class="source-checkbox"><Checkbox :disabled="busy" v-model="draft.trust_server_certificate" @update:model-value="dirty = true"  />信任服务器证书</FieldLabel>
            <FieldLabel class="source-full source-checkbox"><Checkbox :disabled="busy" v-model="draft.legacy_tls" @update:model-value="dirty = true" />兼容旧版 SQL Server TLS</FieldLabel>
            <p v-if="draft.legacy_tls" class="source-full source-note">仅此数据源的批量只读查询允许旧 TLS 和弱签名算法，在隔离进程中执行；不改变其他连接。仅在无法更新旧服务器时启用。</p>
          </template>
          <template v-else>
            <Field v-slot="{ controlId }">
              <FieldLabel :for="controlId">连接池大小</FieldLabel>
              <NumberField :id="controlId" :disabled="busy" v-model="draft.pool_size" aria-label="连接池大小" :min="1" :max="4" @update:model-value="dirty = true" />
            </Field>
            <Field v-slot="{ controlId }">
              <FieldLabel :for="controlId">字符集</FieldLabel>
              <Input :id="controlId" :disabled="busy" v-model="draft.charset" aria-label="字符集" required pattern="[a-zA-Z0-9_]{1,32}" />
            </Field>
            <p class="source-full source-note">使用只读事务和 REPEATABLE READ 一致性快照。</p>
          </template>
        </FieldSet>
        <p v-if="editorError" class="source-message error" role="alert">{{ editorError }}</p>
        <p v-if="result" class="source-message" role="status">{{ result.elapsed_ms }} ms · {{ result.message }}</p>
      </form>
      <template #footer>
        <div class="source-footer"><Button variant="outline" :disabled="busy" @click="testConnection()">测试连接</Button><Button variant="outline" :disabled="busy" @click="close">取消</Button><Button type="submit" form="database-source-form" :loading="busy" :disabled="busy">保存数据源</Button></div>
      </template>

    </AppSheet>
  </section>
</template>

<style scoped>
.sources-heading { display:flex; align-items:center; justify-content:space-between; gap:var(--space-4); padding:var(--space-6); }
.sources-heading h2 { margin:0; color:var(--text-color-1); font-size:var(--font-section-title); }
.sources-heading p,.source-note { margin:var(--space-2) 0 0; color:var(--text-color-3); font-size:var(--font-auxiliary); }
.source-secondary { color:var(--text-color-3); white-space:nowrap; }
.source-actions,.source-footer { display:flex; align-items:center; gap:var(--space-2); }
.source-actions { flex-wrap:nowrap; }
.source-footer { flex-wrap:wrap; }
.source-fields { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--space-4); min-width:0; margin:0; padding:0; border:0; }
.source-fields [data-slot="field"] { min-width:0; }
.source-fields [data-slot="field"] > [data-slot="field-label"] { color:var(--text-color-2); }
.source-checkbox { display:flex; align-items:center; gap:var(--space-2); }
.source-full { grid-column:1/-1; }
.source-footer { justify-content:flex-end; margin-top:var(--space-6); }
.source-message { margin:0; padding:var(--space-3) var(--space-6); color:var(--text-color-2); overflow-wrap:anywhere; }
.source-form .source-message { padding:var(--space-3) 0; }
.error { color:rgb(var(--error-color)); }
@media(max-width:560px) { .sources-heading { align-items:flex-start; flex-direction:column; padding:var(--space-4); }.source-fields { grid-template-columns:minmax(0,1fr); }.source-full { grid-column:1; }.source-footer { justify-content:flex-start; } }
</style>
