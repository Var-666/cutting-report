<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { toast } from 'vue-sonner'
import { X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Field, FieldDescription, FieldError, FieldLabel } from '@/components/ui/field'
import ActionInput from '@/components/common/ActionInput.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import { queryClient } from '@/api/queryClient'
import { grantAdminAccess, listAdminAccounts, revokeAdminAccess, searchHrPeople } from '@/api/auth'
import { session } from '@/state/session'
import { formatChineseDateTime } from '@/utils/dateDisplay'
import { toError } from '@/utils/errors'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'
import type { HrPerson, User } from '@/types/auth'

const props = defineProps<{
  users: User[]
}>()

const emit = defineEmits<{ changed: [] }>()

const keyword = ref('')
const submittedKeyword = ref('')
const adminKey = ['auth', 'admins']

const { data: accounts, isFetching: loading, error: listError, refetch: loadAdmins } = useQuery({
  queryKey: adminKey,
  queryFn: ({ signal }) => listAdminAccounts(signal),
}, queryClient)

const admins = computed(() => accounts.value?.items ?? [])
const { data: matches, isFetching: searching, error: searchError, refetch: lookup } = useQuery({
  queryKey: ['auth', 'hr-directory', 'admin-tab'],
  enabled: false,
  queryFn: ({ signal }) => searchHrPeople(submittedKeyword.value, signal),
}, queryClient)

const showingSearch = computed(() => !!submittedKeyword.value && keyword.value.trim() === submittedKeyword.value && !searching.value)
const results = computed(() => showingSearch.value && !searchError.value ? matches.value?.items ?? [] : [])

const notice = ref('')
const dialog = reactive({
  visible: false,
  action: 'grant' as 'grant' | 'revoke',
  target: null as (User | HrPerson) | null,
  password: '',
  saving: false,
  error: '',
})

const dialogDirty = computed(() => dialog.visible && Boolean(dialog.password))
const canDiscardPermission = useUnsavedChanges(dialogDirty, '离开将清除已输入的管理员密码。', computed(() => dialog.saving))

const adminExternalIds = computed(() => new Set(
  admins.value.filter(item => item.external_id).map(item => String(item.external_id)),
))

const userByExternalId = computed(() => {
  const map = new Map<string, User>()
  for (const user of props.users) {
    if (user.external_id) map.set(String(user.external_id), user)
  }
  return map
})

function formatTime(value: string | null | undefined) {
  return formatChineseDateTime(value, '—')
}

function initialOf(name: string | undefined) {
  return (name?.trim() || '管').slice(0, 1).toUpperCase()
}

function accountOf(target: User | HrPerson | null) {
  if (!target) return ''
  return target.group_no || ('username' in target ? target.username : target.company_no) || ''
}

function auditText(admin: User) {
  if (admin.permission_changed_by) {
    return `${admin.permission_changed_by} 授权 · ${formatTime(admin.permission_changed_at)}`
  }
  return `创建于 ${formatTime(admin.created_at)}`
}

function matchedCustomRole(externalId: string | undefined) {
  if (!externalId) return null
  return userByExternalId.value.get(String(externalId))?.access ?? null
}

function search() {
  if (!keyword.value.trim() || searching.value) return
  notice.value = ''
  submittedKeyword.value = keyword.value.trim()
  return lookup()
}

async function openDialog(action: 'grant' | 'revoke', target: User | HrPerson) {
  if (!await canDiscardPermission('切换权限操作将清除已输入的管理员密码。')) return
  dialog.visible = true
  dialog.action = action
  dialog.target = target
  dialog.password = ''
  dialog.error = ''
}

function clearDialog() {
  dialog.visible = false
  dialog.target = null
  dialog.password = ''
  dialog.error = ''
}

async function closeDialog() {
  if (dialog.visible && await canDiscardPermission('关闭将清除已输入的管理员密码。')) clearDialog()
}

async function confirmPermissionChange() {
  if (!dialog.visible || dialog.saving || !dialog.password || !dialog.target) return
  dialog.saving = true
  dialog.error = ''
  let succeeded = false
  try {
    if (dialog.action === 'grant') {
      if (!dialog.target.external_id) return
      await grantAdminAccess(dialog.target.external_id, dialog.password)
      notice.value = `已授予 ${dialog.target.display_name} 全局管理员权限`
      toast.success(notice.value)
    } else {
      if (!('user_id' in dialog.target)) return
      await revokeAdminAccess(dialog.target.user_id, dialog.password)
      notice.value = `已撤销 ${dialog.target.display_name} 的全局管理员权限`
      toast.success(notice.value)
    }
    await queryClient.cancelQueries({ queryKey: adminKey })
    await queryClient.invalidateQueries({ queryKey: adminKey })
    emit('changed')
    succeeded = true
  } catch (caught) {
    dialog.error = toError(caught).message
  } finally {
    dialog.saving = false
  }
  if (succeeded) clearDialog()
}

defineExpose({ reload: () => loadAdmins() })
</script>

<template>
  <div class="flex flex-col gap-4">
    <div
      v-if="notice"
      role="status"
      class="flex items-center gap-2 rounded-xl bg-(--home-ok-soft) px-4 py-2.5 text-[12.5px] text-(--home-ok-text)"
    >
      <span class="size-[6px] shrink-0 rounded-full bg-(--home-ok)" aria-hidden="true" />
      <span>{{ notice }}</span>
    </div>
    <div
      v-if="listError"
      role="alert"
      class="flex items-center justify-between gap-3 rounded-xl bg-(--home-err-soft) px-4 py-2.5 text-[12.5px] text-(--home-err-text)"
    >
      <span>{{ listError.message }}</span>
      <Button size="xs" variant="outline" @click="loadAdmins()">重试</Button>
    </div>

    <!-- 现有全局管理员 -->
    <section class="overflow-hidden rounded-2xl border border-border bg-card" aria-label="现有全局管理员">
      <header class="flex items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div class="flex items-baseline gap-2.5">
          <h2 class="m-0 text-[14px] font-semibold tracking-[-0.01em] text-foreground">全局管理员</h2>
          <span v-if="admins.length" class="text-[12px] tabular-nums text-muted-foreground">{{ admins.length }} 人</span>
        </div>
        <span class="text-[12px] text-muted-foreground">拥有系统全部功能与设置权限</span>
      </header>

      <div v-if="loading && !admins.length" class="px-5 py-8 text-center text-xs text-muted-foreground" role="status">
        正在读取管理员…
      </div>
      <div v-else-if="!admins.length" class="px-5 py-8 text-center text-xs text-muted-foreground" role="status">
        暂无管理员
      </div>
      <div v-else class="divide-y divide-border">
        <div
          v-for="admin in admins"
          :key="admin.user_id"
          class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-5 py-3 transition-colors hover:bg-foreground/[0.025] md:grid-cols-[minmax(0,1.4fr)_120px_minmax(0,1.3fr)_96px]"
        >
          <div class="flex min-w-0 items-center gap-3">
            <span
              class="grid size-8 shrink-0 place-items-center rounded-full text-[12.5px] font-semibold"
              :class="admin.user_id === session.user?.user_id ? 'bg-foreground text-background' : 'bg-muted text-foreground'"
              aria-hidden="true"
            >
              {{ initialOf(admin.display_name) }}
            </span>
            <div class="min-w-0">
              <div class="flex items-center gap-1.5">
                <strong class="truncate text-[13.5px] font-semibold text-foreground">{{ admin.display_name }}</strong>
                <span
                  v-if="admin.user_id === session.user?.user_id"
                  class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] text-[12px] font-medium leading-[16px] text-muted-foreground"
                >
                  当前
                </span>
              </div>
              <div class="system-code truncate text-[12px] text-muted-foreground">{{ admin.group_no || admin.username }}</div>
            </div>
          </div>

          <span
            class="hidden items-center gap-1.5 justify-self-start rounded-full px-2 py-0.5 text-[12px] font-medium whitespace-nowrap md:inline-flex"
            :class="admin.auth_source === 'hr_database'
              ? 'bg-(--home-cut-soft) text-(--home-cut-text)'
              : 'bg-muted text-muted-foreground'"
          >
            <span class="size-[5px] rounded-full bg-current" aria-hidden="true" />
            {{ admin.auth_source === 'hr_database' ? 'HR 数据库' : '本地应急' }}
          </span>

          <span class="hidden truncate text-[12px] tabular-nums text-muted-foreground md:block" :title="auditText(admin)">
            {{ auditText(admin) }}
          </span>

          <div class="text-right whitespace-nowrap">
            <Button
              v-if="admin.auth_source === 'hr_database'"
              variant="ghost"
              size="sm"
              class="h-7 px-2.5 text-[12px] text-muted-foreground hover:bg-(--home-err-soft) hover:text-(--home-err-text) disabled:opacity-40"
              :disabled="admin.user_id === session.user?.user_id || admins.length <= 1"
              :title="admin.user_id === session.user?.user_id
                ? '不能撤销当前登录账号自己的权限'
                : admins.length <= 1 ? '至少保留一名管理员' : ''"
              @click="openDialog('revoke', admin)"
            >
              撤销
            </Button>
            <span v-else class="text-[12px] text-muted-foreground">受保护</span>
          </div>
        </div>
      </div>
    </section>

    <!-- 从 HR 添加管理员 -->
    <section class="overflow-hidden rounded-2xl border border-border bg-card" aria-label="从 HR 人员库添加管理员">
      <header class="border-b border-border px-5 py-3.5">
        <h2 class="m-0 text-[14px] font-semibold tracking-[-0.01em] text-foreground">从 HR 人员库添加</h2>
      </header>

      <form class="flex flex-wrap items-end gap-2.5 px-5 py-4" @submit.prevent="search">
        <Field v-slot="{ controlId }" class="grid min-w-[220px] max-w-[460px] flex-1 gap-1.5">
          <FieldLabel :for="controlId" class="sr-only">姓名 / 集团工号 / 公司工号</FieldLabel>
          <ActionInput
            :id="controlId"
            v-model.trim="keyword"
            name="hr_keyword"
            :maxlength="64"
            autocomplete="off"
            spellcheck="false"
            placeholder="输入姓名、集团工号或公司工号…"
            required
            @clear="submittedKeyword = ''"
          />
        </Field>
        <Button
          type="submit"
          class="bg-foreground text-background hover:bg-foreground/90 disabled:opacity-40"
          :disabled="!keyword.trim() || searching"
          :loading="searching"
        >
          {{ searching ? '搜索中' : '搜索' }}
        </Button>
      </form>

      <div v-if="results.length" class="divide-y divide-border border-t border-border">
        <article
          v-for="person in results"
          :key="person.external_id"
          class="flex items-center justify-between gap-4 px-5 py-3 transition-colors hover:bg-foreground/[0.025]"
        >
          <div class="flex min-w-0 items-center gap-3">
            <span class="grid size-8 shrink-0 place-items-center rounded-full bg-muted text-[12.5px] font-semibold text-foreground" aria-hidden="true">
              {{ initialOf(person.display_name) }}
            </span>
            <div class="min-w-0">
              <div class="flex items-center gap-2">
                <strong class="truncate text-[13.5px] font-semibold text-foreground">{{ person.display_name }}</strong>
                <span
                  v-if="adminExternalIds.has(String(person.external_id))"
                  class="rounded-full bg-muted px-2 py-0.5 text-[12px] font-medium text-muted-foreground"
                >
                  全局管理员
                </span>
                <span
                  v-else-if="matchedCustomRole(person.external_id)"
                  class="rounded-full bg-(--home-cut-soft) px-2 py-0.5 text-[12px] font-medium text-(--home-cut-text)"
                >
                  {{ matchedCustomRole(person.external_id)?.name }}
                </span>
              </div>
              <div class="system-code truncate text-[12px] text-muted-foreground">
                {{ person.group_no }}<template v-if="person.company_no"> · 公司工号 {{ person.company_no }}</template>
              </div>
            </div>
          </div>
          <Button
            size="sm"
            :variant="adminExternalIds.has(String(person.external_id)) || matchedCustomRole(person.external_id) ? 'outline' : 'default'"
            :class="adminExternalIds.has(String(person.external_id)) || matchedCustomRole(person.external_id) ? '' : 'bg-foreground text-background hover:bg-foreground/90'"
            :disabled="adminExternalIds.has(String(person.external_id)) || Boolean(matchedCustomRole(person.external_id))"
            :title="matchedCustomRole(person.external_id) ? '请先在「人员授权」中解除该账号的自定义角色' : undefined"
            @click="openDialog('grant', person)"
          >
            {{ adminExternalIds.has(String(person.external_id))
              ? '已是管理员'
              : matchedCustomRole(person.external_id)
                ? '需先解绑角色'
                : '授予管理员' }}
          </Button>
        </article>
      </div>
      <p v-else-if="showingSearch && searchError" class="m-0 border-t border-border px-5 py-4 text-xs text-destructive" role="alert">
        {{ searchError.message }}
      </p>
      <p v-else-if="showingSearch && matches" class="m-0 border-t border-border px-5 py-6 text-center text-xs text-muted-foreground" role="status">
        未找到匹配人员
      </p>
    </section>

    <!-- 管理员身份变更密码确认弹窗 -->
    <AppDialog
      label="管理员权限确认"
      :model-value="dialog.visible"
      :dismiss-outside="false"
      :dismiss-escape="!dialog.saving"
      @update:model-value="visible => { if (!visible) closeDialog() }"
    >
      <div class="w-[min(440px,calc(100vw-2rem))] rounded-2xl border border-border bg-card p-5 shadow-lg" aria-labelledby="permission-dialog-title" tabindex="-1">
        <header class="flex items-center justify-between gap-3">
          <h2 id="permission-dialog-title" class="m-0 text-[16px] font-semibold tracking-[-0.015em] text-foreground">
            {{ dialog.action === 'grant' ? '确认授予全局管理员权限' : '确认撤销全局管理员权限' }}
          </h2>
          <Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="dialog.saving" @click="closeDialog">
            <X class="size-4" />
          </Button>
        </header>

        <div class="mt-4 flex items-center gap-3 rounded-xl bg-muted/65 px-3.5 py-2.5">
          <span class="grid size-8 shrink-0 place-items-center rounded-full bg-background text-[12.5px] font-semibold text-foreground" aria-hidden="true">
            {{ initialOf(dialog.target?.display_name) }}
          </span>
          <div class="min-w-0">
            <strong class="block truncate text-[13.5px] font-semibold text-foreground">{{ dialog.target?.display_name }}</strong>
            <span class="system-code block truncate text-[12px] text-muted-foreground">{{ accountOf(dialog.target) }}</span>
          </div>
        </div>

        <p class="mt-3 mb-4 text-[12.5px] leading-relaxed text-muted-foreground">
          {{ dialog.action === 'grant'
            ? '授权后，该成员将使用集团工号和 HR 密码登录管理端并拥有全部设置权限；目标账号在所有设备上需重新登录。'
            : '撤销后，该成员将立即失去全局管理员权限，并在所有设备上需要重新登录。' }}
        </p>

        <Field v-slot="{ controlId }" class="grid gap-1.5">
          <FieldLabel :for="controlId" class="text-[12px] font-medium text-foreground">当前管理员密码</FieldLabel>
          <ActionInput
            :id="controlId"
            v-model="dialog.password"
            :aria-describedby="controlId + '-hint'"
            :disabled="dialog.saving"
            name="current_admin_password"
            type="password"
            :maxlength="128"
            autocomplete="current-password"
            required
            data-dialog-initial-focus
            @keyup.enter="confirmPermissionChange"
          />
          <FieldDescription :id="controlId + '-hint'" class="text-[12px] text-muted-foreground">
            用于确认当前登录管理员本人操作，不会保存该密码。
          </FieldDescription>
        </Field>

        <FieldError v-if="dialog.error" class="mt-3 text-xs text-destructive">{{ dialog.error }}</FieldError>

        <footer class="mt-5 flex justify-end gap-2 px-0 pb-0">
          <Button variant="outline" type="button" :disabled="dialog.saving" @click="closeDialog">取消</Button>
          <Button
            :variant="dialog.action === 'grant' ? 'default' : 'destructive'"
            :class="dialog.action === 'grant' ? 'bg-foreground text-background hover:bg-foreground/90' : ''"
            type="button"
            :disabled="dialog.saving || !dialog.password"
            :loading="dialog.saving"
            @click="confirmPermissionChange"
          >
            {{ dialog.saving ? '验证并提交中' : (dialog.action === 'grant' ? '授予管理员' : '撤销管理员') }}
          </Button>
        </footer>
      </div>
    </AppDialog>
  </div>
</template>
