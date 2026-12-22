<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { AlertTriangle, ChevronDown, Search, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Field, FieldDescription, FieldError, FieldLabel } from '@/components/ui/field'
import ActionInput from '@/components/common/ActionInput.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { session } from '@/state/session'
import { toError } from '@/utils/errors'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'
import type { AccessCatalog, AccessRole, AssignmentWritable, Permission } from '@/api/generated/types.gen'
import type { HrPerson, User } from '@/types/auth'

const props = defineProps<{
  catalog: AccessCatalog
  users: User[]
  members: User[]
  loading: boolean
  saving: boolean
  assignRole: (data: AssignmentWritable) => Promise<unknown>
  searchHr: (query: string, signal?: AbortSignal) => Promise<{ items: HrPerson[] }>
}>()

const keyword = ref('')
const roleFilter = ref('all')
const page = ref(1)
const pageSize = 10

const hrResults = ref<HrPerson[]>([])
const hrSearching = ref(false)
const hrError = ref('')
const hrSubmitted = ref('')
let hrController: AbortController | null = null

const permissionMap = computed(() => {
  const map = new Map<string, Permission>()
  for (const perm of props.catalog.permissions) map.set(perm.key, perm)
  return map
})

const userByExternalId = computed(() => {
  const map = new Map<string, User>()
  for (const user of props.users) {
    if (user.external_id) map.set(String(user.external_id), user)
  }
  return map
})

const memberIdSet = computed(() => new Set(props.members.map(user => user.user_id)))

function roleLabel(user: User) {
  if (user.role === 'admin') return '全局管理员'
  if (user.access?.name) return user.access.name
  return '普通工人'
}

function sourceLabel(user: User) {
  return user.auth_source === 'hr_database' ? 'HR 数据库' : '本地账号'
}

function isProtectedLocalAdmin(user: User) {
  return user.role === 'admin' && user.auth_source !== 'hr_database'
}

function isSelf(user: User) {
  return user.user_id === session.user?.user_id
}

function canAssignUser(user: User) {
  return memberIdSet.value.has(user.user_id) && !isSelf(user) && !isProtectedLocalAdmin(user)
}

function canUnbindUser(user: User) {
  return Boolean(user.access?.role_id) && !isSelf(user) && !isProtectedLocalAdmin(user)
}

const filteredUsers = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return props.users.filter(user => {
    if (roleFilter.value === 'admin' && user.role !== 'admin') return false
    if (roleFilter.value === 'worker' && (user.role === 'admin' || user.access)) return false
    if (!['all', 'admin', 'worker'].includes(roleFilter.value) && user.access?.role_id !== roleFilter.value) return false
    if (!q) return true
    return [user.display_name, user.group_no, user.company_no, user.username]
      .some(field => field?.toLowerCase().includes(q))
  })
})

const totalPages = computed(() => Math.max(1, Math.ceil(filteredUsers.value.length / pageSize)))
const pagedUsers = computed(() => {
  const current = Math.min(page.value, totalPages.value)
  const start = (current - 1) * pageSize
  return filteredUsers.value.slice(start, start + pageSize)
})

watch([keyword, roleFilter], () => { page.value = 1 })
watch(() => filteredUsers.value.length, () => {
  if (page.value > totalPages.value) page.value = totalPages.value
})

async function runHrSearch(targetQuery?: string) {
  const q = (targetQuery ?? keyword.value).trim()
  if (!q) return
  hrController?.abort()
  const controller = new AbortController()
  hrController = controller
  hrSearching.value = true
  hrError.value = ''
  hrSubmitted.value = q
  try {
    const res = await props.searchHr(q, controller.signal)
    if (hrController !== controller || controller.signal.aborted) return
    hrResults.value = res.items
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') return
    if (hrController === controller) {
      hrResults.value = []
      hrError.value = toError(caught).message
    }
  } finally {
    if (hrController === controller) hrSearching.value = false
  }
}

function clearHrSearch() {
  hrController?.abort()
  hrResults.value = []
  hrError.value = ''
  hrSubmitted.value = ''
}

// Assignment modal state.
const dialog = reactive({
  open: false,
  targetName: '',
  targetAccount: '',
  userId: null as string | null,
  externalId: null as string | null,
  expectedRoleId: null as string | null,
  currentRoleName: '',
  targetIsHrAdmin: false,
  initialRoleId: '',
  selectedRoleId: '',
  password: '',
  error: '',
})

const selectedRole = computed<AccessRole | null>(() =>
  props.catalog.roles.find(role => role.role_id === dialog.selectedRoleId) ?? null)

const selectedRolePages = computed(() =>
  (selectedRole.value?.permissions ?? []).map(key => permissionMap.value.get(key)?.name || key))

const needsAdminPassword = computed(() => dialog.targetIsHrAdmin)
const dialogDirty = computed(() => dialog.open && (
  dialog.selectedRoleId !== dialog.initialRoleId
  || Boolean(dialog.password)
))
const canDiscard = useUnsavedChanges(dialogDirty, '离开将丢弃尚未提交的授权设置。', computed(() => props.saving))

function openForUser(user: User) {
  dialog.targetName = user.display_name
  dialog.targetAccount = user.group_no || user.company_no || user.username
  dialog.userId = user.user_id
  dialog.externalId = null
  dialog.expectedRoleId = user.access?.role_id ?? null
  dialog.currentRoleName = roleLabel(user)
  dialog.targetIsHrAdmin = user.role === 'admin' && user.auth_source === 'hr_database'
  const defaultRoleId = user.access?.role_id ?? props.catalog.roles.at(0)?.role_id ?? ''
  dialog.initialRoleId = defaultRoleId
  dialog.selectedRoleId = defaultRoleId
  dialog.password = ''
  dialog.error = ''
  dialog.open = true
}

function openForHrPerson(person: HrPerson) {
  // Strictly match local account by external_id (never name or employee number).
  const matched = userByExternalId.value.get(String(person.external_id))
  dialog.targetName = person.display_name
  dialog.targetAccount = [person.group_no, person.company_no].filter(Boolean).join(' · ')
  dialog.userId = matched ? matched.user_id : null
  dialog.externalId = matched ? null : person.external_id
  dialog.expectedRoleId = matched?.access?.role_id ?? null
  dialog.currentRoleName = matched ? roleLabel(matched) : '尚未登录本站'
  dialog.targetIsHrAdmin = matched
    ? matched.role === 'admin' && matched.auth_source === 'hr_database'
    : Boolean(person.is_admin)
  const defaultRoleId = matched?.access?.role_id ?? props.catalog.roles.at(0)?.role_id ?? ''
  dialog.initialRoleId = defaultRoleId
  dialog.selectedRoleId = defaultRoleId
  dialog.password = ''
  dialog.error = ''
  dialog.open = true
}

function resetDialog() {
  dialog.open = false
  dialog.password = ''
  dialog.error = ''
  dialog.userId = null
  dialog.externalId = null
}

async function closeDialog() {
  if (dialog.open && await canDiscard('关闭将丢弃尚未提交的授权设置。')) resetDialog()
}

async function submitAssignment() {
  if (props.saving || !selectedRole.value) return
  if (needsAdminPassword.value && !dialog.password) {
    dialog.error = '降级全局管理员需要输入当前管理员密码'
    return
  }
  dialog.error = ''
  const payload: AssignmentWritable = {
    expected_role_id: dialog.expectedRoleId,
    role_id: selectedRole.value.role_id,
    revision: selectedRole.value.revision,
    ...(dialog.userId ? { user_id: dialog.userId } : { external_id: dialog.externalId }),
    ...(needsAdminPassword.value ? { current_password: dialog.password } : {}),
  }
  try {
    await props.assignRole(payload)
    toast.success(`已将 ${dialog.targetName} 授权为「${selectedRole.value.name}」`)
    resetDialog()
    if (hrSubmitted.value) await runHrSearch(hrSubmitted.value)
  } catch (caught) {
    dialog.error = toError(caught).message
  }
}

const unbindError = ref('')
async function confirmUnbind(user: User) {
  if (props.saving || !user.access?.role_id) return
  unbindError.value = ''
  try {
    // Unbind uses user_id, role_id=null, omits revision.
    await props.assignRole({
      user_id: user.user_id,
      expected_role_id: user.access.role_id,
      role_id: null,
    })
    toast.success(`已解除 ${user.display_name} 的「${user.access.name}」角色，已恢复普通工人身份`)
  } catch (caught) {
    unbindError.value = toError(caught).message
  }
}

function initialOf(name: string | undefined) {
  return (name?.trim() || '人').slice(0, 1).toUpperCase()
}

function hrMatch(person: HrPerson) {
  return userByExternalId.value.get(String(person.external_id))
}

function hrDisabledReason(person: HrPerson) {
  if (!props.catalog.roles.length) return '请先在「角色管理」中创建角色'
  const matched = hrMatch(person)
  if (!matched) return ''
  if (isSelf(matched)) return '不能修改当前登录账号'
  if (isProtectedLocalAdmin(matched)) return '受保护的本地账号'
  if (!canAssignUser(matched)) return '暂不可授权'
  return ''
}

onBeforeUnmount(() => {
  hrController?.abort()
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <div
      v-if="unbindError"
      role="alert"
      class="flex items-center justify-between gap-3 rounded-xl bg-(--home-err-soft) px-4 py-2.5 text-[12.5px] text-(--home-err-text)"
    >
      <span>{{ unbindError }}</span>
      <Button size="xs" variant="outline" @click="unbindError = ''">关闭</Button>
    </div>

    <section class="overflow-hidden rounded-2xl border border-border bg-card" aria-label="人员角色授权">
      <!-- 顶部筛选栏 -->
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div class="flex flex-wrap items-center gap-2.5">
          <div class="w-[260px] shrink-0 max-w-full">
            <ActionInput
              v-model="keyword"
              name="assignment_keyword"
              :maxlength="64"
              autocomplete="off"
              placeholder="搜索姓名、集团工号或公司工号…"
              @clear="clearHrSearch"
              @keyup.enter="runHrSearch()"
            />
          </div>
          <div class="relative w-[176px] shrink-0">
            <select
              v-model="roleFilter"
              aria-label="按角色筛选"
              class="h-8 w-full appearance-none rounded-md border border-input bg-card pr-8 pl-2.5 text-[12.5px] text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
            >
              <option value="all">全部角色</option>
              <option value="admin">全局管理员</option>
              <option value="worker">普通工人（未分配）</option>
              <option v-for="role in catalog.roles" :key="role.role_id" :value="role.role_id">{{ role.name }}</option>
            </select>
            <ChevronDown class="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          </div>
          <Button
            variant="outline"
            size="sm"
            class="h-8 shrink-0"
            :disabled="!keyword.trim() || hrSearching"
            :loading="hrSearching"
            @click="runHrSearch()"
          >
            <Search v-if="!hrSearching" class="size-3.5" />
            搜索 HR 人员
          </Button>
        </div>
        <span class="text-[12px] tabular-nums text-muted-foreground">共 {{ filteredUsers.length }} 个账号</span>
      </div>

      <!-- HR 搜索结果区 -->
      <div v-if="hrSubmitted && !hrSearching" class="border-b border-border bg-muted/25">
        <div class="flex items-center justify-between px-5 py-2 text-[12px] text-muted-foreground">
          <span>HR 人员库检索「{{ hrSubmitted }}」</span>
          <Button variant="ghost" size="xs" @click="clearHrSearch">收起</Button>
        </div>
        <p v-if="hrError" role="alert" class="m-0 px-5 pb-3 text-xs text-destructive">{{ hrError }}</p>
        <p v-else-if="!hrResults.length" role="status" class="m-0 px-5 pb-3 text-xs text-muted-foreground">未在 HR 目录找到匹配人员</p>
        <div v-else class="divide-y divide-border border-t border-border">
          <div
            v-for="person in hrResults"
            :key="person.external_id"
            class="flex items-center justify-between gap-4 px-5 py-2.5"
          >
            <div class="flex min-w-0 items-center gap-3">
              <span class="grid size-7 shrink-0 place-items-center rounded-full bg-background text-[12px] font-semibold text-foreground" aria-hidden="true">
                {{ initialOf(person.display_name) }}
              </span>
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <strong class="truncate text-[13px] font-semibold text-foreground">{{ person.display_name }}</strong>
                  <span v-if="hrMatch(person)?.role === 'admin' || person.is_admin" class="rounded-full bg-foreground px-2 py-0.5 text-[12px] font-medium text-background">全局管理员</span>
                  <span v-else-if="hrMatch(person)?.access" class="rounded-full bg-(--home-cut-soft) px-2 py-0.5 text-[12px] font-medium text-(--home-cut-text)">{{ hrMatch(person)?.access?.name }}</span>
                  <span v-else class="rounded-full bg-muted px-2 py-0.5 text-[12px] text-muted-foreground">{{ hrMatch(person) ? '普通工人' : '未登录本站' }}</span>
                </div>
                <div class="system-code truncate text-[12px] text-muted-foreground">
                  {{ person.group_no || '—' }}<template v-if="person.company_no"> · 公司工号 {{ person.company_no }}</template>
                </div>
              </div>
            </div>
            <Button
              size="sm"
              variant="outline"
              :disabled="Boolean(hrDisabledReason(person))"
              :title="hrDisabledReason(person) || undefined"
              @click="openForHrPerson(person)"
            >
              {{ hrMatch(person) && !canAssignUser(hrMatch(person)!) && !isSelf(hrMatch(person)!) && !isProtectedLocalAdmin(hrMatch(person)!)
                ? '暂不可授权'
                : hrMatch(person)?.access ? '更换角色' : '分配角色' }}
            </Button>
          </div>
        </div>
      </div>

      <!-- 账号列表 -->
      <div v-if="loading && !users.length" class="px-5 py-10 text-center text-xs text-muted-foreground" role="status">
        正在读取账号列表…
      </div>
      <div v-else-if="!pagedUsers.length" class="px-5 py-10 text-center text-xs text-muted-foreground" role="status">
        当前筛选条件下暂无账号
      </div>
      <div v-else class="overflow-x-auto">
        <table class="w-full min-w-[780px] table-fixed border-separate border-spacing-0 text-[13px]">
          <colgroup>
            <col style="width: 18%" />
            <col style="width: 15%" />
            <col style="width: 15%" />
            <col style="width: 18%" />
            <col style="width: 120px" />
            <col style="width: 184px" />
          </colgroup>
          <thead>
            <tr class="bg-muted/50 text-left text-[12px] font-semibold text-muted-foreground">
              <th class="border-b border-border py-2.5 pr-3 pl-5">姓名</th>
              <th class="border-b border-border px-3 py-2.5">集团工号</th>
              <th class="border-b border-border px-3 py-2.5">公司工号</th>
              <th class="border-b border-border px-3 py-2.5">当前角色</th>
              <th class="border-b border-border px-3 py-2.5">账号来源</th>
              <th class="border-b border-border py-2.5 pr-5 pl-3 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-border">
            <tr v-for="user in pagedUsers" :key="user.user_id" class="transition-colors hover:bg-foreground/[0.025]">
              <td class="h-12 truncate py-0 pr-3 pl-5 align-middle">
                <div class="flex items-center gap-2">
                  <strong class="truncate font-semibold text-foreground" :title="user.display_name">{{ user.display_name }}</strong>
                  <span v-if="isSelf(user)" class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[12px] font-medium text-muted-foreground">当前</span>
                </div>
              </td>
              <td class="system-code h-12 truncate px-3 py-0 align-middle text-[12.5px] text-foreground" :title="user.group_no || user.username">{{ user.group_no || '—' }}</td>
              <td class="system-code h-12 truncate px-3 py-0 align-middle text-[12.5px] text-muted-foreground" :title="user.company_no || undefined">{{ user.company_no || '—' }}</td>
              <td class="h-12 truncate px-3 py-0 align-middle">
                <span v-if="user.role === 'admin'" class="inline-flex rounded-full bg-foreground px-2 py-0.5 text-[12px] font-medium text-background">全局管理员</span>
                <span v-else-if="user.access" class="inline-flex rounded-full bg-(--home-cut-soft) px-2 py-0.5 text-[12px] font-medium text-(--home-cut-text)" :title="user.access.name">{{ user.access.name }}</span>
                <span v-else class="text-[12.5px] text-muted-foreground">普通工人</span>
              </td>
              <td class="h-12 px-3 py-0 align-middle text-[12px] text-muted-foreground whitespace-nowrap">
                {{ sourceLabel(user) }}
              </td>
              <td class="h-12 py-0 pr-5 pl-3 text-right align-middle whitespace-nowrap">
                <span v-if="isSelf(user)" class="text-[12px] text-muted-foreground">当前账号</span>
                <span v-else-if="isProtectedLocalAdmin(user)" class="text-[12px] text-muted-foreground">受保护</span>
                <div v-else-if="canAssignUser(user) || canUnbindUser(user)" class="inline-flex items-center justify-end gap-1">
                  <Button
                    v-if="canAssignUser(user)"
                    variant="ghost"
                    size="sm"
                    class="h-7 px-2 text-[12px]"
                    :disabled="!catalog.roles.length"
                    :title="!catalog.roles.length ? '请先在「角色管理」中创建角色' : undefined"
                    @click="openForUser(user)"
                  >
                    {{ user.access ? '更换角色' : '分配角色' }}
                  </Button>
                  <ConfirmDelete
                    v-if="canUnbindUser(user)"
                    :title="`解除「${user.access?.name}」`"
                    action="解除角色"
                    :disabled="saving"
                    @confirm="confirmUnbind(user)"
                  >
                    <template #trigger>
                      <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px] text-muted-foreground hover:bg-(--home-err-soft) hover:text-(--home-err-text)">
                        解除
                      </Button>
                    </template>
                    解除后，<strong>{{ user.display_name }}</strong> 将恢复普通工人身份（不会删除或停用账号）。
                  </ConfirmDelete>
                </div>
                <span v-else class="text-[12px] text-muted-foreground" title="当前账号未满足角色授权条件">暂不可授权</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 分页 -->
      <div v-if="filteredUsers.length > pageSize" class="flex items-center justify-between gap-2 border-t border-border px-5 py-2.5 text-[12px] text-muted-foreground">
        <span class="tabular-nums">第 {{ (page - 1) * pageSize + 1 }}–{{ Math.min(page * pageSize, filteredUsers.length) }} 条，共 {{ filteredUsers.length }} 条</span>
        <div class="flex items-center gap-1">
          <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px]" :disabled="page <= 1" @click="page--">上一页</Button>
          <span class="px-2 tabular-nums text-foreground">{{ page }} / {{ totalPages }}</span>
          <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px]" :disabled="page >= totalPages" @click="page++">下一页</Button>
        </div>
      </div>
    </section>

    <!-- 分配 / 更换角色弹窗 -->
    <AppDialog
      label="分配角色"
      :model-value="dialog.open"
      :dismiss-outside="false"
      :dismiss-escape="!saving"
      @update:model-value="visible => { if (!visible) closeDialog() }"
    >
      <div class="w-full max-w-[460px] rounded-2xl border border-border bg-card p-5 shadow-lg" aria-labelledby="assign-dialog-title" tabindex="-1">
        <header class="flex items-center justify-between gap-3">
          <h2 id="assign-dialog-title" class="m-0 text-[16px] font-semibold tracking-[-0.015em] text-foreground">
            {{ dialog.expectedRoleId ? '更换角色' : '分配角色' }}
          </h2>
          <Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="saving" @click="closeDialog">
            <X class="size-4" />
          </Button>
        </header>

        <div class="mt-4 flex items-center justify-between gap-3 rounded-xl bg-muted/65 px-3.5 py-2.5">
          <div class="flex min-w-0 items-center gap-3">
            <span class="grid size-8 shrink-0 place-items-center rounded-full bg-background text-[12.5px] font-semibold text-foreground" aria-hidden="true">
              {{ initialOf(dialog.targetName) }}
            </span>
            <div class="min-w-0">
              <strong class="block truncate text-[13.5px] font-semibold text-foreground">{{ dialog.targetName }}</strong>
              <span class="system-code block truncate text-[12px] text-muted-foreground">{{ dialog.targetAccount }}</span>
            </div>
          </div>
          <span class="shrink-0 rounded-full bg-background px-2 py-0.5 text-[12px] font-medium text-muted-foreground">{{ dialog.currentRoleName }}</span>
        </div>

        <div
          v-if="needsAdminPassword"
          class="mt-3 flex items-start gap-2 rounded-lg bg-(--home-weld-soft) px-3 py-2.5 text-[12px] leading-relaxed text-(--home-weld-text)"
        >
          <AlertTriangle class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>该人员当前为全局管理员。分配自定义角色后将同时撤销其管理员身份，且目标账号在所有设备上需要重新登录。</span>
        </div>

        <div class="mt-4 grid gap-3">
          <Field v-slot="{ controlId }" class="grid gap-1.5">
            <FieldLabel :for="controlId" class="text-[12.5px] font-medium text-foreground">目标角色</FieldLabel>
            <div class="relative">
              <select
                :id="controlId"
                v-model="dialog.selectedRoleId"
                :disabled="saving"
                class="h-9 w-full appearance-none rounded-md border border-input bg-card pr-8 pl-3 text-[13px] text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
              >
                <option v-for="role in catalog.roles" :key="role.role_id" :value="role.role_id">{{ role.name }}</option>
              </select>
              <ChevronDown class="pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            </div>
          </Field>

          <div v-if="selectedRole" class="rounded-xl border border-border bg-muted/30 p-3">
            <div class="mb-2 flex items-center justify-between text-[12px] text-muted-foreground">
              <span>该角色包含的页面</span>
              <span class="tabular-nums">{{ selectedRolePages.length }} 个</span>
            </div>
            <div class="flex flex-wrap gap-1.5">
              <span
                v-for="label in selectedRolePages"
                :key="label"
                class="rounded-md border border-border/80 bg-card px-2 py-0.5 text-[12px] text-foreground"
              >
                {{ label }}
              </span>
            </div>
          </div>

          <Field v-if="needsAdminPassword" v-slot="{ controlId }" class="grid gap-1.5">
            <FieldLabel :for="controlId" class="text-[12.5px] font-medium text-foreground">当前管理员密码</FieldLabel>
            <ActionInput
              :id="controlId"
              v-model="dialog.password"
              :disabled="saving"
              name="current_admin_password"
              type="password"
              :maxlength="128"
              autocomplete="current-password"
              required
              @keyup.enter="submitAssignment"
            />
            <FieldDescription class="text-[12px] text-muted-foreground">
              确认撤销对方管理员身份，不会保存该密码。
            </FieldDescription>
          </Field>
        </div>

        <FieldError v-if="dialog.error" class="mt-3 text-xs text-destructive">{{ dialog.error }}</FieldError>

        <footer class="mt-5 flex justify-end gap-2 px-0 pb-0">
          <Button variant="outline" type="button" :disabled="saving" @click="closeDialog">取消</Button>
          <Button
            type="button"
            class="bg-foreground text-background hover:bg-foreground/90"
            :disabled="saving || !selectedRole || (dialog.expectedRoleId !== null && dialog.selectedRoleId === dialog.expectedRoleId) || (needsAdminPassword && !dialog.password)"
            :loading="saving"
            @click="submitAssignment"
          >
            {{ saving ? '提交中' : '确认授权' }}
          </Button>
        </footer>
      </div>
    </AppDialog>
  </div>
</template>
