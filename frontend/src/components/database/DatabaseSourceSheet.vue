<script setup lang="ts">
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { Field, FieldLabel, FieldSet } from '@/components/ui/field'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Checkbox } from '@/components/ui/checkbox'
import NumberField from '@/components/common/NumberField.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import AppSheet from '@/components/common/AppSheet.vue'
import { saveDatabaseSource, testDatabaseSource } from '@/api/configuration.ts'
import type { ConnectionTestResult, DatabaseSourceRequestWritable, DatabaseSourceView } from '@/api/generated/types.gen'
import { computed, ref, watch } from 'vue'
import { toError } from '@/utils/errors'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges.ts'

export type SourceDraft = Required<DatabaseSourceRequestWritable>

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{ source: DatabaseSourceView | null; deviceSourceIds: ReadonlySet<string> }>()
const emit = defineEmits<{ saved: [] }>()

function defaults(engine: SourceDraft['engine'] = 'sqlserver'): SourceDraft {
  return {
    id: '',
    name: '',
    engine,
    enabled: true,
    host: '',
    port: engine === 'mysql' ? 3306 : 1433,
    database: '',
    username: '',
    password: '',
    connect_timeout: 5,
    query_timeout: 120,
    driver: 'ODBC Driver 18 for SQL Server',
    encrypt: true,
    trust_server_certificate: true,
    legacy_tls: false,
    pool_size: 4,
    sql_max_concurrent: null,
    charset: 'utf8mb4',
    readonly: true,
    isolation_level: 'REPEATABLE READ',
  }
}

function fromSource(source: DatabaseSourceView): SourceDraft {
  const { password_configured: _p, configured: _c, references: _r, ...fields } = source
  return { ...defaults(source.engine), ...fields, password: '' }
}

const draft = ref<SourceDraft>(defaults())
const automatic = computed(() => props.deviceSourceIds.has(draft.value.id))
const editing = computed(() => Boolean(props.source))
const passwordConfigured = computed(() => props.source?.password_configured ?? false)
const title = computed(() => editing.value ? `编辑数据源 · ${props.source?.name ?? ''}` : '新增数据源')
const busy = ref(false)
const dirty = ref(false)
const editorError = ref('')
const result = ref<ConnectionTestResult | null>(null)
const canDiscard = useUnsavedChanges(dirty, '离开将丢弃未保存的数据源连接参数。', busy)

watch(open, shown => {
  if (!shown) return
  draft.value = props.source ? fromSource(props.source) : defaults()
  editorError.value = ''
  result.value = null
  dirty.value = false
})

watch(draft, () => { result.value = null }, { deep: true })

function changeEngine(engine: string) {
  const next: SourceDraft['engine'] = engine === 'mysql' ? 'mysql' : 'sqlserver'
  draft.value.engine = next
  if (next !== 'sqlserver') draft.value.legacy_tls = false
  draft.value.port = next === 'mysql' ? 3306 : 1433
  result.value = null
  dirty.value = true
}

async function close() {
  if (!open.value || !await canDiscard('关闭将丢弃未保存的数据源连接参数。')) return
  open.value = false
  draft.value.password = ''
  dirty.value = false
}

async function save() {
  if (busy.value) return
  busy.value = true
  editorError.value = ''
  result.value = null
  try {
    await saveDatabaseSource({ ...draft.value, enabled: automatic.value || draft.value.enabled, password: draft.value.password || null }, !editing.value)
    dirty.value = false
    draft.value.password = ''
    open.value = false
    toast.success('数据源已保存')
    emit('saved')
  } catch (caught) {
    editorError.value = toError(caught).message
  } finally {
    busy.value = false
  }
}

async function testCurrent() {
  if (busy.value) return
  busy.value = true
  editorError.value = ''
  result.value = null
  try {
    result.value = await testDatabaseSource({ ...draft.value, password: draft.value.password || null })
  } catch (caught) {
    editorError.value = toError(caught).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AppSheet
    :model-value="open"
    width="var(--database-drawer-width)"
    :dismiss-outside="false"
    :dismiss-escape="!busy"
    :title="title"
    :closable="!busy"
    @update:model-value="shown => { if (!shown) close() }"
  >
    <form id="database-source-form" class="space-y-4" @submit.prevent="save" @input.capture="dirty = true; result = null" @change.capture="dirty = true; result = null">
      <FieldSet :disabled="busy" class="grid grid-cols-1 gap-4 border-0 p-0 sm:grid-cols-2">
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">数据源 ID</FieldLabel>
          <Input :id="controlId" v-model="draft.id" :disabled="editing || busy" aria-label="数据源 ID" required pattern="[a-z][a-z0-9_-]{0,63}" placeholder="例如 quality" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">名称</FieldLabel>
          <Input :id="controlId" v-model="draft.name" :disabled="busy" :maxlength="128" aria-label="名称" required />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">数据库类型</FieldLabel>
          <AppSelect :id="controlId" aria-label="数据库类型" :disabled="busy" :model-value="draft.engine" @update:model-value="changeEngine">
            <option value="sqlserver">SQL Server</option>
            <option value="mysql">MySQL</option>
          </AppSelect>
        </Field>
        <FieldLabel v-if="!automatic" class="flex items-center gap-2 self-end pb-2">
          <Checkbox :disabled="busy" v-model="draft.enabled" @update:model-value="dirty = true" />
          <span>启用数据源</span>
        </FieldLabel>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">服务器地址</FieldLabel>
          <Input :id="controlId" class="system-code" :disabled="busy" v-model="draft.host" aria-label="服务器地址" required autocomplete="off" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">端口</FieldLabel>
          <NumberField :id="controlId" class="system-code" :disabled="busy" v-model="draft.port" aria-label="端口" :min="1" :max="65535" @update:model-value="dirty = true" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">数据库名称</FieldLabel>
          <Input :id="controlId" :disabled="busy" v-model="draft.database" aria-label="数据库名称" required />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">只读账号</FieldLabel>
          <Input :id="controlId" :disabled="busy" v-model="draft.username" aria-label="只读账号" required autocomplete="off" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
          <FieldLabel :for="controlId">密码</FieldLabel>
          <ActionInput :id="controlId" :disabled="busy" v-model="draft.password" type="password" autocomplete="new-password" :placeholder="passwordConfigured ? '连接未变可留空，变更后请重填' : '请输入密码'" aria-label="密码" :required="(automatic || draft.enabled) && !passwordConfigured" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">连接超时（秒）</FieldLabel>
          <NumberField :id="controlId" :disabled="busy" v-model="draft.connect_timeout" aria-label="连接超时（秒）" :min="1" :max="60" @update:model-value="dirty = true" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId">查询超时（秒）</FieldLabel>
          <NumberField :id="controlId" :disabled="busy" v-model="draft.query_timeout" aria-label="查询超时（秒）" :min="1" :max="300" @update:model-value="dirty = true" />
        </Field>
        <template v-if="draft.engine === 'sqlserver'">
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5 sm:col-span-2">
            <FieldLabel :for="controlId">ODBC 驱动</FieldLabel>
            <Input :id="controlId" :disabled="busy" v-model="draft.driver" aria-label="ODBC 驱动" required />
          </Field>
          <FieldLabel class="flex items-center gap-2">
            <Checkbox :disabled="busy" v-model="draft.encrypt" @update:model-value="dirty = true" />
            <span>加密连接</span>
          </FieldLabel>
          <FieldLabel class="flex items-center gap-2">
            <Checkbox :disabled="busy" v-model="draft.trust_server_certificate" @update:model-value="dirty = true" />
            <span>信任服务器证书</span>
          </FieldLabel>
          <FieldLabel class="flex items-center gap-2 sm:col-span-2">
            <Checkbox :disabled="busy" v-model="draft.legacy_tls" @update:model-value="dirty = true" />
            <span>兼容旧版 SQL Server TLS</span>
          </FieldLabel>
          <p v-if="draft.legacy_tls" class="m-0 text-xs text-muted-foreground sm:col-span-2">仅此数据源的批量只读查询允许旧 TLS 和弱签名算法，在隔离进程中执行；仅在无法更新旧服务器时启用。</p>
        </template>
        <template v-else>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">连接池大小</FieldLabel>
            <NumberField :id="controlId" :disabled="busy" v-model="draft.pool_size" aria-label="连接池大小" :min="1" :max="4" @update:model-value="dirty = true" />
          </Field>
          <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
            <FieldLabel :for="controlId">字符集</FieldLabel>
            <Input :id="controlId" :disabled="busy" v-model="draft.charset" aria-label="字符集" required pattern="[a-zA-Z0-9_]{1,32}" />
          </Field>
          <p class="m-0 text-xs text-muted-foreground sm:col-span-2">使用只读事务和 REPEATABLE READ 一致性快照。</p>
        </template>
      </FieldSet>
      <FeedbackAlert v-if="editorError" severity="error" class="wrap-anywhere">{{ editorError }}</FeedbackAlert>
      <FeedbackAlert v-if="result" severity="success" class="wrap-anywhere">连接成功 · {{ result.elapsed_ms }} ms · {{ result.message }}</FeedbackAlert>
    </form>
    <template #footer>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <Button variant="outline" :disabled="busy" @click="testCurrent">测试当前连接</Button>
        <div class="flex items-center gap-2">
          <Button variant="outline" :disabled="busy" @click="close">取消</Button>
          <Button type="submit" form="database-source-form" class="bg-foreground text-background hover:bg-foreground/90" :loading="busy" :disabled="busy">保存数据源</Button>
        </div>
      </div>
    </template>
  </AppSheet>
</template>
