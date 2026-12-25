<script setup lang="ts">
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { Empty, EmptyDescription } from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { computed, reactive, ref } from 'vue'
import { toast } from 'vue-sonner'
import { Pencil, Plus, Trash2 } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Field, FieldError, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import AppSheet from '@/components/common/AppSheet.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'
import { toError } from '@/utils/errors'
import type { AccessCatalog, AccessRole, ChangeRole, Permission, SaveRole } from '@/api/generated/types.gen'
import type { User } from '@/types/auth'

const props = defineProps<{
  catalog: AccessCatalog
  users: User[]
  loading: boolean
  saving: boolean
  createRole: (data: SaveRole) => Promise<AccessRole>
  updateRole: (id: string, data: ChangeRole) => Promise<AccessRole>
  deleteRole: (id: string, data: { revision: number }) => Promise<unknown>
}>()

const permissionMap = computed(() => {
  const map = new Map<string, Permission>()
  for (const perm of props.catalog.permissions) map.set(perm.key, perm)
  return map
})

const memberCountByRole = computed(() => {
  const counts = new Map<string, number>()
  for (const user of props.users) {
    const id = user.access?.role_id
    if (!id) continue
    counts.set(id, (counts.get(id) ?? 0) + 1)
  }
  return counts
})

// Dynamic grouping driven strictly by backend catalog.permissions.
const GROUP_DEFS = [
  { id: 'home', label: '首页与概览', keys: new Set(['admin-home', 'cutting-home']) },
  { id: 'reports', label: '生产报表', keys: new Set(['leadership-report', 'workshop-report', 'equipment-report', 'welding-report', 'profile-cutting-report']) },
  { id: 'production', label: '生产业务', keys: new Set(['cutting-dispatch', 'alarm-center', 'automation']) },
  { id: 'other', label: '其他功能', keys: new Set(['pdm-statistics', 'model-usage']) },
] as const

const managementGroups = computed(() => {
  const assigned = new Set<string>()
  const groups = GROUP_DEFS.map(def => {
    const items = props.catalog.permissions.filter(p => p.key !== 'worker-tasks' && def.keys.has(p.key))
    for (const item of items) assigned.add(item.key)
    return { id: def.id, label: def.label, items }
  })
  const extras = props.catalog.permissions.filter(p => p.key !== 'worker-tasks' && !assigned.has(p.key))
  if (extras.length) {
    const otherGroup = groups.find(g => g.id === 'other')
    if (otherGroup) otherGroup.items.push(...extras)
    else groups.push({ id: 'other', label: '其他功能', items: extras })
  }
  return groups.filter(g => g.items.length > 0)
})

const workerPermission = computed(() => props.catalog.permissions.find(p => p.key === 'worker-tasks') ?? null)

function rolePermLabels(role: AccessRole) {
  return role.permissions.map(key => permissionMap.value.get(key)?.name || key)
}

function isWorkerRole(role: AccessRole) {
  return role.permissions.length === 1 && role.permissions[0] === 'worker-tasks'
}

function memberCount(roleId: string) {
  return memberCountByRole.value.get(roleId) ?? 0
}

// Role editor drawer state.
const editor = reactive({
  open: false,
  mode: 'create' as 'create' | 'edit',
  roleId: '',
  revision: 0,
  name: '',
  permissions: [] as string[],
  initialName: '',
  initialPermissions: [] as string[],
  error: '',
  mutexNotice: '',
})

const editorDirty = computed(() => {
  if (!editor.open) return false
  if (editor.name.trim() !== editor.initialName.trim()) return true
  const a = [...editor.permissions].sort().join(',')
  const b = [...editor.initialPermissions].sort().join(',')
  return a !== b
})

const canDiscardEditor = useUnsavedChanges(editorDirty, '离开将丢弃尚未保存的角色配置。', computed(() => props.saving))

const RESERVED_ROLE_NAMES = new Set(['admin', 'worker', 'member', '管理员', '超级管理员', '工人'])

const nameError = computed(() => {
  const trimmed = editor.name.trim()
  if (!trimmed) return ''
  if (trimmed.length > 64) return '角色名称最多 64 个字符'
  if (RESERVED_ROLE_NAMES.has(trimmed.toLowerCase())) return '该名称为系统保留名称，请换一个名称'
  const duplicate = props.catalog.roles.some(role =>
    role.name.trim() === trimmed && (editor.mode === 'create' || role.role_id !== editor.roleId))
  return duplicate ? '角色名称已存在，请换一个名称' : ''
})

function openCreate() {
  editor.mode = 'create'
  editor.roleId = ''
  editor.revision = 0
  editor.name = ''
  editor.permissions = []
  editor.initialName = ''
  editor.initialPermissions = []
  editor.error = ''
  editor.mutexNotice = ''
  editor.open = true
}

function openEdit(role: AccessRole) {
  editor.mode = 'edit'
  editor.roleId = role.role_id
  editor.revision = role.revision
  editor.name = role.name
  editor.permissions = [...role.permissions]
  editor.initialName = role.name
  editor.initialPermissions = [...role.permissions]
  editor.error = ''
  editor.mutexNotice = ''
  editor.open = true
}

async function closeEditor() {
  if (!editor.open) return
  if (await canDiscardEditor('关闭将丢弃尚未保存的角色配置。')) {
    editor.open = false
    editor.error = ''
    editor.mutexNotice = ''
  }
}

function groupSelectedCount(items: Permission[]) {
  return items.filter(item => editor.permissions.includes(item.key)).length
}

function groupState(items: Permission[]): boolean | 'indeterminate' {
  const count = groupSelectedCount(items)
  if (count === 0) return false
  if (count === items.length) return true
  return 'indeterminate'
}

function toggleGroup(items: Permission[], checked: boolean) {
  const keys = items.map(item => item.key)
  if (checked) {
    const hadWorker = editor.permissions.includes('worker-tasks')
    const merged = new Set(editor.permissions.filter(k => k !== 'worker-tasks'))
    for (const key of keys) merged.add(key)
    editor.permissions = [...merged]
    if (hadWorker) editor.mutexNotice = '已自动取消「我的任务确认」，管理端页面与工人端不可混选。'
  } else {
    editor.permissions = editor.permissions.filter(k => !keys.includes(k))
    editor.mutexNotice = ''
  }
}

function togglePermission(key: string, checked: boolean) {
  if (key === 'worker-tasks') {
    if (checked) {
      const hadMgmt = editor.permissions.some(k => k !== 'worker-tasks')
      editor.permissions = ['worker-tasks']
      editor.mutexNotice = hadMgmt ? '已自动取消管理端页面，「我的任务确认」必须单独授权。' : ''
    } else {
      editor.permissions = []
      editor.mutexNotice = ''
    }
    return
  }
  if (checked) {
    const hadWorker = editor.permissions.includes('worker-tasks')
    const next = new Set(editor.permissions.filter(k => k !== 'worker-tasks'))
    next.add(key)
    editor.permissions = [...next]
    if (hadWorker) editor.mutexNotice = '已自动取消「我的任务确认」，管理端页面与工人端不可混选。'
  } else {
    editor.permissions = editor.permissions.filter(k => k !== key)
  }
}

async function submitEditor() {
  if (props.saving) return
  const trimmedName = editor.name.trim()
  if (!trimmedName) {
    editor.error = '请输入角色名称'
    return
  }
  if (nameError.value) {
    editor.error = nameError.value
    return
  }
  if (!editor.permissions.length) {
    editor.error = '请至少选择一个授权页面'
    return
  }
  editor.error = ''
  try {
    if (editor.mode === 'create') {
      await props.createRole({ name: trimmedName, permissions: [...editor.permissions] })
      toast.success(`已创建角色「${trimmedName}」`)
    } else {
      await props.updateRole(editor.roleId, {
        name: trimmedName,
        permissions: [...editor.permissions],
        revision: editor.revision,
      })
      toast.success(`已保存角色「${trimmedName}」`)
    }
    editor.open = false
  } catch (caught) {
    editor.error = toError(caught).message
  }
}

const deleteError = ref('')
async function confirmDelete(role: AccessRole) {
  if (props.saving) return
  deleteError.value = ''
  try {
    await props.deleteRole(role.role_id, { revision: role.revision })
    toast.success(`已删除角色「${role.name}」`)
  } catch (caught) {
    deleteError.value = toError(caught).message
  }
}
</script>

<template>
  <div class="flex flex-col gap-4">
    <FeedbackAlert v-if="deleteError" severity="error">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <span>{{ deleteError }}</span>
        <Button size="xs" variant="outline" @click="deleteError = ''">关闭</Button>
      </div>
    </FeedbackAlert>

    <section class="overflow-hidden rounded-[var(--surface-radius)] border border-border bg-card" aria-label="自定义角色列表">
      <header class="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div class="flex items-baseline gap-2.5">
          <h2 class="m-0 text-[14px] font-semibold tracking-[-0.01em] text-foreground">自定义角色</h2>
          <span class="text-[12px] tabular-nums text-muted-foreground">{{ catalog.roles.length }} 个角色</span>
        </div>
        <Button
          size="sm"
          class="bg-foreground text-background hover:bg-foreground/90"
          :disabled="!catalog.permissions.length || loading"
          @click="openCreate"
        >
          <Plus class="size-3.5" />
          新建角色
        </Button>
      </header>

      <div v-if="loading && !catalog.roles.length" class="px-5 py-10 text-center text-xs text-muted-foreground" role="status">
        <Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取角色配置…
      </div>
      <Empty v-else-if="!catalog.roles.length" class="gap-3 px-5 py-12 md:px-5">
        <EmptyDescription>尚未创建自定义角色</EmptyDescription>
        <Button
          size="sm"
          variant="outline"
          :disabled="!catalog.permissions.length"
          @click="openCreate"
        >
          <Plus class="size-3.5" />
          创建第一个角色
        </Button>
      </Empty>
      <div v-else class="table-viewport">
        <Table class="settings-table w-full border-separate border-spacing-0">
          <TableCaption class="sr-only">角色权限表</TableCaption>
          <TableHeader>
            <TableRow class="bg-muted/50 text-left font-semibold text-muted-foreground">
              <TableHead scope="col" class="border-b border-border py-2.5 pr-3 pl-5">角色名称</TableHead>
              <TableHead scope="col" class="border-b border-border px-3 py-2.5">已授权页面</TableHead>
              <TableHead scope="col" class="border-b border-border px-3 py-2.5 text-right">关联人员</TableHead>
              <TableHead scope="col" class="border-b border-border py-2.5 pr-5 pl-3 text-right">操作</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody class="divide-y divide-border">
            <TableRow v-for="role in catalog.roles" :key="role.role_id" class="transition-colors hover:bg-foreground/[0.025]">
              <TableCell class="h-12 truncate py-0 pr-3 pl-5 align-middle">
                <div class="table-text flex items-center gap-2">
                  <strong class="truncate font-medium text-foreground" :title="role.name">{{ role.name }}</strong>
                  <span
                    v-if="isWorkerRole(role)"
                    class="shrink-0 rounded-full bg-(--home-weld-soft) px-2 py-0.5 text-[12px] font-medium text-(--home-weld-text)"
                  >
                    工人端
                  </span>
                </div>
              </TableCell>
              <TableCell class="h-12 truncate px-3 py-0 align-middle text-muted-foreground" :title="rolePermLabels(role).join('、')">
                <span class="table-text">
                  <span class="mr-2 tabular-nums font-medium text-foreground">{{ role.permissions.length }} 页</span>
                  {{ rolePermLabels(role).join(' · ') }}
                </span>
              </TableCell>
              <TableCell class="h-12 px-3 py-0 text-right align-middle tabular-nums text-foreground">
                {{ memberCount(role.role_id) }} 人
              </TableCell>
              <TableCell class="h-12 py-0 pr-5 pl-3 text-right align-middle whitespace-nowrap">
                <div class="inline-flex items-center justify-end gap-1">
                  <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px]" @click="openEdit(role)">
                    <Pencil class="size-3.5" />
                    编辑
                  </Button>
                  <Button
                    v-if="memberCount(role.role_id) > 0"
                    variant="ghost"
                    size="sm"
                    class="h-7 px-2 text-[12px] text-muted-foreground opacity-45"
                    disabled
                    :title="`仍有 ${memberCount(role.role_id)} 人绑定此角色，请先在「人员授权」中解除`"
                  >
                    <Trash2 class="size-3.5" />
                    删除
                  </Button>
                  <ConfirmDelete
                    v-else
                    :title="`删除角色「${role.name}」`"
                    action="删除角色"
                    :disabled="saving"
                    @confirm="confirmDelete(role)"
                  >
                    <template #trigger>
                      <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px] text-muted-foreground hover:bg-(--home-err-soft) hover:text-(--home-err-text)">
                        <Trash2 class="size-3.5" />
                        删除
                      </Button>
                    </template>
                    删除后不可恢复。当前无人员绑定此角色。
                  </ConfirmDelete>
                </div>
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>
    </section>

    <!-- 创建 / 编辑角色抽屉 -->
    <AppSheet
      :model-value="editor.open"
      width="560px"
      :title="editor.mode === 'create' ? '新建角色' : `编辑角色 · ${editor.initialName}`"
      :dismiss-outside="false"
      :dismiss-escape="!saving"
      @update:model-value="open => { if (!open) closeEditor() }"
    >
      <div class="flex flex-col gap-5">
        <Field v-slot="{ controlId }" class="grid gap-1.5">
          <FieldLabel :for="controlId" class="text-[12.5px] font-medium text-foreground">角色名称</FieldLabel>
          <Input
            :id="controlId"
            v-model="editor.name"
            :maxlength="64"
            :disabled="saving"
            placeholder="例如：生产日报查看、车间主管"
            autocomplete="off"
          />
          <FieldError v-if="nameError" class="text-xs text-destructive">{{ nameError }}</FieldError>
        </Field>

        <div class="flex flex-col gap-3">
          <div class="flex items-baseline justify-between gap-2">
            <span class="text-[12.5px] font-medium text-foreground">授权页面</span>
            <span class="text-[12px] tabular-nums text-muted-foreground">已选 {{ editor.permissions.length }} / {{ catalog.permissions.length }} 个页面</span>
          </div>

          <FeedbackAlert v-if="editor.mutexNotice" severity="warning">{{ editor.mutexNotice }}</FeedbackAlert>

          <!-- 管理端分组 -->
          <div
            v-for="group in managementGroups"
            :key="group.id"
            class="overflow-hidden rounded-xl border border-border bg-background"
          >
            <div class="flex items-center justify-between gap-2 border-b border-border bg-muted/40 px-3.5 py-2">
              <Label class="cursor-pointer text-[12.5px] leading-normal font-semibold text-foreground">
                <Checkbox
                  :model-value="groupState(group.items)"
                  :disabled="saving"
                  @update:model-value="val => toggleGroup(group.items, val === true)"
                />
                <span>{{ group.label }}</span>
              </Label>
              <span class="text-[12px] tabular-nums text-muted-foreground">
                {{ groupSelectedCount(group.items) }} / {{ group.items.length }}
              </span>
            </div>
            <div class="grid grid-cols-1 gap-1 p-2 sm:grid-cols-2">
              <Label
                v-for="perm in group.items"
                :key="perm.key"
                class="cursor-pointer rounded-lg px-2.5 py-2 text-[13px] leading-normal font-normal text-foreground transition-colors hover:bg-muted/60"
                :class="editor.permissions.includes(perm.key) ? 'bg-(--home-cut-soft)/60 font-medium' : ''"
              >
                <Checkbox
                  :model-value="editor.permissions.includes(perm.key)"
                  :disabled="saving"
                  @update:model-value="val => togglePermission(perm.key, val === true)"
                />
                <span class="truncate" :title="perm.name">{{ perm.name }}</span>
              </Label>
            </div>
          </div>

          <!-- 工人端独立授权 -->
          <div v-if="workerPermission" class="overflow-hidden rounded-xl border border-(--home-weld)/30 bg-(--home-weld-soft)/35">
            <div class="flex items-center justify-between gap-2 border-b border-(--home-weld)/20 px-3.5 py-2">
              <span class="text-[12.5px] font-semibold text-(--home-weld-text)">工人端（单独授权）</span>
              <span class="text-[12px] text-muted-foreground">不可与管理端页面混选</span>
            </div>
            <div class="p-2">
              <Label class="cursor-pointer rounded-lg px-2.5 py-2 text-[13px] leading-normal font-normal text-foreground hover:bg-background/70">
                <Checkbox
                  :model-value="editor.permissions.includes(workerPermission.key)"
                  :disabled="saving"
                  @update:model-value="val => togglePermission(workerPermission!.key, val === true)"
                />
                <span class="font-medium">{{ workerPermission.name }}</span>
              </Label>
            </div>
          </div>
        </div>

        <p v-if="editor.mode === 'edit'" class="m-0 text-[12px] text-muted-foreground">
          调整页面权限保存后，该角色下的所有成员需要重新登录以生效；仅修改名称不影响登录状态。
        </p>

        <FieldError v-if="editor.error" class="text-xs text-destructive">{{ editor.error }}</FieldError>
      </div>

      <template #footer>
        <Button variant="outline" type="button" :disabled="saving" @click="closeEditor">取消</Button>
        <Button
          type="button"
          class="bg-foreground text-background hover:bg-foreground/90"
          :disabled="saving || !editor.name.trim() || !editor.permissions.length || Boolean(nameError) || (editor.mode === 'edit' && !editorDirty)"
          :loading="saving"
          @click="submitEditor"
        >
          {{ saving ? '保存中' : editor.mode === 'create' ? '创建角色' : '保存修改' }}
        </Button>
      </template>
    </AppSheet>
  </div>
</template>
