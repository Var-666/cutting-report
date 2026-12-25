<script setup lang="ts">
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { Empty, EmptyDescription } from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import AppPagination from '@/components/common/AppPagination.vue'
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
const requestedPage = ref(1)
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

async function load(targetPage: number) {
  controller?.abort()
  const current = new AbortController()
  controller = current
  requestedPage.value = targetPage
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

watch(() => props.open, async isOpen => {
  if (isOpen) {
    items.value = []
    total.value = 0
    page.value = 1
    await load(1)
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
      <Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取授权记录…
    </div>
    <FeedbackAlert v-else-if="error" severity="error" class="mb-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <span>第 {{ requestedPage }} 页读取失败，{{ error }}<template v-if="items.length">。仍显示第 {{ page }} 页记录。</template></span>
        <Button variant="outline" size="sm" @click="load(requestedPage)">重试</Button>
      </div>
    </FeedbackAlert>
    <div v-else-if="loading" role="status" class="py-2 text-xs text-muted-foreground">
      <Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取第 {{ requestedPage }} 页…
    </div>
    <Empty v-else-if="!items.length" role="status" class="py-12">
      <EmptyDescription>暂无授权变更记录</EmptyDescription>
    </Empty>
    <div v-if="items.length" :aria-busy="loading" class="table-viewport rounded-xl border border-border">
      <Table class="settings-table w-full border-separate border-spacing-0">
        <TableCaption class="sr-only">授权变更记录</TableCaption>
        <TableHeader>
          <TableRow class="bg-muted/50 text-left font-semibold text-muted-foreground">
            <TableHead scope="col" class="border-b border-border px-3 py-2.5">操作时间</TableHead>
            <TableHead scope="col" class="border-b border-border px-3 py-2.5">操作人</TableHead>
            <TableHead scope="col" class="border-b border-border px-3 py-2.5">操作类型</TableHead>
            <TableHead scope="col" class="border-b border-border px-3 py-2.5">操作对象</TableHead>
            <TableHead scope="col" class="border-b border-border px-3 py-2.5">变更内容</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody class="divide-y divide-border">
          <TableRow v-for="item in items" :key="item.audit_id" class="hover:bg-foreground/[0.02]">
            <TableCell class="truncate px-3 py-2.5 tabular-nums text-muted-foreground" :title="formatChineseDateTime(item.operated_at)">
              {{ formatChineseDateTime(item.operated_at) }}
            </TableCell>
            <TableCell class="truncate px-3 py-2.5 font-medium text-foreground" :title="item.actor_name"><span class="table-text">{{ item.actor_name }}</span></TableCell>
            <TableCell class="truncate px-3 py-2.5 text-muted-foreground">{{ actionLabel(item.action) }}</TableCell>
            <TableCell class="truncate px-3 py-2.5 text-foreground" :title="subjectLabel(item)"><span class="table-text">{{ subjectLabel(item) }}</span></TableCell>
            <TableCell class="truncate px-3 py-2.5 text-muted-foreground" :title="diffLabel(item)"><span class="table-text">{{ diffLabel(item) }}</span></TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>

    <template v-if="items.length" #footer>
      <div class="flex w-full items-center justify-between gap-2 text-[12px] text-muted-foreground">
        <span class="tabular-nums">共 {{ total }} 条记录</span>
        <AppPagination compact :page="page" :page-size="pageSize" :total="total" :disabled="loading" @page="load" />
      </div>
    </template>
  </AppSheet>
</template>
