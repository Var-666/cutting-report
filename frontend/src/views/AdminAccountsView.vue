<script setup lang="ts">
import { Field, FieldDescription, FieldError, FieldLabel } from '@/components/ui/field'
import { RefreshCw, ShieldUser, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import ActionInput from '@/components/common/ActionInput.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import type { HrPerson, User } from '../types/auth'

import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import { toError } from '../utils/errors'
import { computed, reactive, ref } from 'vue'
import { grantAdminAccess, listAdminAccounts, revokeAdminAccess, searchHrPeople } from '../api/auth.ts'
import { session } from '../state/session'
import { formatChineseDateTime } from '../utils/dateDisplay.ts'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import ManagementPageHero from '@/components/common/ManagementPageHero.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'

const keyword = ref('')
const submittedKeyword = ref('')
const adminKey = ['auth', 'admins']
const { data: accounts, isFetching: loading, error: listError, refetch: loadAdmins } = useQuery({
  queryKey: adminKey, queryFn: ({ signal }) => listAdminAccounts(signal),
}, queryClient)
const admins = computed(() => accounts.value?.items ?? [])
const { data: matches, isFetching: searching, error: searchError, refetch: lookup } = useQuery({
  queryKey: ['auth', 'hr-directory'], enabled: false,
  queryFn: ({ signal }) => searchHrPeople(submittedKeyword.value, signal),
}, queryClient)
const showingSearch = computed(() => !!submittedKeyword.value && keyword.value.trim() === submittedKeyword.value && !searching.value)
const results = computed(() => showingSearch.value && !searchError.value ? matches.value?.items ?? [] : [])
const notice = ref('')
const dialog = reactive({ visible: false, action: 'grant', target: null as (User | HrPerson) | null, password: '', saving: false, error: '' })
const dialogOpen = computed(() => dialog.visible)
const dialogDirty = computed(() => dialog.visible && Boolean(dialog.password))
const canDiscardPermission = useUnsavedChanges(dialogDirty, '离开将清除已输入的管理员密码。', computed(() => dialog.saving))

const adminExternalIds = computed(() => new Set(
  admins.value.filter((item) => item.external_id).map((item) => String(item.external_id)),
))

function formatTime(value: string | null | undefined) {
  return formatChineseDateTime(value, '—')
}

function search() {
  if (!keyword.value.trim() || searching.value) return
  notice.value = ''
  submittedKeyword.value = keyword.value.trim()
  return lookup()
}

async function openDialog(action: string, target: User | HrPerson) {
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
      notice.value = `已授予 ${dialog.target.display_name} 管理员权限`
    } else {
      if (!('user_id' in dialog.target)) return
      await revokeAdminAccess(dialog.target.user_id, dialog.password)
      notice.value = `已撤销 ${dialog.target.display_name} 的管理员权限`
    }
    await queryClient.cancelQueries({ queryKey: adminKey })
    await queryClient.invalidateQueries({ queryKey: adminKey })
    succeeded = true
  } catch (caught) {
    const exception = toError(caught)
    dialog.error = exception.message
  } finally {
    dialog.saving = false
  }
  if (succeeded) clearDialog()
}

const adminTableColumns = [
  { key: 'c0', title: '姓名', width: 96, align: 'left', fixed: 'left' },
  { key: 'c1', className: 'code-column', title: '登录账号', width: 128, align: 'left' },
  { key: 'c2', title: '身份来源', width: 136, align: 'center' },
  { key: 'c3', title: '授权信息', minWidth: 280, align: 'left' },
  { key: 'c4', title: '操作', width: 112, align: 'center', fixed: 'right' },
] as const
</script>

<template>
  <div class="admin-accounts-page management-page">
    <ManagementPageHero title="管理员管理" :icon="ShieldUser">
      <template #actions>
        <Button size="sm" variant="outline" :loading="loading" @click="loadAdmins()"><RefreshCw v-if="!loading" />{{ loading ? '刷新中' : '刷新' }}</Button>
      </template>
    </ManagementPageHero>

    <p v-if="notice" class="account-notice" role="status">{{ notice }}</p>
    <p v-if="listError" class="account-error" role="alert">{{ listError.message }}</p>

    <section class="panel account-panel">
      <div class="panel-title">
        <div><h2>现有管理员<template v-if="admins.length">（{{ admins.length }}）</template></h2></div>
      </div>
      <div class="account-table-wrap p-4">
        <AppReportTable :columns="adminTableColumns" :items="admins" :row-key="admin => admin.user_id" :paginate="false" :loading="loading" aria-label="现有管理员">
          <template #c0="{ row: admin }"><strong>{{ admin.display_name }}</strong></template>
          <template #c1="{ row: admin }">{{ admin.group_no || admin.username }}</template>
          <template #c2="{ row: admin }"><span class="source-badge" :class="admin.auth_source">{{ admin.auth_source === 'hr_database' ? 'HR 数据库' : '本地应急账号' }}</span></template>
          <template #c3="{ row: admin }">{{ admin.permission_changed_by ? `${admin.permission_changed_by} · ${formatTime(admin.permission_changed_at)}` : formatTime(admin.created_at) }}</template>
          <template #c4="{ row: admin }">
                <Button variant="ghost"
                  v-if="admin.auth_source === 'hr_database'"
                  type="button"
                  class="danger-link"
                  :disabled="admin.user_id === session.user?.user_id"
                  :title="admin.user_id === session.user?.user_id ? '不能撤销当前登录账号自己的权限' : ''"
                  @click="openDialog('revoke', admin)"
                >撤销权限</Button>
                <span v-else class="protected-text">受保护</span>
          </template>
          <template #empty><span role="status">{{ loading ? '正在读取管理员…' : '暂无管理员' }}</span></template>
        </AppReportTable>
      </div>
    </section>

    <section class="panel account-panel">
      <div class="panel-title"><div><h2>从 HR 人员库添加</h2></div></div>
      <form class="hr-search" @submit.prevent="search">
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">姓名 / 集团工号 / 公司工号</FieldLabel>
          <ActionInput :id="controlId" v-model.trim="keyword" name="hr_keyword" @clear="submittedKeyword = ''" :maxlength="64" autocomplete="off" spellcheck="false" placeholder="例如：张三或 10086…" required />
        </Field>
        <Button type="submit" :disabled="!keyword.trim() || searching" :loading="searching">{{ searching ? '搜索中' : '搜索' }}</Button>
      </form>
      <div v-if="results.length" class="search-results">
        <article v-for="person in results" :key="person.external_id">
          <div><strong>{{ person.display_name }}</strong><span class="system-code">{{ person.group_no }}</span><small>公司工号：{{ person.company_no }}</small></div>
          <Button variant="outline"
            type="button"
            :disabled="adminExternalIds.has(String(person.external_id))"
            @click="openDialog('grant', person)"
          >{{ adminExternalIds.has(String(person.external_id)) ? '已是管理员' : '授予管理员权限' }}</Button>
        </article>
      </div>
      <p v-else-if="showingSearch && searchError" class="px-4 pb-4 text-sm text-destructive" role="alert">{{ searchError.message }}</p>
      <p v-else-if="showingSearch && matches" class="search-hint" role="status">未找到匹配人员。</p>
    </section>

    <AppDialog label="管理员权限确认" :model-value="dialogOpen" :dismiss-outside="false" :dismiss-escape="!dialog.saving" @update:model-value="visible => { if (!visible) closeDialog() }">
      <div class="permission-dialog" aria-labelledby="permission-dialog-title" tabindex="-1">
        <header><div><h2 id="permission-dialog-title">{{ dialog.action === 'grant' ? '确认授予管理员权限' : '确认撤销管理员权限' }}</h2></div><Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="dialog.saving" @click="closeDialog"><X /></Button></header>
        <p>操作对象：<strong>{{ dialog.target?.display_name }}</strong>（{{ dialog.target?.group_no || (dialog.target && 'username' in dialog.target ? dialog.target.username : undefined) }}）</p>
        <p v-if="dialog.action === 'grant'">授权后，使用集团工号和 HR 密码登录。</p>
        <p v-else>撤销后，此账号将失去管理员权限。</p>
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">当前管理员密码</FieldLabel>
          <ActionInput :id="controlId" :aria-describedby="controlId + '-hint'" v-model="dialog.password" :disabled="dialog.saving" name="current_admin_password" type="password" :maxlength="128" autocomplete="current-password" required data-dialog-initial-focus @keyup.enter="confirmPermissionChange" />
          <FieldDescription :id="controlId + '-hint'">用于确认是当前登录管理员本人操作，不会保存该密码。</FieldDescription>
        </Field>
        <FieldError v-if="dialog.error" class="dialog-error">{{ dialog.error }}</FieldError>
        <footer><Button variant="outline" type="button" :disabled="dialog.saving" @click="closeDialog" :loading="dialog.saving">取消</Button><Button :variant="dialog.action === 'grant' ? 'default' : 'destructive'" type="button" :disabled="dialog.saving || !dialog.password" @click="confirmPermissionChange">{{ dialog.saving ? '验证并提交中' : dialog.action === 'grant' ? '授予管理员权限' : '撤销管理员权限' }}</Button></footer>
      </div>
    </AppDialog>
  </div>
</template>

<style scoped>
.account-notice,.account-error{margin:0 0 var(--inset-roomy);padding:var(--space-1) 0;font-size:var(--font-auxiliary)}.account-notice{color:var(--foreground)}.account-error{color:rgb(var(--error-color))}.account-panel{padding:0;overflow:hidden}.source-badge{display:inline-flex;padding:var(--space-1) var(--space-2);border-radius:var(--radius-pill);background:rgb(var(--info-color) / .1);color:rgb(var(--info-color));font-size:var(--font-auxiliary);font-weight:500}.source-badge.local{background:var(--theme-hover-color);color:var(--text-color-2)}.danger-link{min-height:var(--control-height-xs);padding:0 var(--space-2)}.protected-text{color:var(--muted-foreground);font-size:var(--font-auxiliary)}.hr-search{display:grid;grid-template-columns:minmax(220px,480px) max-content;align-items:end;gap:var(--space-3);padding:var(--space-4)}.hr-search [data-slot="field"],.permission-dialog [data-slot="field"]{display:grid;gap:var(--gap-action)}.hr-search [data-slot="field-label"],.permission-dialog [data-slot="field-label"]{font-size:var(--font-auxiliary);font-weight:500;color:var(--text-color-2)}.search-results{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--gap-content);padding:0 var(--panel-inset) var(--space-6)}.search-results article{display:flex;align-items:center;justify-content:space-between;gap:var(--space-4);padding:var(--inset-compact) var(--space-4);border:var(--border-width) solid var(--line);background:rgb(var(--container-bg-color))}.search-results article div{display:grid;grid-template-columns:auto auto;gap:3px var(--gap-content)}.search-results article strong{font-size:var(--font-emphasis)}.search-results article span{color:var(--blue);font-size:var(--font-auxiliary)}.search-results article small{grid-column:1/-1;color:var(--muted-foreground)}.search-results article button{flex:0 0 auto}.search-hint{margin:0;padding:0 var(--panel-inset) var(--space-6);color:var(--muted-foreground);font-size:var(--font-auxiliary)}.permission-dialog{width:min(var(--dialog-width-small),100%);padding:var(--space-6);border:var(--border-width) solid var(--line);background:rgb(var(--container-bg-color));box-shadow:var(--theme-popover-shadow)}.permission-dialog header{display:flex;align-items:flex-start;justify-content:space-between}.permission-dialog h2{margin:5px 0 0;font-size:var(--font-section-title)}.permission-dialog>p{margin:var(--panel-stack-gap) 0 var(--space-4);color:var(--muted-foreground);font-size:var(--font-body)}.permission-dialog [data-slot="field-description"]{color:var(--muted-foreground);line-height:1.6}.dialog-error{margin:var(--space-3) 0 0!important;padding:var(--space-1) 0;color:rgb(var(--error-color))!important}.permission-dialog footer{display:flex;justify-content:flex-end;gap:var(--gap-content);margin-top:var(--panel-stack-gap)}
@media(max-width:760px){.search-results{grid-template-columns:1fr}.hr-search{grid-template-columns:1fr}}
</style>
