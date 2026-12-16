<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { NAlert, NButton, NInput } from 'naive-ui'
import { getMagicBox, importMagicBox, saveMagicBox } from '../api/configuration'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import { getDeviceId } from '../api/deviceContext'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { toError } from '../utils/errors'

const queryKey = ['settings', 'magic-box', getDeviceId()]
const { data: saved, isFetching, refetch } = useQuery({
  queryKey, enabled: false, queryFn: ({ signal }) => getMagicBox(signal),
}, queryClient)
const gateway = ref('')
const token = ref('')
const secret = ref('')
const addresses = ref('')
const { mutateAsync, isPending } = useMutation({
  mutationKey: queryKey,
  mutationFn: (action: 'save' | 'import') => {
    const signal = controller.signal
    signal.throwIfAborted()
    if (!queryClient.getQueryData(queryKey) || !saved.value) throw new DOMException('会话已切换', 'AbortError')
    const revision = saved.value.revision
    return action === 'import' ? importMagicBox(revision, signal)
      : saveMagicBox({ gateway: gateway.value.trim(), token: token.value || undefined,
        secret: secret.value || undefined, machine_ips: ips.value, revision }, signal)
  },
  onSuccess: result => { if (isMounted() && queryClient.getQueryData(queryKey)) queryClient.setQueryData(queryKey, result) },
}, queryClient)
const busy = computed(() => isFetching.value || isPending.value)
const error = ref('')
const message = ref('')
const controller = new AbortController()
const dirty = computed(() => Boolean(saved.value && (gateway.value !== saved.value.gateway || token.value ||
  secret.value || addresses.value !== saved.value.machine_ips.join('\n'))))
const canDiscard = useUnsavedChanges(dirty, '离开会丢弃未保存的魔盒配置。', busy)
const needsKeys = computed(() => !saved.value?.configured || gateway.value.trim().replace(/\/$/, '') !== saved.value.gateway)
const ips = computed(() => addresses.value.split('\n').map(line => line.trim()).filter(Boolean))
const invalidIps = computed(() => new Set(ips.value).size !== ips.value.length || ips.value.some(ip =>
  ip.split('.').length !== 4 || ip.split('.').some(part => !/^(0|[1-9]\d{0,2})$/.test(part) || Number(part) > 255)))
const canSave = computed(() => dirty.value && gateway.value.trim() && !invalidIps.value &&
  (!needsKeys.value || (token.value && secret.value)))

const isMounted = () => !controller.signal.aborted
async function submit(action: 'load' | 'save' | 'import') {
  if (action === 'load' && dirty.value && !await canDiscard('重新读取会丢弃未保存的魔盒配置。')) return
  if (busy.value || !isMounted()) return
  if (action === 'import' && (!saved.value?.can_import || dirty.value)) return
  if (action === 'save' && !canSave.value) return
  error.value = message.value = ''
  try {
    const result = action === 'load' ? (await refetch({ throwOnError: true })).data : await mutateAsync(action)
    if (!result || controller.signal.aborted) return
    gateway.value = result.gateway
    addresses.value = result.machine_ips.join('\n')
    token.value = secret.value = ''
    if (action !== 'load') message.value = '已保存到 PostgreSQL，各进程将在下次配置检查时生效。'
  } catch (caught) {
    if (!controller.signal.aborted) error.value = toError(caught).message
  }
}
onMounted(() => submit('load'))
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <section class="panel magic-box" aria-labelledby="magic-box-title" :aria-busy="busy">
    <header>
      <h3 id="magic-box-title">魔盒派发</h3>
      <NButton size="small" :disabled="busy" @click="submit('load')">重新读取</NButton>
    </header>
    <p v-if="!saved && busy" role="status">正在读取魔盒配置…</p>
    <form v-if="saved" @submit.prevent="submit('save')" @input="message = ''">
      <div v-if="saved.can_import" class="import">
        <span>从原派发数据源一次导入网关、凭据和机床列表。导入后只使用 PostgreSQL 中的配置。</span>
        <NButton :disabled="busy || dirty" @click="submit('import')">导入并保存旧配置</NButton>
      </div>
      <div class="fields">
        <label>魔盒网关
          <NInput v-model:value="gateway" :disabled="busy" :input-props="{ name: 'box_gateway', autocomplete: 'off' }" placeholder="http://主机地址:端口" />
        </label>
        <label>Token
          <NInput v-model:value="token" :disabled="busy" type="password" :input-props="{ name: 'box_token', autocomplete: 'new-password' }"
            :placeholder="needsKeys ? '请输入 Token' : '留空保留原值'" />
        </label>
        <label>Secret
          <NInput v-model:value="secret" :disabled="busy" type="password" :input-props="{ name: 'box_secret', autocomplete: 'new-password' }"
            :placeholder="needsKeys ? '请输入 Secret' : '留空保留原值'" />
        </label>
        <label class="machines">派发机床 IP（每行一个 IPv4 地址）
          <NInput v-model:value="addresses" :disabled="busy" type="textarea" :input-props="{ name: 'box_ips', autocomplete: 'off' }" :rows="3"
            placeholder="尚未添加机床" />
        </label>
      </div>
      <footer>
        <span v-if="invalidIps" role="alert">请检查 IP 格式并移除重复地址。</span>
        <span v-else>{{ ips.length ? '首行机床为默认派发目标。' : '白名单为空，无法派发任务。' }}</span>
        <NButton attr-type="submit" type="primary" :loading="busy" :disabled="busy || !canSave">保存魔盒配置</NButton>
      </footer>
    </form>
    <NAlert v-if="error" type="error" role="alert">{{ error }}</NAlert>
    <NAlert v-if="message" type="success" role="status">{{ message }}</NAlert>
  </section>
</template>

<style scoped>
.magic-box { padding: var(--space-4); margin-bottom: var(--space-4); }
header, footer, .import { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
h3 { margin: 0; font-size: var(--font-section-title); }
.fields { display: grid; grid-template-columns: 2fr 1fr 1fr; gap: var(--space-3); }
label { display: grid; gap: var(--gap-compact); min-width: 0; }
.machines { grid-column: 1 / -1; }
.fields, footer, .import, .n-alert { margin-top: var(--space-3); }
span { color: var(--text-color-3); }
span[role="alert"] { color: rgb(var(--error-color)); }
</style>
