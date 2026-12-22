<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Empty } from '@/components/ui/empty'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { computed, nextTick, ref } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { ClipboardCheck, Pencil, Plus, RefreshCw, Trash2 } from '@lucide/vue'
import { queryClient } from '@/api/queryClient'
import { createProjectIssue, deleteProjectIssue, listProjectIssues, updateProjectIssue } from '@/api/projectIssues'
import type { ProjectIssue } from '@/api/generated/types.gen'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import AppSheet from '@/components/common/AppSheet.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'
import { toError } from '@/utils/errors'
import { formatChineseDateTime } from '@/utils/dateDisplay'

const props = defineProps<{ userId: string }>()
const open = ref(false)
const editor = ref<HTMLFormElement>()
const draft = ref<{ original?: ProjectIssue; title: string; notes: string }>()
const filters = [
  { id: 'all', label: '全部' },
  { id: 'open', label: '待处理' },
  { id: 'done', label: '已完成' },
] as const
const filter = ref<typeof filters[number]['id']>('all')
const queryKey = ['project-issues', props.userId]
const { data, error, isFetching, refetch } = useQuery({
  queryKey, queryFn: ({ signal }) => listProjectIssues(signal),
  refetchInterval: computed(() => open.value && !draft.value ? 30_000 : false),
}, queryClient)
const issues = computed(() => data.value ?? [])
const pending = computed(() => issues.value.filter(issue => !issue.completed_at))
const remaining = computed(() => pending.value.length)
const visible = computed(() => issues.value.filter(issue =>
  filter.value === 'all' || Boolean(issue.completed_at) === (filter.value === 'done'),
))
const latest = computed(() => issues.value.find(issue => issue.issue_id === draft.value?.original?.issue_id))
const conflict = computed(() => !!draft.value?.original && latest.value?.revision !== draft.value.original.revision)
const { mutate, isPending: saving, error: saveError, reset } = useMutation({
  mutationFn: (write: () => Promise<ProjectIssue | boolean>) => write(),
  onError: async error => {
    if (toError(error).status === 409) await refetch()
  },
  onSuccess: async () => {
    await queryClient.invalidateQueries({ queryKey })
  },
}, queryClient)
const dirty = computed(() => {
  const value = draft.value
  return !!value && (value.title !== (value.original?.title ?? '') || value.notes !== (value.original?.notes ?? ''))
})
const canDiscard = useUnsavedChanges(dirty, '关闭将丢弃未保存的问题内容。', saving)

async function show(startNew = false) {
  if (startNew && saving.value) return
  if (!saving.value) reset()
  open.value = true
  await refetch()
  if (startNew) await edit()
}

async function cancel(close = false) {
  if (!await canDiscard()) return
  draft.value = undefined
  reset()
  if (close) open.value = false
}

async function edit(issue?: ProjectIssue) {
  if (!open.value || saving.value || draft.value) return
  reset()
  draft.value = { original: issue, title: issue?.title ?? '', notes: issue?.notes ?? '' }
  await nextTick()
  editor.value?.querySelector('input')?.focus()
}

function reconcile() {
  if (!draft.value || !latest.value) return
  draft.value.original = latest.value
  reset()
}

function save() {
  if (!draft.value?.title.trim() || saving.value || conflict.value || !dirty.value) return
  const submitted = draft.value
  const { original, title, notes } = submitted
  const content = { title: title.trim(), notes: notes.trim() }
  mutate(() => original
    ? updateProjectIssue(original, content, Boolean(original.completed_at))
    : createProjectIssue(content), {
    onSuccess() {
      if (draft.value !== submitted) return
      if (!original) filter.value = 'all'
      draft.value = undefined
    },
  })
}

function toggle(issue: ProjectIssue) {
  if (saving.value || draft.value) return
  mutate(() => updateProjectIssue(issue, issue, !issue.completed_at))
}

function initials(name: string) {
  const text = name.trim()
  return /^[a-z]/i.test(text) ? text.slice(0, 2).toUpperCase() : Array.from(text)[0]
}
</script>

<template>
  <slot
    :show="() => show(false)"
    :add="() => show(true)"
    :remaining="data ? remaining : null"
    :total="data ? issues.length : null"
    :pending="pending"
    :loading="!data && isFetching"
    :saving="saving || !!draft"
    :error="error"
    :toggle-error="open ? null : saveError"
    :toggle="toggle"
    :refetch="refetch"
    :open="open"
  />
  <AppSheet :model-value="open" width="min(32rem, 100vw)" title="项目问题清单"
    :dismiss-outside="!draft" :closable="!saving" @update:model-value="value => !value && cancel(true)">
    <div class="flex flex-col gap-4">
      <div class="flex items-center gap-2">
        <div class="mr-auto min-w-0">
          <p class="text-sm font-medium">管理员共享</p>
          <p v-if="data" class="text-xs text-muted-foreground tabular-nums" role="status">
            待处理 {{ remaining }} 项 · 已完成 {{ issues.length - remaining }} / {{ issues.length }} 项
          </p>
        </div>
        <Button size="icon-sm" variant="ghost" aria-label="刷新清单" :disabled="isFetching || saving" @click="refetch()">
          <RefreshCw :class="{ 'animate-spin': isFetching }" />
        </Button>
        <Button v-if="!draft" size="sm" :disabled="saving" @click="edit()"><Plus />添加问题</Button>
      </div>
      <FeedbackAlert v-if="error" severity="error" title="清单刷新失败">
        {{ error.message }}<Button size="sm" variant="outline" :disabled="isFetching" @click="refetch()">重试</Button>
      </FeedbackAlert>
      <form v-if="draft" ref="editor" class="grid gap-3 rounded-lg border bg-muted/30 p-3" @submit.prevent="save">
        <Field class="grid gap-1.5 text-xs font-medium leading-[18px] text-muted-foreground" v-slot="{ controlId }">
          <FieldLabel :for="controlId">{{ draft.original ? '编辑问题' : '新增问题' }}</FieldLabel>
          <Input :id="controlId" v-model="draft.title" name="issue-title" required maxlength="160" placeholder="填写需要解决的问题" :disabled="saving" />
        </Field>
        <Textarea v-model="draft.notes" name="issue-notes" aria-label="问题说明和处理进展" :disabled="saving"
          maxlength="2000" rows="3" placeholder="补充问题说明或处理进展（选填）" />
        <FeedbackAlert v-if="conflict" severity="warning" :title="latest ? '其他人已修改这条问题' : '这条问题已被删除'">
          <template v-if="latest">
            <p class="whitespace-pre-wrap wrap-anywhere">最新内容（{{ latest.completed_at ? '已完成' : '待处理' }}） · {{ latest.title }} {{ latest.notes }}</p>
            <p>请在上方合并改动。保存后将替换最新内容，完成状态保持不变。</p>
            <Button size="sm" variant="outline" :disabled="saving" @click="reconcile">已核对，继续编辑</Button>
          </template>
          <p v-else>请先复制需保留的内容，再取消编辑。</p>
        </FeedbackAlert>
        <div class="flex justify-end gap-2">
          <Button size="sm" variant="outline" :disabled="saving" @click="cancel()">取消</Button>
          <Button type="submit" size="sm" :loading="saving" :disabled="!draft.title.trim() || !dirty || conflict">保存</Button>
        </div>
      </form>
      <FeedbackAlert v-if="saveError && !conflict" severity="error">{{ saveError.message }}</FeedbackAlert>
      <ToggleGroup type="single" :model-value="filter" size="sm" :spacing="1" class="w-full border-b pb-2" aria-label="按完成情况筛选">
        <ToggleGroupItem v-for="item in filters" :key="item.id" :value="item.id" @click="filter = item.id">{{ item.label }}</ToggleGroupItem>
      </ToggleGroup>
      <p v-if="!data && isFetching" role="status">正在读取清单…</p>
      <Empty v-else-if="data && !visible.length" class="grid justify-items-center gap-2 py-12 text-sm text-muted-foreground">
        <ClipboardCheck class="size-8 text-primary" />
        <p>{{ !issues.length ? '还没有问题，点击“添加问题”开始记录' : filter === 'open' ? '所有问题已完成' : '暂无已完成的问题' }}</p>
      </Empty>
      <ul v-else class="divide-y">
        <li v-for="issue in visible" :key="issue.issue_id" class="flex items-start gap-3 py-4 first:pt-0">
          <Checkbox class="mt-2" :model-value="!!issue.completed_at" :disabled="saving || !!draft"
            :aria-label="(issue.completed_at ? '重新打开' : '标记完成') + '：' + issue.title" @update:model-value="toggle(issue)" />
          <div class="min-w-0 flex-1">
            <div class="flex items-start gap-1">
              <h3 class="min-w-0 flex-1 pt-1 text-sm font-semibold leading-6 wrap-anywhere"
                :class="{ 'line-through text-muted-foreground': issue.completed_at }">{{ issue.title }}</h3>
              <Button size="icon-sm" variant="ghost" :disabled="saving || !!draft" :aria-label="'编辑：' + issue.title" @click="edit(issue)"><Pencil /></Button>
              <ConfirmDelete v-if="issue.author_id === userId" action="删除问题" :disabled="saving" @confirm="mutate(() => deleteProjectIssue(issue))">
                <template #trigger>
                  <Button size="icon-sm" variant="ghost" :disabled="saving || !!draft" :aria-label="'删除：' + issue.title"><Trash2 /></Button>
                </template>
                删除“{{ issue.title }}”后，所有管理员都将无法再查看这条记录。
              </ConfirmDelete>
            </div>
            <p v-if="issue.notes" class="mt-1 text-sm leading-relaxed whitespace-pre-wrap wrap-anywhere text-muted-foreground">{{ issue.notes }}</p>
            <div class="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
              <Avatar class="size-6" aria-hidden="true">
                <AvatarFallback class="bg-primary/10 text-xs font-medium text-primary">{{ initials(issue.author_name) }}</AvatarFallback>
              </Avatar>
              <span class="min-w-0 truncate font-medium text-foreground" :title="issue.author_name">{{ issue.author_name }}</span>
              <span class="shrink-0">填写于 {{ formatChineseDateTime(issue.created_at, '--', 'Asia/Shanghai') }}</span>
            </div>
            <p v-if="issue.completed_at" class="mt-2 text-xs text-muted-foreground">
              已完成 · {{ formatChineseDateTime(issue.completed_at, '--', 'Asia/Shanghai') }}
            </p>
          </div>
        </li>
      </ul>
    </div>
  </AppSheet>
</template>
