<script setup lang="ts">
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Button } from '@/components/ui/button'
import { Item, ItemActions, ItemContent, ItemDescription } from '@/components/ui/item'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getMagicBox, importMagicBox, saveMagicBox } from '@/api/configuration'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { getDeviceId } from '@/state/deviceContext'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'
import { toError } from '@/utils/errors'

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
  <section class="magic-box-card overflow-hidden rounded-[var(--surface-radius)] border border-border bg-card" aria-labelledby="magic-box-title" :aria-busy="busy">
    <header class="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
      <div>
        <h3 id="magic-box-title" class="m-0 text-[14px] font-semibold tracking-[-0.01em] text-foreground">魔盒派发</h3>
      </div>
      <div class="flex items-center gap-2">
        <Button size="sm" variant="outline" :disabled="busy" @click="submit('load')">重新读取</Button>
        <Button
          v-if="saved"
          type="submit"
          form="magic-box-form"
          size="sm"
          class="bg-foreground text-background hover:bg-foreground/90 disabled:opacity-40"
          :loading="busy"
          :disabled="busy || !canSave"
        >
          保存魔盒配置
        </Button>
      </div>
    </header>
    <p v-if="!saved && busy" role="status" class="px-5 py-4 text-xs text-muted-foreground">正在读取魔盒配置…</p>
    <form v-if="saved" id="magic-box-form" class="space-y-3.5 px-5 py-4" @submit.prevent="submit('save')" @input="message = ''">
      <Item v-if="saved.can_import" variant="muted" size="sm" class="border-border px-3.5 py-2.5">
        <ItemContent class="min-w-0 basis-64">
          <ItemDescription class="line-clamp-none text-xs text-pretty">从原派发数据源一次导入网关、凭据和机床列表。导入后只使用 PostgreSQL 中的配置。</ItemDescription>
        </ItemContent>
        <ItemActions>
          <Button size="sm" variant="outline" :disabled="busy || dirty" @click="submit('import')">导入并保存旧配置</Button>
        </ItemActions>
      </Item>
      <FieldGroup class="grid grid-cols-1 gap-3.5 lg:grid-cols-[2fr_1fr_1fr]">
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId" class="text-[11.5px] font-medium text-muted-foreground">魔盒网关</FieldLabel>
          <Input :id="controlId" v-model="gateway" :disabled="busy" name="box_gateway" autocomplete="off" placeholder="http://主机地址:端口" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId" class="text-[11.5px] font-medium text-muted-foreground">Token</FieldLabel>
          <ActionInput :id="controlId" v-model="token" :disabled="busy" type="password" name="box_token" autocomplete="new-password"
            :placeholder="needsKeys ? '请输入 Token' : '留空保留原值'" />
        </Field>
        <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
          <FieldLabel :for="controlId" class="text-[11.5px] font-medium text-muted-foreground">Secret</FieldLabel>
          <ActionInput :id="controlId" v-model="secret" :disabled="busy" type="password" name="box_secret" autocomplete="new-password"
            :placeholder="needsKeys ? '请输入 Secret' : '留空保留原值'" />
        </Field>
      </FieldGroup>
      <Field v-slot="{ controlId }" class="grid min-w-0 gap-1.5">
        <FieldLabel :for="controlId" class="text-[11.5px] font-medium text-muted-foreground">派发机床 IP（每行一个 IPv4 地址）</FieldLabel>
        <Textarea :id="controlId" v-model="addresses" class="system-code" :disabled="busy" name="box_ips" autocomplete="off" :rows="3"
          placeholder="尚未添加机床" />
      </Field>
      <p class="m-0 text-[11.5px]" :class="invalidIps ? 'text-destructive' : 'text-muted-foreground'" :role="invalidIps ? 'alert' : undefined">
        {{ invalidIps ? '请检查 IP 格式并移除重复地址。' : (ips.length ? '首行机床为默认派发目标。' : '白名单为空，无法派发任务。') }}
      </p>
    </form>
    <div v-if="error || message" class="space-y-2 border-t border-border px-5 py-3">
      <FeedbackAlert v-if="error" severity="error" role="alert">{{ error }}</FeedbackAlert>
      <FeedbackAlert v-if="message" severity="success" role="status">{{ message }}</FeedbackAlert>
    </div>
  </section>
</template>

<style scoped>
@container admin-main (min-width: 1520px) {
  .magic-box-card > header {
    padding: 16px 24px;
  }
  .magic-box-card > form {
    padding: 20px 24px;
  }
}
</style>
