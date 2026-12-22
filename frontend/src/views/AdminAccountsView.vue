<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { AlertTriangle, History, RefreshCw } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import AccessAdminsTab from '@/components/settings/AccessAdminsTab.vue'
import AccessRolesTab from '@/components/settings/AccessRolesTab.vue'
import AccessAssignmentsTab from '@/components/settings/AccessAssignmentsTab.vue'
import AccessAuditSheet from '@/components/settings/AccessAuditSheet.vue'
import { useAccessManagement } from '@/composables/useAccessManagement'
import { toError } from '@/utils/errors'

const access = useAccessManagement()
const activeTab = ref('admins')
const auditOpen = ref(false)
const loadError = ref('')
const adminsTabRef = ref<InstanceType<typeof AccessAdminsTab> | null>(null)

async function loadAccess() {
  loadError.value = ''
  try {
    await access.refresh()
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') return
    loadError.value = toError(caught).message
  }
}

async function refreshAll() {
  await Promise.all([
    loadAccess(),
    adminsTabRef.value?.reload(),
  ])
}

onMounted(() => {
  loadAccess().catch(() => {})
})
</script>

<template>
  <div class="flex w-full min-w-0 flex-col gap-4 pb-8">
    <!-- 开放式页头 -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-baseline gap-2.5">
        <h1 class="m-0 text-[22px] font-semibold tracking-[-0.025em] text-foreground">权限管理</h1>
        <span
          v-if="access.catalog.value.roles.length || access.users.value.length"
          class="text-[13px] tabular-nums text-muted-foreground"
        >
          {{ access.catalog.value.roles.length }} 个角色 · {{ access.users.value.length }} 个账号
        </span>
      </div>
      <div class="flex items-center gap-2">
        <Button size="sm" variant="outline" @click="auditOpen = true">
          <History class="size-3.5" />
          授权记录
        </Button>
        <Button size="sm" variant="outline" :loading="access.loading.value" @click="refreshAll">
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
      <Button size="xs" variant="outline" :disabled="access.loading.value" @click="refreshAll">立即刷新</Button>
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

    <!-- 三标签控制台（克制细底线样式） -->
    <Tabs v-model="activeTab" class="flex flex-col gap-4">
      <div class="border-b border-border">
        <TabsList class="h-auto w-fit justify-start gap-6 rounded-none bg-transparent p-0">
          <TabsTrigger
            value="admins"
            class="access-tab relative h-10 flex-none rounded-none border-0 border-b-2 border-transparent bg-transparent px-0.5 pb-2.5 pt-2 text-[13.5px] font-medium text-muted-foreground shadow-none transition-colors hover:text-foreground data-[state=active]:border-foreground data-[state=active]:bg-transparent data-[state=active]:font-semibold data-[state=active]:text-foreground data-[state=active]:shadow-none dark:data-[state=active]:border-foreground dark:data-[state=active]:bg-transparent"
          >
            管理员管理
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
          <TabsTrigger
            value="assignments"
            class="access-tab relative h-10 flex-none rounded-none border-0 border-b-2 border-transparent bg-transparent px-0.5 pb-2.5 pt-2 text-[13.5px] font-medium text-muted-foreground shadow-none transition-colors hover:text-foreground data-[state=active]:border-foreground data-[state=active]:bg-transparent data-[state=active]:font-semibold data-[state=active]:text-foreground data-[state=active]:shadow-none dark:data-[state=active]:border-foreground dark:data-[state=active]:bg-transparent"
          >
            人员授权
          </TabsTrigger>
        </TabsList>
      </div>

      <TabsContent value="admins" class="m-0 outline-none">
        <AccessAdminsTab
          ref="adminsTabRef"
          :users="access.users.value"
          @changed="loadAccess"
        />
      </TabsContent>

      <TabsContent value="roles" class="m-0 outline-none">
        <AccessRolesTab
          :catalog="access.catalog.value"
          :users="access.users.value"
          :loading="access.loading.value"
          :saving="access.saving.value"
          :create-role="access.create"
          :update-role="access.update"
          :delete-role="access.remove"
        />
      </TabsContent>

      <TabsContent value="assignments" class="m-0 outline-none">
        <AccessAssignmentsTab
          :catalog="access.catalog.value"
          :users="access.users.value"
          :members="access.members.value"
          :loading="access.loading.value"
          :saving="access.saving.value"
          :assign-role="access.assign"
          :search-hr="access.searchHrPeople"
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
