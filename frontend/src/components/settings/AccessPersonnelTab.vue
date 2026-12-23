<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { AlertTriangle, Search, ShieldCheck, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Field, FieldDescription, FieldError, FieldLabel } from '@/components/ui/field'
import ActionInput from '@/components/common/ActionInput.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import AppSelect from '@/components/common/AppSelect.vue'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { session } from '@/state/session'
import { toError } from '@/utils/errors'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'
import type { AccessCatalog, AccessRole, AssignmentWritable, Permission } from '@/api/generated/types.gen'
import type { HrPerson, User } from '@/types/auth'

const ADMIN_TARGET = '__admin__'

type RoleFilter = 'authorized' | 'all' | 'admin' | 'custom' | 'worker'

interface PersonnelRow {
  key: string
  kind: 'user' | 'hr'
  user: User | null
  hr: HrPerson | null
  displayName: string
  groupNo: string
  companyNo: string
  username: string
  externalId: string | null
  isAdmin: boolean
  isProtectedLocalAdmin: boolean
  isSelf: boolean
  accessRole: AccessRole | null
  sourceLabel: string
  fromHrSearch: boolean
}

const props = defineProps<{
  catalog: AccessCatalog
  users: User[]
  members: User[]
  loading: boolean
  saving: boolean
  assignRole: (data: AssignmentWritable) => Promise<unknown>
  grantAdmin: (externalId: string, currentPassword: string) => Promise<unknown>
  revokeAdmin: (userId: string, currentPassword: string) => Promise<unknown>
  searchHr: (query: string, signal?: AbortSignal) => Promise<{ items: HrPerson[] }>
}>()

const keyword = ref('')
const roleFilter = ref<RoleFilter>('authorized')
const customRoleId = ref('all')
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
const activeAdminCount = computed(() => props.users.filter(user => user.role === 'admin' && user.active !== false).length)

const showingHrResults = computed(() =>
  Boolean(hrSubmitted.value) && keyword.value.trim() === hrSubmitted.value && !hrSearching.value)

function isSelfUser(user: User) {
  return user.user_id === session.user?.user_id
}

function isProtectedLocalAdminUser(user: User) {
  return user.role === 'admin' && user.auth_source !== 'hr_database'
}

function sourceLabelOfUser(user: User) {
  if (user.auth_source === 'hr_database') return 'HR 数据库'
  if (user.role === 'admin') return '本地应急'
  return '本地账号'
}

function canAssignUser(user: User) {
  return memberIdSet.value.has(user.user_id) && !isSelfUser(user) && !isProtectedLocalAdminUser(user)
}

function canUnbindUser(user: User) {
  return Boolean(user.access?.role_id) && !isSelfUser(user) && !isProtectedLocalAdminUser(user)
}

function canGrantAdminToRow(row: PersonnelRow) {
  if (row.isSelf || row.isProtectedLocalAdmin || row.isAdmin) return false
  if (row.accessRole) return false
  if (row.kind === 'hr') return row.hr?.active !== false && Boolean(row.externalId)
  return Boolean(row.user?.active && row.externalId && row.user.auth_source === 'hr_database')
}

function canOpenPermissionModal(row: PersonnelRow) {
  if (row.isSelf || row.isProtectedLocalAdmin) return false
  if (row.kind === 'hr') {
    if (row.hr?.active === false) return false
    return Boolean(row.externalId)
  }
  const user = row.user!
  if (row.isAdmin) {
    return canAssignUser(user) && activeAdminCount.value > 1 && props.catalog.roles.length > 0
  }
  if (row.accessRole) {
    return canAssignUser(user) && props.catalog.roles.length > 0
  }
  // Ordinary worker: can either be promoted to admin (HR account) or assigned a custom role.
  return canGrantAdminToRow(row) || (canAssignUser(user) && props.catalog.roles.length > 0)
}

function permissionDisabledReason(row: PersonnelRow) {
  if (row.isSelf) return '不能修改当前登录账号'
  if (row.isProtectedLocalAdmin) return '本地应急管理员受保护'
  if (row.kind === 'hr' && row.hr?.active === false) return '该 HR 账号已停用'
  if (row.isAdmin) {
    if (activeAdminCount.value <= 1) return '至少保留一名全局管理员'
    if (!props.catalog.roles.length) return '请先在「角色管理」中创建角色'
    if (row.user && !canAssignUser(row.user)) return '当前账号暂不可调整权限'
    return ''
  }
  if (row.accessRole) {
    if (!props.catalog.roles.length) return '请先在「角色管理」中创建角色'
    if (row.user && !canAssignUser(row.user)) return '当前账号未满足角色授权条件'
    return ''
  }
  if (!props.catalog.roles.length && !canGrantAdminToRow(row)) return '请先在「角色管理」中创建角色'
  if (row.user && !canAssignUser(row.user) && !canGrantAdminToRow(row)) return '当前账号未满足授权条件'
  return ''
}

function canRevokeAdminRow(row: PersonnelRow) {
  return Boolean(row.user && row.isAdmin && !row.isSelf && !row.isProtectedLocalAdmin)
}

function revokeDisabledReason(row: PersonnelRow) {
  if (row.isSelf) return '不能撤销当前登录账号的管理员权限'
  if (row.isProtectedLocalAdmin) return '本地应急管理员受保护'
  if (activeAdminCount.value <= 1) return '至少保留一名全局管理员'
  return ''
}

function roleBadgeText(row: PersonnelRow) {
  if (row.isAdmin) return '全局管理员'
  if (row.accessRole?.name) return row.accessRole.name
  return row.kind === 'hr' ? '未登录本站' : '普通工人'
}

function toUserRow(user: User, fromHrSearch = false): PersonnelRow {
  return {
    key: `user:${user.user_id}`,
    kind: 'user',
    user,
    hr: null,
    displayName: user.display_name,
    groupNo: user.group_no || '',
    companyNo: user.company_no || '',
    username: user.username,
    externalId: user.external_id ? String(user.external_id) : null,
    isAdmin: user.role === 'admin',
    isProtectedLocalAdmin: isProtectedLocalAdminUser(user),
    isSelf: isSelfUser(user),
    accessRole: user.access ?? null,
    sourceLabel: sourceLabelOfUser(user),
    fromHrSearch,
  }
}

function toHrRow(person: HrPerson): PersonnelRow {
  return {
    key: `hr:${person.external_id}`,
    kind: 'hr',
    user: null,
    hr: person,
    displayName: person.display_name,
    groupNo: person.group_no || '',
    companyNo: person.company_no || '',
    username: person.group_no || person.company_no || '',
    externalId: String(person.external_id),
    isAdmin: Boolean(person.is_admin),
    isProtectedLocalAdmin: false,
    isSelf: false,
    accessRole: null,
    sourceLabel: 'HR 数据库',
    fromHrSearch: true,
  }
}

function sortOrder(row: PersonnelRow) {
  if (row.isAdmin) return row.isSelf ? 0 : row.isProtectedLocalAdmin ? 1 : 2
  if (row.accessRole) return 3
  if (row.kind === 'user') return 4
  return 5
}

const filterCounts = computed(() => {
  let admin = 0
  let custom = 0
  let worker = 0
  for (const user of props.users) {
    if (user.role === 'admin') admin += 1
    else if (user.access?.role_id) custom += 1
    else worker += 1
  }
  return {
    authorized: admin + custom,
    all: props.users.length,
    admin,
    custom,
    worker,
  }
})

const filterOptions = computed<Array<{ value: RoleFilter; label: string; count: number }>>(() => [
  { value: 'authorized', label: '已授权人员', count: filterCounts.value.authorized },
  { value: 'all', label: '全部人员', count: filterCounts.value.all },
  { value: 'admin', label: '全局管理员', count: filterCounts.value.admin },
  { value: 'custom', label: '自定义角色', count: filterCounts.value.custom },
  { value: 'worker', label: '普通工人', count: filterCounts.value.worker },
])

function matchesFilter(user: User) {
  if (roleFilter.value === 'all') return true
  if (roleFilter.value === 'authorized') return user.role === 'admin' || Boolean(user.access?.role_id)
  if (roleFilter.value === 'admin') return user.role === 'admin'
  if (roleFilter.value === 'custom') {
    if (!user.access?.role_id) return false
    return customRoleId.value === 'all' || user.access.role_id === customRoleId.value
  }
  return user.role !== 'admin' && !user.access?.role_id
}

function matchesKeyword(fields: Array<string | null | undefined>, q: string) {
  if (!q) return true
  return fields.some(field => field?.toLowerCase().includes(q))
}

// Unified single table rows: local users + deduplicated HR directory matches (strictly by external_id).
const unifiedRows = computed<PersonnelRow[]>(() => {
  const q = keyword.value.trim().toLowerCase()
  const rows: PersonnelRow[] = []
  const seenUserIds = new Set<string>()
  const seenExternalIds = new Set<string>()

  for (const user of props.users) {
    if (!matchesFilter(user)) continue
    if (!matchesKeyword([user.display_name, user.group_no, user.company_no, user.username], q)) continue
    seenUserIds.add(user.user_id)
    if (user.external_id) seenExternalIds.add(String(user.external_id))
    rows.push(toUserRow(user))
  }

  if (showingHrResults.value && !hrError.value) {
    for (const person of hrResults.value) {
      const extId = String(person.external_id)
      const matched = userByExternalId.value.get(extId)
      if (matched) {
        if (seenUserIds.has(matched.user_id)) continue
        seenUserIds.add(matched.user_id)
        seenExternalIds.add(extId)
        rows.push(toUserRow(matched, true))
      } else if (!seenExternalIds.has(extId)) {
        seenExternalIds.add(extId)
        rows.push(toHrRow(person))
      }
    }
  }

  return rows.sort((a, b) => sortOrder(a) - sortOrder(b))
})

// Hint when keyword finds local accounts outside the currently selected filter.
const hiddenLocalMatchCount = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  if (!q || roleFilter.value === 'all') return 0
  return props.users.filter(user =>
    !matchesFilter(user)
    && matchesKeyword([user.display_name, user.group_no, user.company_no, user.username], q),
  ).length
})

const totalPages = computed(() => Math.max(1, Math.ceil(unifiedRows.value.length / pageSize)))
const currentPage = computed(() => Math.min(page.value, totalPages.value))
const pagedRows = computed(() => {
  const start = (currentPage.value - 1) * pageSize
  return unifiedRows.value.slice(start, start + pageSize)
})

watch([keyword, roleFilter, customRoleId], () => {
  page.value = 1
})
watch(roleFilter, next => {
  if (next !== 'custom') customRoleId.value = 'all'
})
watch(() => props.catalog.roles, roles => {
  if (customRoleId.value !== 'all' && !roles.some(role => role.role_id === customRoleId.value)) {
    customRoleId.value = 'all'
  }
})
watch(() => unifiedRows.value.length, () => {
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

// Unified permission modal (covers assign role, switch role, demote HR admin, and grant HR admin).
const permDialog = reactive({
  open: false,
  title: '分配权限',
  targetName: '',
  targetAccount: '',
  targetCompanyNo: '',
  userId: null as string | null,
  externalId: null as string | null,
  expectedRoleId: null as string | null,
  currentRoleLabel: '',
  currentIsAdmin: false,
  targetIsHrAdmin: false,
  canSelectAdmin: false,
  adminDisabledReason: '',
  initialTarget: '',
  selectedTarget: '',
  password: '',
  error: '',
})

const selectedCustomRole = computed<AccessRole | null>(() =>
  permDialog.selectedTarget === ADMIN_TARGET
    ? null
    : props.catalog.roles.find(role => role.role_id === permDialog.selectedTarget) ?? null)

const selectedRolePages = computed(() =>
  (selectedCustomRole.value?.permissions ?? []).map(key => permissionMap.value.get(key)?.name || key))

const selectingAdmin = computed(() => permDialog.selectedTarget === ADMIN_TARGET)
const permNeedsPassword = computed(() => permDialog.targetIsHrAdmin || selectingAdmin.value)
const permUnchanged = computed(() => {
  if (!permDialog.selectedTarget) return true
  if (permDialog.currentIsAdmin && selectingAdmin.value) return true
  if (permDialog.expectedRoleId !== null && permDialog.selectedTarget === permDialog.expectedRoleId) return true
  return false
})

// Separate revoke admin confirmation modal (preserves password confirmation and clear warning).
const revokeDialog = reactive({
  open: false,
  user: null as User | null,
  password: '',
  error: '',
})

const anyDialogDirty = computed(() =>
  (permDialog.open && (permDialog.selectedTarget !== permDialog.initialTarget || Boolean(permDialog.password)))
  || (revokeDialog.open && Boolean(revokeDialog.password)),
)
const canDiscard = useUnsavedChanges(anyDialogDirty, '离开将丢弃尚未提交的权限设置并清除已输入的密码。', computed(() => props.saving))

function openPermissionModal(row: PersonnelRow) {
  const matched = row.user ?? (row.externalId ? userByExternalId.value.get(row.externalId) ?? null : null)
  const isAdmin = matched ? matched.role === 'admin' : row.isAdmin
  const expectedRoleId = matched?.access?.role_id ?? null
  const isHrAdmin = Boolean(isAdmin && (matched ? matched.auth_source === 'hr_database' : true))
  const canGrant = canGrantAdminToRow(row)

  let adminDisabledReason = ''
  if (isAdmin) adminDisabledReason = '当前已是全局管理员'
  else if (expectedRoleId) adminDisabledReason = '已有自定义角色的成员须先解除角色，才能授予全局管理员'
  else if (!canGrant) adminDisabledReason = '仅已启用的 HR 数据库账号可授予全局管理员'

  let defaultTarget = ''
  if (expectedRoleId) defaultTarget = expectedRoleId
  else if (props.catalog.roles.length) defaultTarget = props.catalog.roles[0].role_id
  else if (canGrant) defaultTarget = ADMIN_TARGET

  permDialog.title = isAdmin || expectedRoleId ? '修改权限' : '分配权限'
  permDialog.targetName = row.displayName
  permDialog.targetAccount = row.groupNo || row.username || '—'
  permDialog.targetCompanyNo = row.companyNo
  permDialog.userId = matched ? matched.user_id : null
  permDialog.externalId = matched ? (matched.external_id ? String(matched.external_id) : null) : row.externalId
  permDialog.expectedRoleId = expectedRoleId
  permDialog.currentRoleLabel = roleBadgeText(row)
  permDialog.currentIsAdmin = isAdmin
  permDialog.targetIsHrAdmin = isHrAdmin
  permDialog.canSelectAdmin = canGrant
  permDialog.adminDisabledReason = adminDisabledReason
  permDialog.initialTarget = defaultTarget
  permDialog.selectedTarget = defaultTarget
  permDialog.password = ''
  permDialog.error = ''
  permDialog.open = true
}

function resetPermDialog() {
  permDialog.open = false
  permDialog.password = ''
  permDialog.error = ''
  permDialog.userId = null
  permDialog.externalId = null
}

async function closePermDialog() {
  if (permDialog.open && await canDiscard('关闭将丢弃尚未提交的权限设置。')) resetPermDialog()
}

async function submitPermission() {
  if (props.saving || !permDialog.selectedTarget || permUnchanged.value) return
  if (permNeedsPassword.value && !permDialog.password) {
    permDialog.error = selectingAdmin.value
      ? '授予全局管理员需要输入当前管理员密码'
      : '降级全局管理员需要输入当前管理员密码'
    return
  }
  permDialog.error = ''
  try {
    if (selectingAdmin.value) {
      if (!permDialog.canSelectAdmin || !permDialog.externalId) {
        permDialog.error = permDialog.adminDisabledReason || '当前账号不支持授予全局管理员'
        return
      }
      await props.grantAdmin(permDialog.externalId, permDialog.password)
      toast.success(`已授予 ${permDialog.targetName} 全局管理员权限`)
    } else {
      const role = selectedCustomRole.value
      if (!role) return
      const payload: AssignmentWritable = {
        expected_role_id: permDialog.expectedRoleId,
        role_id: role.role_id,
        revision: role.revision,
        ...(permDialog.userId ? { user_id: permDialog.userId } : { external_id: permDialog.externalId }),
        ...(permDialog.targetIsHrAdmin ? { current_password: permDialog.password } : {}),
      }
      await props.assignRole(payload)
      toast.success(`已将 ${permDialog.targetName} 授权为「${role.name}」`)
    }
    resetPermDialog()
    if (hrSubmitted.value) await runHrSearch(hrSubmitted.value)
  } catch (caught) {
    permDialog.error = toError(caught).message
  }
}

function openRevokeModal(user: User) {
  revokeDialog.user = user
  revokeDialog.password = ''
  revokeDialog.error = ''
  revokeDialog.open = true
}

function resetRevokeDialog() {
  revokeDialog.open = false
  revokeDialog.user = null
  revokeDialog.password = ''
  revokeDialog.error = ''
}

async function closeRevokeDialog() {
  if (revokeDialog.open && await canDiscard('关闭将清除已输入的管理员密码。')) resetRevokeDialog()
}

async function submitRevokeAdmin() {
  if (props.saving || !revokeDialog.user || !revokeDialog.password) return
  revokeDialog.error = ''
  const targetName = revokeDialog.user.display_name
  try {
    await props.revokeAdmin(revokeDialog.user.user_id, revokeDialog.password)
    toast.success(`已撤销 ${targetName} 的全局管理员权限，已恢复普通工人身份`)
    resetRevokeDialog()
    if (hrSubmitted.value) await runHrSearch(hrSubmitted.value)
  } catch (caught) {
    revokeDialog.error = toError(caught).message
  }
}

const actionError = ref('')
async function confirmUnbind(user: User) {
  if (props.saving || !user.access?.role_id) return
  actionError.value = ''
  try {
    // Unbind uses user_id, role_id=null, omits revision.
    await props.assignRole({
      user_id: user.user_id,
      expected_role_id: user.access.role_id,
      role_id: null,
    })
    toast.success(`已解除 ${user.display_name} 的「${user.access.name}」角色，已恢复普通工人身份`)
    if (hrSubmitted.value) await runHrSearch(hrSubmitted.value)
  } catch (caught) {
    actionError.value = toError(caught).message
  }
}

function initialOf(name: string | undefined) {
  return (name?.trim() || '人').slice(0, 1).toUpperCase()
}

onBeforeUnmount(() => {
  hrController?.abort()
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <div
      v-if="actionError"
      role="alert"
      class="flex items-center justify-between gap-3 rounded-xl bg-(--home-err-soft) px-4 py-2.5 text-[12.5px] text-(--home-err-text)"
    >
      <span>{{ actionError }}</span>
      <Button size="xs" variant="outline" @click="actionError = ''">关闭</Button>
    </div>

    <section class="overflow-hidden rounded-2xl border border-border bg-card" aria-label="人员权限列表">
      <!-- 顶部统一筛选与搜索栏 -->
      <div class="personnel-toolbar flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div class="flex flex-wrap items-center gap-2">
          <div
            class="filter-track inline-flex flex-wrap items-center gap-0.5 rounded-lg p-[3px]"
            role="group"
            aria-label="按角色范围筛选"
          >
            <button
              v-for="opt in filterOptions"
              :key="opt.value"
              type="button"
              data-slot="role-filter-pill"
              class="filter-pill inline-flex h-7 cursor-pointer items-center gap-1 rounded-[6px] border-0 bg-transparent px-2.5 text-[12.5px] transition-colors outline-none"
              :aria-pressed="roleFilter === opt.value"
              @click="roleFilter = opt.value"
            >
              <span>{{ opt.label }}</span>
              <span class="tabular-nums opacity-60">{{ opt.count }}</span>
            </button>
          </div>

          <div v-if="roleFilter === 'custom' && catalog.roles.length > 1" class="w-[156px] shrink-0">
            <AppSelect
              v-model="customRoleId"
              aria-label="按具体自定义角色筛选"
              class="[&_[data-slot=select-trigger]]:h-8 [&_[data-slot=select-trigger]]:text-[12.5px]"
            >
              <option value="all">全部自定义角色</option>
              <option v-for="role in catalog.roles" :key="role.role_id" :value="role.role_id">{{ role.name }}</option>
            </AppSelect>
          </div>
        </div>

        <form class="flex flex-wrap items-center gap-2" role="search" aria-label="搜索人员" @submit.prevent="runHrSearch()">
          <div class="personnel-search-box shrink-0 max-w-full">
            <ActionInput
              v-model="keyword"
              name="personnel_keyword"
              :maxlength="64"
              autocomplete="off"
              spellcheck="false"
              aria-label="搜索姓名、集团工号或公司工号"
              placeholder="搜索姓名或工号…"
              @clear="clearHrSearch"
            />
          </div>
          <Button
            type="submit"
            variant="outline"
            size="sm"
            class="h-8 shrink-0"
            :disabled="!keyword.trim() || hrSearching"
            :loading="hrSearching"
          >
            <Search v-if="!hrSearching" class="size-3.5" />
            {{ hrSearching ? '检索中' : '搜索 HR' }}
          </Button>
        </form>
      </div>

      <!-- HR 检索状态提示条（结果直接去重合并进下方统一表格） -->
      <div
        v-if="showingHrResults"
        class="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-muted/30 px-5 py-2 text-[12px]"
      >
        <p v-if="hrError" role="alert" class="m-0 text-destructive">HR 人员库检索失败：{{ hrError }}</p>
        <p v-else role="status" class="m-0 text-muted-foreground">
          <template v-if="hrResults.length">
            HR 人员库检索「{{ hrSubmitted }}」找到 <strong class="font-medium text-foreground">{{ hrResults.length }}</strong> 人，已合并至下方列表（按唯一标识去重）。
          </template>
          <template v-else>
            未在 HR 人员库找到匹配「{{ hrSubmitted }}」的人员。
          </template>
        </p>
        <Button variant="ghost" size="xs" @click="clearHrSearch">清除 HR 检索</Button>
      </div>

      <!-- 筛选范围内无匹配但全部人员有匹配时的快捷切换 -->
      <div
        v-else-if="hiddenLocalMatchCount > 0 && !pagedRows.length"
        class="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-muted/30 px-5 py-2 text-[12px] text-muted-foreground"
      >
        <span>当前筛选下无匹配，但在「全部人员」中找到 {{ hiddenLocalMatchCount }} 条记录。</span>
        <Button variant="outline" size="xs" @click="roleFilter = 'all'">查看全部人员</Button>
      </div>

      <!-- 统一人员表格 -->
      <div v-if="loading && !users.length" class="px-5 py-10 text-center text-xs text-muted-foreground" role="status">
        正在读取人员列表…
      </div>
      <div v-else-if="!pagedRows.length" class="px-5 py-10 text-center text-xs text-muted-foreground" role="status">
        <template v-if="keyword.trim()">
          当前列表未找到匹配人员，可点击「搜索 HR」检索尚未登录本站的员工
        </template>
        <template v-else>
          当前筛选条件下暂无人员
        </template>
      </div>
      <div v-else class="table-viewport overflow-x-auto">
        <table class="settings-table w-full border-separate border-spacing-0" aria-label="人员权限表">
          <thead>
            <tr class="bg-muted/50 text-left font-semibold text-muted-foreground">
              <th class="border-b border-border py-2.5 pr-3 pl-5">姓名</th>
              <th class="border-b border-border px-3 py-2.5">集团工号</th>
              <th class="border-b border-border px-3 py-2.5">当前角色</th>
              <th class="border-b border-border px-3 py-2.5">账号来源</th>
              <th class="border-b border-border py-2.5 pr-5 pl-3 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-border">
            <tr v-for="row in pagedRows" :key="row.key" class="transition-colors hover:bg-foreground/[0.025]">
              <td class="truncate py-0 pr-3 pl-5 align-middle">
                <div class="table-text flex items-center gap-2.5">
                  <span
                    class="grid size-7 shrink-0 place-items-center rounded-full text-[12px] font-semibold"
                    :class="row.isSelf ? 'bg-foreground text-background' : 'bg-muted text-foreground'"
                    aria-hidden="true"
                  >
                    {{ initialOf(row.displayName) }}
                  </span>
                  <strong class="truncate font-medium text-foreground" :title="row.displayName">{{ row.displayName }}</strong>
                  <span
                    v-if="row.isSelf"
                    class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[11.5px] font-medium text-muted-foreground"
                  >
                    当前
                  </span>
                  <span
                    v-else-if="row.isProtectedLocalAdmin"
                    class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[11.5px] font-medium text-muted-foreground"
                  >
                    受保护
                  </span>
                </div>
              </td>
              <td
                class="system-code truncate px-3 py-0 align-middle text-foreground"
                :title="row.companyNo ? `集团工号 ${row.groupNo || '—'} · 公司工号 ${row.companyNo}` : (row.groupNo || row.username)"
              >
                <span class="table-text">{{ row.groupNo || '—' }}</span>
              </td>
              <td class="truncate px-3 py-0 align-middle">
                <span
                  v-if="row.isAdmin"
                  class="inline-flex items-center rounded-full bg-foreground px-2.5 py-0.5 text-[12px] font-medium text-background"
                >
                  全局管理员
                </span>
                <span
                  v-else-if="row.accessRole"
                  class="inline-flex max-w-80 items-center rounded-full bg-(--home-cut-soft) px-2.5 py-0.5 text-[12px] font-medium text-(--home-cut-text)"
                  :title="row.accessRole.name"
                >
                  <span class="truncate">{{ row.accessRole.name }}</span>
                </span>
                <span
                  v-else
                  class="inline-flex items-center rounded-full bg-muted px-2.5 py-0.5 text-[12px] font-medium text-muted-foreground"
                >
                  {{ row.kind === 'hr' ? '未登录本站' : '普通工人' }}
                </span>
              </td>
              <td class="px-3 py-0 align-middle text-muted-foreground whitespace-nowrap">
                {{ row.sourceLabel }}
              </td>
              <td class="py-0 pr-5 pl-3 text-right align-middle whitespace-nowrap">
                <span v-if="row.isSelf" class="text-[12px] text-muted-foreground" title="不能修改当前登录账号">—</span>
                <span v-else-if="row.isProtectedLocalAdmin" class="text-[12px] text-muted-foreground" title="本地应急管理员受保护">—</span>
                <div v-else class="inline-flex items-center justify-end gap-1">
                  <!-- 全局管理员操作：修改权限 + 撤销管理员 -->
                  <template v-if="row.isAdmin && row.user">
                    <Button
                      variant="ghost"
                      size="sm"
                      class="h-7 px-2 text-[12px]"
                      :disabled="saving || !canOpenPermissionModal(row)"
                      :title="permissionDisabledReason(row) || undefined"
                      @click="openPermissionModal(row)"
                    >
                      修改权限
                    </Button>
                    <Button
                      v-if="canRevokeAdminRow(row)"
                      variant="ghost"
                      size="sm"
                      class="h-7 px-2 text-[12px] text-muted-foreground hover:bg-(--home-err-soft) hover:text-(--home-err-text) disabled:opacity-40"
                      :disabled="saving || activeAdminCount <= 1"
                      :title="revokeDisabledReason(row) || undefined"
                      @click="openRevokeModal(row.user)"
                    >
                      撤销管理员
                    </Button>
                  </template>

                  <!-- 自定义角色成员操作：修改权限 + 解除角色 -->
                  <template v-else-if="row.accessRole && row.user">
                    <Button
                      v-if="canAssignUser(row.user)"
                      variant="ghost"
                      size="sm"
                      class="h-7 px-2 text-[12px]"
                      :disabled="saving || !canOpenPermissionModal(row)"
                      :title="permissionDisabledReason(row) || undefined"
                      @click="openPermissionModal(row)"
                    >
                      修改权限
                    </Button>
                    <ConfirmDelete
                      v-if="canUnbindUser(row.user)"
                      :title="`解除「${row.accessRole.name}」`"
                      action="解除角色"
                      :disabled="saving"
                      @confirm="confirmUnbind(row.user)"
                    >
                      <template #trigger>
                        <Button
                          variant="ghost"
                          size="sm"
                          class="h-7 px-2 text-[12px] text-muted-foreground hover:bg-(--home-err-soft) hover:text-(--home-err-text)"
                        >
                          解除角色
                        </Button>
                      </template>
                      解除后，<strong>{{ row.displayName }}</strong> 将恢复普通工人身份（不会删除或停用账号）。
                    </ConfirmDelete>
                  </template>

                  <!-- 普通工人 / 未登录本站 HR 员工：分配权限 -->
                  <template v-else>
                    <Button
                      v-if="canOpenPermissionModal(row)"
                      variant="ghost"
                      size="sm"
                      class="h-7 px-2 text-[12px]"
                      :disabled="saving"
                      @click="openPermissionModal(row)"
                    >
                      分配权限
                    </Button>
                    <span
                      v-else
                      class="text-[12px] text-muted-foreground"
                      :title="permissionDisabledReason(row) || '暂不可授权'"
                    >
                      暂不可授权
                    </span>
                  </template>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 统一分页 -->
      <div v-if="unifiedRows.length > pageSize" class="flex items-center justify-between gap-2 border-t border-border px-5 py-2.5 text-[12px] text-muted-foreground">
        <span class="tabular-nums">第 {{ (currentPage - 1) * pageSize + 1 }}–{{ Math.min(currentPage * pageSize, unifiedRows.length) }} 条，共 {{ unifiedRows.length }} 条</span>
        <div class="flex items-center gap-1">
          <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px]" :disabled="currentPage <= 1" @click="page = currentPage - 1">上一页</Button>
          <span class="px-2 tabular-nums text-foreground">{{ currentPage }} / {{ totalPages }}</span>
          <Button variant="ghost" size="sm" class="h-7 px-2 text-[12px]" :disabled="currentPage >= totalPages" @click="page = currentPage + 1">下一页</Button>
        </div>
      </div>
    </section>

    <!-- 统一权限弹窗（分配权限 / 修改权限） -->
    <AppDialog
      :label="permDialog.title"
      :model-value="permDialog.open"
      :dismiss-outside="false"
      :dismiss-escape="!saving"
      @update:model-value="visible => { if (!visible) closePermDialog() }"
    >
      <div class="w-[min(480px,calc(100vw-2rem))] rounded-2xl border border-border bg-card p-5 shadow-lg" aria-labelledby="perm-dialog-title" tabindex="-1">
        <header class="flex items-center justify-between gap-3">
          <h2 id="perm-dialog-title" class="m-0 text-[16px] font-semibold tracking-[-0.015em] text-foreground">
            {{ permDialog.title }}
          </h2>
          <Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="saving" @click="closePermDialog">
            <X class="size-4" />
          </Button>
        </header>

        <div class="mt-4 flex items-center justify-between gap-3 rounded-xl bg-muted/65 px-3.5 py-2.5">
          <div class="flex min-w-0 items-center gap-3">
            <span class="grid size-8 shrink-0 place-items-center rounded-full bg-background text-[12.5px] font-semibold text-foreground" aria-hidden="true">
              {{ initialOf(permDialog.targetName) }}
            </span>
            <div class="min-w-0">
              <strong class="block truncate text-[13.5px] font-semibold text-foreground">{{ permDialog.targetName }}</strong>
              <span class="system-code block truncate text-[12px] text-muted-foreground">
                {{ permDialog.targetAccount }}<template v-if="permDialog.targetCompanyNo"> · {{ permDialog.targetCompanyNo }}</template>
              </span>
            </div>
          </div>
          <span
            class="shrink-0 rounded-full px-2.5 py-0.5 text-[12px] font-medium"
            :class="permDialog.currentIsAdmin
              ? 'bg-foreground text-background'
              : permDialog.expectedRoleId
                ? 'bg-(--home-cut-soft) text-(--home-cut-text)'
                : 'bg-background text-muted-foreground'"
          >
            {{ permDialog.currentRoleLabel }}
          </span>
        </div>

        <div class="mt-4 grid gap-3">
          <Field v-slot="{ controlId }" class="grid gap-1.5">
            <FieldLabel :for="controlId" class="text-[12.5px] font-medium text-foreground">目标角色</FieldLabel>
            <AppSelect
              :id="controlId"
              v-model="permDialog.selectedTarget"
              :disabled="saving"
              aria-label="目标角色"
              class="[&_[data-slot=select-trigger]]:h-9 [&_[data-slot=select-trigger]]:text-[13px]"
            >
              <option
                v-if="!permDialog.currentIsAdmin"
                :value="ADMIN_TARGET"
                :disabled="!permDialog.canSelectAdmin"
              >
                全局管理员{{ permDialog.expectedRoleId ? '（须先解除当前角色）' : (!permDialog.canSelectAdmin ? '（仅支持 HR 账号）' : '') }}
              </option>
              <option v-for="role in catalog.roles" :key="role.role_id" :value="role.role_id">{{ role.name }}</option>
            </AppSelect>
            <FieldDescription v-if="permDialog.expectedRoleId && permDialog.externalId" class="text-[12px] text-muted-foreground">
              如需升级为全局管理员，请先在列表中解除当前自定义角色。
            </FieldDescription>
          </Field>

          <!-- 所选角色对应的可访问页面 -->
          <div v-if="selectingAdmin" class="rounded-xl border border-border bg-muted/30 p-3">
            <div class="mb-1.5 flex items-center gap-1.5 text-[12px] font-medium text-foreground">
              <ShieldCheck class="size-3.5 text-(--home-cut-text)" aria-hidden="true" />
              <span>该角色包含的页面</span>
            </div>
            <p class="m-0 text-[12px] leading-relaxed text-muted-foreground">
              拥有系统全部业务页面、各产线报表、告警与推送管理，以及数据库、权限和模型配置等系统设置权限。
            </p>
          </div>
          <div v-else-if="selectedCustomRole" class="rounded-xl border border-border bg-muted/30 p-3">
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

          <!-- 管理员身份变更风险提示 -->
          <div
            v-if="permDialog.targetIsHrAdmin"
            class="flex items-start gap-2 rounded-lg bg-(--home-weld-soft) px-3 py-2.5 text-[12px] leading-relaxed text-(--home-weld-text)"
          >
            <AlertTriangle class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <span>该人员当前为全局管理员。切换为自定义角色将同时撤销其管理员身份，且目标账号在所有设备上需要重新登录。</span>
          </div>
          <div
            v-else-if="selectingAdmin"
            class="flex items-start gap-2 rounded-lg bg-(--home-weld-soft) px-3 py-2.5 text-[12px] leading-relaxed text-(--home-weld-text)"
          >
            <AlertTriangle class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <span>授予全局管理员后，该成员将拥有系统全部业务与设置权限，且目标账号在所有设备上需要重新登录。</span>
          </div>

          <!-- 仅涉及管理员身份变更时要求当前管理员密码 -->
          <Field v-if="permNeedsPassword" v-slot="{ controlId }" class="grid gap-1.5">
            <FieldLabel :for="controlId" class="text-[12.5px] font-medium text-foreground">当前管理员密码</FieldLabel>
            <ActionInput
              :id="controlId"
              v-model="permDialog.password"
              :disabled="saving"
              name="current_admin_password"
              type="password"
              :maxlength="128"
              autocomplete="current-password"
              required
              @keyup.enter="submitPermission"
            />
            <FieldDescription class="text-[12px] text-muted-foreground">
              用于确认当前管理员本人操作，不会保存该密码。
            </FieldDescription>
          </Field>
        </div>

        <FieldError v-if="permDialog.error" class="mt-3 text-xs text-destructive">{{ permDialog.error }}</FieldError>

        <footer class="mt-5 flex justify-end gap-2 px-0 pb-0">
          <Button variant="outline" type="button" :disabled="saving" @click="closePermDialog">取消</Button>
          <Button
            type="button"
            class="bg-foreground text-background hover:bg-foreground/90"
            :disabled="saving || permUnchanged || (permNeedsPassword && !permDialog.password)"
            :loading="saving"
            @click="submitPermission"
          >
            {{ saving ? '提交中' : '确认保存' }}
          </Button>
        </footer>
      </div>
    </AppDialog>

    <!-- 撤销全局管理员密码确认弹窗 -->
    <AppDialog
      label="撤销全局管理员权限"
      :model-value="revokeDialog.open"
      :dismiss-outside="false"
      :dismiss-escape="!saving"
      @update:model-value="visible => { if (!visible) closeRevokeDialog() }"
    >
      <div class="w-[min(440px,calc(100vw-2rem))] rounded-2xl border border-border bg-card p-5 shadow-lg" aria-labelledby="revoke-dialog-title" tabindex="-1">
        <header class="flex items-center justify-between gap-3">
          <h2 id="revoke-dialog-title" class="m-0 text-[16px] font-semibold tracking-[-0.015em] text-foreground">
            确认撤销全局管理员权限
          </h2>
          <Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="saving" @click="closeRevokeDialog">
            <X class="size-4" />
          </Button>
        </header>

        <div v-if="revokeDialog.user" class="mt-4 flex items-center justify-between gap-3 rounded-xl bg-muted/65 px-3.5 py-2.5">
          <div class="flex min-w-0 items-center gap-3">
            <span class="grid size-8 shrink-0 place-items-center rounded-full bg-background text-[12.5px] font-semibold text-foreground" aria-hidden="true">
              {{ initialOf(revokeDialog.user.display_name) }}
            </span>
            <div class="min-w-0">
              <strong class="block truncate text-[13.5px] font-semibold text-foreground">{{ revokeDialog.user.display_name }}</strong>
              <span class="system-code block truncate text-[12px] text-muted-foreground">{{ revokeDialog.user.group_no || revokeDialog.user.username }}</span>
            </div>
          </div>
          <span class="shrink-0 rounded-full bg-foreground px-2.5 py-0.5 text-[12px] font-medium text-background">全局管理员</span>
        </div>

        <p class="mt-3 mb-4 text-[12.5px] leading-relaxed text-muted-foreground">
          撤销后，该成员将立即失去全局管理员权限并恢复普通工人身份（不会删除或停用账号），目标账号在所有设备上需要重新登录。
        </p>

        <Field v-slot="{ controlId }" class="grid gap-1.5">
          <FieldLabel :for="controlId" class="text-[12.5px] font-medium text-foreground">当前管理员密码</FieldLabel>
          <ActionInput
            :id="controlId"
            v-model="revokeDialog.password"
            :disabled="saving"
            name="revoke_admin_password"
            type="password"
            :maxlength="128"
            autocomplete="current-password"
            required
            data-dialog-initial-focus
            @keyup.enter="submitRevokeAdmin"
          />
          <FieldDescription class="text-[12px] text-muted-foreground">
            用于确认当前登录管理员本人操作，不会保存该密码。
          </FieldDescription>
        </Field>

        <FieldError v-if="revokeDialog.error" class="mt-3 text-xs text-destructive">{{ revokeDialog.error }}</FieldError>

        <footer class="mt-5 flex justify-end gap-2 px-0 pb-0">
          <Button variant="outline" type="button" :disabled="saving" @click="closeRevokeDialog">取消</Button>
          <Button
            variant="destructive"
            type="button"
            :disabled="saving || !revokeDialog.password"
            :loading="saving"
            @click="submitRevokeAdmin"
          >
            {{ saving ? '验证并提交中' : '确认撤销' }}
          </Button>
        </footer>
      </div>
    </AppDialog>
  </div>
</template>

<style scoped>
.filter-track {
  background: light-dark(rgb(0 0 0 / .045), rgb(255 255 255 / .06));
}
.filter-pill {
  color: var(--muted-foreground);
}
.filter-pill:hover {
  color: var(--foreground);
}
.filter-pill[aria-pressed='true'] {
  background: light-dark(var(--card), rgb(255 255 255 / .12));
  color: var(--foreground);
  font-weight: 550;
  box-shadow: inset 0 1px light-dark(transparent, rgb(255 255 255 / .06)), 0 1px 2px light-dark(rgb(0 0 0 / .08), rgb(0 0 0 / .35));
}
.personnel-search-box {
  width: clamp(240px, 18cqi, 320px);
}
@container admin-main (min-width: 1520px) {
  .personnel-toolbar {
    padding: 16px 24px;
  }
}
</style>
