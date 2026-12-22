<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Button } from '@/components/ui/button'
import AppSheet from '@/components/common/AppSheet.vue'
import { formatChineseDateTime } from '@/utils/dateDisplay'
import { toError } from '@/utils/errors'
import type { AccessAudit, AccessRole } from '@/api/generated/types.gen'
import type { Page } from '@/types/api'
import type { User } from '@/types/auth'

const props = defineProps<{
  open: boolean
  users: User[]
  roles: AccessRole[]
  fetchAudits: (page: number, pageSize: number, signal?: AbortSignal) => Promise<Page<AccessAudit>>
}>()

const emit = defineEmits<{ 'update:open': [value: boolean] }>()

const page = ref(1)
const pageSize = 20
const total = ref(0)
const items = ref<AccessAudit[]>([])
const loading = ref(false)
const error = ref('')
let controller: AbortController | null = null

const userNameMap = computed(() => {
  const map = new Map<string, string>()
  for (const user of props.users) {
    map.set(user.user_id, user.display_name)
    if (user.external_id) map.set(String(user.external_id), user.display_name)
  }
  return map
})

const roleNameMap = computed(() => {
  const map = new Map<string, string>()
  for (const role of props.roles) map.set(role.role_id, role.name)
  return map
})

const actionLabels: Record<string, string> = {
  create: '创建角色',
  update: '修改角色',
  delete: '删除角色',
  assign: '分配角色',
  unassign: '解除角色',
}

function actionLabel(action: string) {
  return actionLabels[action] || action
}

function subjectLabel(item: AccessAudit) {
  if (item.action === 'create' || item.action === 'update' || item.action === 'delete') {
    return item.updated?.name || item.previous?.name || roleNameMap.value.get(item.subject_id) || item.subject_id
  }
  return userNameMap.value.get(item.subject_id) || item.subject_id
}

function diffLabel(item: AccessAudit) {
  const prev = item.previous ? `${item.previous.name}（${item.previous.permissions.length} 页）` : '无'
  const next = item.updated ? `${item.updated.name}（${item.updated.permissions.length} 页）` : '无'
  if (item.action === 'create' && item.updated) return `设为 ${next}`
  if (item.action === 'delete' && item.previous) return `删除 ${prev}`
  if (item.action === 'unassign' && item.previous) return `移除 ${prev}，恢复普通工人`
  if (item.previous && !item.updated) return `移除 ${prev}`
  if (!item.previous && item.updated) return `设为 ${next}`
  return `${prev} → ${next}`
}

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

async function load(targetPage = page.value) {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  error.value = ''
  try {
    const res = await props.fetchAudits(targetPage, pageSize, current.signal)
    if (controller !== current || current.signal.aborted) return
    items.value = res.items
    total.value = res.total
    page.value = res.page
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') return
    if (controller === current) error.value = toError(caught).message
  } finally {
    if (controller === current) loading.value = false
  }
}

watch(() => props.open, isOpen => {
  if (isOpen) {
    page.value = 1
    load(1).catch(() => {})
  } else {
    controller?.abort()
  }
})
</script>

<template>
  <AppSheet :model-value="open" width="840px" title="授权记录" @update:model-value="emit('update:open', $event)">
    <p class="mt-0 mb-3 text-[12px] text-muted-foreground">
      记录自定义角色的创建、修改、删除、分配与解除。
    </p>
    <div v-if="loading && !items.length" class="py-12 text-center text-xs text-muted-foreground" role="status">
      正在读取授权记录…
    </div>
    <div v-else-if="error" class="flex flex-col items-center justify-center gap-3 py-12 text-center" role="alert">
      <p class="m-0 text-xs text-destructive">{{ error }}</p>
      <Button variant="outline" size="sm" @click="load(page)">重试</Button>
    </div>
    <div v-else-if="!items.length" class="py-12 text-center text-xs text-muted-foreground" role="status">
      暂无授权变更记录
    </div>
    <div v-else class="overflow-x-auto rounded-xl border border-border">
      <table class="w-full min-w-[740px] table-fixed border-separate border-spacing-0 text-[12.5px]">
        <colgroup>
          <col style="width: 192px" />
          <col style="width: 96px" />
          <col style="width: 92px" />
          <col style="width: 112px" />
          <col />
        </colgroup>
        <thead>
          <tr class="bg-muted/50 text-left text-[12px] font-semibold text-muted-foreground">
            <th class="border-b border-border px-3 py-2.5">操作时间</th>
            <th class="border-b border-border px-3 py-2.5">操作人</th>
            <th class="border-b border-border px-3 py-2.5">操作类型</th>
            <th class="border-b border-border px-3 py-2.5">操作对象</th>
            <th class="border-b border-border px-3 py-2.5">变更内容</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-border">
          <tr v-for="item in items" :key="item.audit_id" class="hover:bg-foreground/[0.02]">
            <td class="truncate px-3 py-2.5 tabular-nums text-muted-foreground" :title="formatChineseDateTime(item.operated_at)">
              {{ formatChineseDateTime(item.operated_at) }}
            </td>
            <td class="truncate px-3 py-2.5 font-medium text-foreground" :title="item.actor_name">{{ item.actor_name }}</td>
            <td class="truncate px-3 py-2.5 text-muted-foreground">{{ actionLabel(item.action) }}</td>
            <td class="truncate px-3 py-2.5 text-foreground" :title="subjectLabel(item)">{{ subjectLabel(item) }}</td>
            <td class="truncate px-3 py-2.5 text-muted-foreground" :title="diffLabel(item)">{{ diffLabel(item) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <template #footer>
      <div class="flex w-full items-center justify-between gap-2 text-[12px] text-muted-foreground">
        <span class="tabular-nums">共 {{ total }} 条记录</span>
        <div class="flex items-center gap-1">
          <Button variant="outline" size="xs" :disabled="loading || page <= 1" @click="load(page - 1)">上一页</Button>
          <span class="px-2 tabular-nums text-foreground">{{ page }} / {{ totalPages }}</span>
          <Button variant="outline" size="xs" :disabled="loading || page >= totalPages" @click="load(page + 1)">下一页</Button>
        </div>
      </div>
    </template>
  </AppSheet>
</template>
