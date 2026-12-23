<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { AlertTriangle, History, RefreshCw } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import AccessPersonnelTab from '@/components/settings/AccessPersonnelTab.vue'
import AccessRolesTab from '@/components/settings/AccessRolesTab.vue'
import AccessAuditSheet from '@/components/settings/AccessAuditSheet.vue'
import { grantAdminAccess, revokeAdminAccess } from '@/api/auth'
import { useAccessManagement } from '@/composables/useAccessManagement'
import { toError } from '@/utils/errors'

const access = useAccessManagement()
const activeTab = ref<'personnel' | 'roles'>('personnel')
const auditOpen = ref(false)
const loadError = ref('')
const adminSaving = ref(false)
let disposed = false

const busy = computed(() => access.saving.value || adminSaving.value)
const authorizedCount = computed(() =>
  access.users.value.filter(user => user.role === 'admin' || Boolean(user.access?.role_id)).length)

async function loadAccess() {
  loadError.value = ''
  try {
    await access.refresh()
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') return
    loadError.value = toError(caught).message
  }
}

async function runAdminMutation(action: () => Promise<unknown>) {
  if (busy.value) throw new Error('授权变更处理中')
  adminSaving.value = true
  try {
    const result = await action()
    if (!disposed) {
      try {
        await access.refresh()
      } catch (caught) {
        if (!(caught instanceof DOMException && caught.name === 'AbortError')) {
          access.refreshError.value = '变更已保存，请刷新权限列表'
        }
      }
    }
    return result
  } finally {
    adminSaving.value = false
  }
}

const grantAdmin = (externalId: string, currentPassword: string) =>
  runAdminMutation(() => grantAdminAccess(externalId, currentPassword))

const revokeAdmin = (userId: string, currentPassword: string) =>
  runAdminMutation(() => revokeAdminAccess(userId, currentPassword))

onMounted(() => {
  loadAccess().catch(() => {})
})

onBeforeUnmount(() => {
  disposed = true
})
</script>

<template>
  <div class="access-page flex w-full min-w-0 flex-col gap-4 pb-8">
    <!-- 开放式页头 -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-baseline gap-2.5">
        <h1 class="m-0 text-[22px] font-semibold tracking-[-0.025em] text-foreground">权限管理</h1>
        <span
          v-if="access.catalog.value.roles.length || access.users.value.length"
          class="text-[13px] tabular-nums text-muted-foreground"
        >
          {{ authorizedCount }} 位已授权 · {{ access.catalog.value.roles.length }} 个角色
        </span>
      </div>
      <div class="flex items-center gap-2">
        <Button size="sm" variant="outline" @click="auditOpen = true">
          <History class="size-3.5" />
          授权记录
        </Button>
        <Button size="sm" variant="outline" :loading="access.loading.value" @click="loadAccess">
          <RefreshCw v-if="!access.loading.value" class="size-3.5" />
          {{ access.loading.value ? '刷新中' : '刷新' }}
        </Button>
      </div>
    </header>

    <!-- 变更已保存但刷新失败提示 -->
    <div
      v-if="access.refreshError.value"
      role="alert"
      class="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-(--home-weld-soft) px-4 py-2.5 text-[12.5px] text-(--home-weld-text)"
    >
      <div class="flex items-center gap-2">
        <AlertTriangle class="size-4 shrink-0" aria-hidden="true" />
        <span>{{ access.refreshError.value }}</span>
      </div>
      <Button size="xs" variant="outline" :disabled="access.loading.value" @click="loadAccess">立即刷新</Button>
    </div>

    <!-- 目录读取失败提示 -->
    <div
      v-if="loadError"
      role="alert"
      class="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-(--home-err-soft) px-4 py-2.5 text-[12.5px] text-(--home-err-text)"
    >
      <span>{{ loadError }}</span>
      <Button size="xs" variant="outline" :disabled="access.loading.value" @click="loadAccess">重试</Button>
    </div>

    <!-- 双标签控制台：人员管理（默认） + 角色管理 -->
    <Tabs v-model="activeTab" class="flex flex-col gap-4">
      <div class="border-b border-border">
        <TabsList class="h-auto w-fit justify-start gap-6 rounded-none bg-transparent p-0">
          <TabsTrigger
            value="personnel"
            class="access-tab relative h-10 flex-none rounded-none border-0 border-b-2 border-transparent bg-transparent px-0.5 pb-2.5 pt-2 text-[13.5px] font-medium text-muted-foreground shadow-none transition-colors hover:text-foreground data-[state=active]:border-foreground data-[state=active]:bg-transparent data-[state=active]:font-semibold data-[state=active]:text-foreground data-[state=active]:shadow-none dark:data-[state=active]:border-foreground dark:data-[state=active]:bg-transparent"
          >
            人员管理
            <span v-if="authorizedCount" class="ml-1 text-[12px] tabular-nums text-muted-foreground">
              {{ authorizedCount }}
            </span>
          </TabsTrigger>
          <TabsTrigger
            value="roles"
            class="access-tab relative h-10 flex-none rounded-none border-0 border-b-2 border-transparent bg-transparent px-0.5 pb-2.5 pt-2 text-[13.5px] font-medium text-muted-foreground shadow-none transition-colors hover:text-foreground data-[state=active]:border-foreground data-[state=active]:bg-transparent data-[state=active]:font-semibold data-[state=active]:text-foreground data-[state=active]:shadow-none dark:data-[state=active]:border-foreground dark:data-[state=active]:bg-transparent"
          >
            角色管理
            <span v-if="access.catalog.value.roles.length" class="ml-1 text-[12px] tabular-nums text-muted-foreground">
              {{ access.catalog.value.roles.length }}
            </span>
          </TabsTrigger>
        </TabsList>
      </div>

      <TabsContent value="personnel" class="m-0 outline-none">
        <AccessPersonnelTab
          :catalog="access.catalog.value"
          :users="access.users.value"
          :members="access.members.value"
          :loading="access.loading.value"
          :saving="busy"
          :assign-role="access.assign"
          :grant-admin="grantAdmin"
          :revoke-admin="revokeAdmin"
          :search-hr="access.searchHrPeople"
        />
      </TabsContent>

      <TabsContent value="roles" class="m-0 outline-none">
        <AccessRolesTab
          :catalog="access.catalog.value"
          :users="access.users.value"
          :loading="access.loading.value"
          :saving="busy"
          :create-role="access.create"
          :update-role="access.update"
          :delete-role="access.remove"
        />
      </TabsContent>
    </Tabs>

    <!-- 授权记录抽屉 -->
    <AccessAuditSheet
      v-model:open="auditOpen"
      :users="access.users.value"
      :roles="access.catalog.value.roles"
      :fetch-audits="access.getAccessAudits"
    />
  </div>
</template>

<style scoped>
@container admin-main (min-width: 1520px) {
  .access-page {
    gap: 20px;
  }
  .access-page :deep(section > header) {
    padding: 16px 24px;
  }
}
</style>
