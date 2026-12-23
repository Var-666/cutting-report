<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ChevronsUpDown, LogOut, Search, Settings } from '@lucide/vue'
import { SidebarProvider, Sidebar, SidebarContent, SidebarFooter, SidebarHeader, SidebarInset, SidebarMenuButton, SidebarTrigger } from '@/components/ui/sidebar'
import { SIDEBAR_COOKIE_NAME } from '@/components/ui/sidebar/utils'
import { Button } from '@/components/ui/button'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { useRouteStore } from '@/store/modules/route'
import { useDeviceSelection } from '@/composables/useDeviceSelection'
import { selectedLineType } from '@/utils/productionLines'
import { roleHome, session } from '@/state/session'
import { logout } from '@/router'
import { $t } from '@/locales'
import projectLogo from '@/assets/project-logo.png'
import ThemeHeaderTools from './modules/ThemeHeaderTools.vue'
import AdminBreadcrumb from './modules/AdminBreadcrumb.vue'
import NavigationMenu from './modules/NavigationMenu.vue'
import SidebarLinesSection from './modules/SidebarLinesSection.vue'
import AdminSubTabs from './modules/AdminSubTabs.vue'
import AdminPageView from './AdminPageView.vue'

const routes = useRouteStore()
const route = useRoute()
const searchOpen = ref(false)
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl K'

const savedSidebar = document.cookie.split('; ').find(cookie => cookie.startsWith(`${SIDEBAR_COOKIE_NAME}=`))
const navigationPreference = ref(savedSidebar ? savedSidebar.endsWith('=true') : true)
const navigationOpen = computed(() => navigationPreference.value)

const { deviceSelection, switching, loadDevices } = useDeviceSelection()
const devicePage = computed(() => routes.section === 'line' && route.name !== 'cutting-dispatch')
const pageReady = computed(() => {
  if (!devicePage.value) return true
  if (!deviceSelection.ready) return false
  const type = route.meta.line
  if (!type || type === selectedLineType(deviceSelection.items, deviceSelection.id)) return true
  // 目录中没有型材产线时，由报表页展示已有的未连接提示。
  return type === 'profile_cutting' && !deviceSelection.items.some(line => line.type === type)
})
const activeKey = computed(() => routes.findMenu(route.meta.activeMenu || route.name || '')?.key || '')

const isPdm = computed(() => routes.section === 'pdm')
const pdmTab = computed<'overview' | 'profession' | 'project'>(() => {
  if (route.query.profession != null) return 'profession'
  if (route.query.project != null) return 'project'
  return 'overview'
})
const pdmKindLabel = computed(() => typeof route.query.type === 'string' && route.query.type ? route.query.type : '设备资料')
const pdmTabs = computed(() => [
  { key: 'overview' as const, label: '总览', to: { name: 'pdm-statistics' } },
  { key: 'profession' as const, label: '按专业', to: { name: 'pdm-statistics', query: { profession: typeof route.query.profession === 'string' ? route.query.profession : '', type: pdmKindLabel.value } } },
  { key: 'project' as const, label: '按项目', to: { name: 'pdm-statistics', query: { project: route.query.project ?? '', type: pdmKindLabel.value } } },
])
const hasSubTabs = computed(() => routes.secondaryMenus.length > 0)
const subTabsLabel = computed(() => {
  if (routes.section === 'settings') return '全局配置'
  if (routes.section === 'line') return routes.activeLine?.name || ''
  return ''
})
const subTabsType = computed(() => routes.section === 'line' ? routes.activeLine?.type : undefined)

const accountName = computed(() => session.user?.display_name || session.user?.username || '管理员')
const accountInitial = computed(() => accountName.value.slice(0, 1).toUpperCase())
const accountRole = computed(() => session.user?.access?.name ?? (session.user?.role === 'admin' ? '全局权限' : '操作员'))
</script>

<template>
  <SidebarProvider
    class="admin-shell h-dvh overflow-hidden bg-background"
    :style="{ '--sidebar-width': 'var(--admin-sidebar-width, 14rem)', '--sidebar-width-icon': '3.625rem' }"
    :open="navigationOpen"
    @update:open="navigationPreference = $event"
  >
    <a class="skip-link" href="#admin-main">跳到主要内容</a>
    <Sidebar collapsible="icon" class="primary-navigation border-r border-sidebar-border" aria-label="管理员导航">
      <SidebarHeader class="h-12 shrink-0 justify-center border-b border-sidebar-border px-3.5 group-data-[collapsible=icon]:px-0">
        <RouterLink
          :to="roleHome()"
          aria-label="生产管理"
          class="flex h-8 items-center gap-2.5 overflow-hidden whitespace-nowrap font-semibold text-foreground group-data-[collapsible=icon]:justify-center"
        >
          <img :src="projectLogo" alt="" class="size-6 shrink-0" />
          <span class="text-[13.5px] tracking-[-0.015em] group-data-[collapsible=icon]:hidden">生产管理</span>
        </RouterLink>
      </SidebarHeader>

      <div class="shrink-0 px-2.5 pt-2.5 pb-1 group-data-[collapsible=icon]:px-0">
        <button
          type="button"
          data-slot="sidebar-search"
          class="flex h-8 w-full items-center gap-2 rounded-[8px] border border-sidebar-border bg-card px-2.5 text-[12px] text-muted-foreground transition-colors hover:border-foreground/20 hover:text-foreground focus-visible:ring-2 focus-visible:ring-sidebar-ring focus-visible:outline-none group-data-[collapsible=icon]:mx-auto group-data-[collapsible=icon]:w-9 group-data-[collapsible=icon]:justify-center group-data-[collapsible=icon]:px-0"
          :aria-label="$t('common.search')"
          aria-keyshortcuts="Control+K Meta+K"
          aria-haspopup="dialog"
          :aria-expanded="searchOpen"
          @click="searchOpen = true"
        >
          <Search class="size-3.5 shrink-0" />
          <span class="min-w-0 flex-1 truncate text-left group-data-[collapsible=icon]:hidden">搜索</span>
          <kbd class="shrink-0 rounded-[4px] bg-muted px-1.5 py-[1px] font-sans text-[10.5px] font-medium leading-[14px] text-muted-foreground group-data-[collapsible=icon]:hidden">{{ shortcut }}</kbd>
        </button>
      </div>

      <SidebarContent class="px-2.5 py-2 group-data-[collapsible=icon]:overflow-y-auto">
        <nav class="space-y-4" aria-label="公共功能与生产产线" :aria-busy="switching || deviceSelection.loading">
          <div class="space-y-0.5">
            <p class="px-[9px] pb-0.5 text-[11px] font-medium tracking-[0.02em] text-muted-foreground/80 group-data-[collapsible=icon]:hidden">工作台</p>
            <NavigationMenu :items="routes.primaryMenus" :active="routes.primaryKey" primary />
          </div>

          <SidebarLinesSection :lines="routes.navigationLines" :active-key="routes.primaryKey" />

          <span v-if="deviceSelection.loading" role="status" class="block px-2 text-xs text-muted-foreground group-data-[collapsible=icon]:hidden">加载中…</span>
          <div v-else-if="deviceSelection.error" role="alert" :title="deviceSelection.error" class="space-y-1 px-2 text-xs text-muted-foreground group-data-[collapsible=icon]:hidden">
            <span>加载失败</span>
            <Button variant="outline" size="xs" @click="loadDevices()">重试</Button>
          </div>
          <span v-else-if="deviceSelection.ready && !deviceSelection.items.length" role="status" class="block px-2 text-xs text-muted-foreground group-data-[collapsible=icon]:hidden">暂无设备</span>
        </nav>
      </SidebarContent>

      <SidebarFooter class="shrink-0 gap-1 border-t border-sidebar-border px-2.5 py-2">
        <SidebarMenuButton
          v-if="routes.settingsMenu"
          aria-label="系统设置"
          :title="navigationOpen ? undefined : '系统设置'"
          :is-active="routes.section === 'settings'"
          as-child
        >
          <RouterLink :to="routes.settingsMenu.routePath">
            <Settings />
            <span class="group-data-[collapsible=icon]:hidden">系统设置</span>
          </RouterLink>
        </SidebarMenuButton>
        <DropdownMenu>
          <DropdownMenuTrigger
            class="flex h-11 w-full items-center gap-2 rounded-lg pr-2 pl-1 text-left hover:bg-sidebar-accent focus-visible:ring-2 focus-visible:ring-sidebar-ring focus-visible:outline-none data-[state=open]:bg-sidebar-accent group-data-[collapsible=icon]:h-9 group-data-[collapsible=icon]:justify-center group-data-[collapsible=icon]:px-0"
            :aria-label="`账号菜单，${accountName}，${accountRole}`"
            :title="navigationOpen ? undefined : `${accountName} · 账号菜单`"
          >
            <Avatar class="size-7" aria-hidden="true">
              <AvatarFallback class="bg-primary/10 text-xs font-semibold text-primary">{{ accountInitial }}</AvatarFallback>
            </Avatar>
            <span class="grid min-w-0 flex-1 gap-0.5 group-data-[collapsible=icon]:hidden">
              <span class="truncate text-[13px] leading-tight font-medium text-foreground">{{ accountName }}</span>
              <span class="truncate text-[11px] leading-tight text-muted-foreground">{{ accountRole }}</span>
            </span>
            <ChevronsUpDown class="size-4 shrink-0 text-muted-foreground group-data-[collapsible=icon]:hidden" />
          </DropdownMenuTrigger>
          <DropdownMenuContent
            :side="navigationOpen ? 'top' : 'right'"
            :align="navigationOpen ? 'start' : 'end'"
            :side-offset="8"
            class="w-(--reka-dropdown-menu-trigger-width) min-w-48 rounded-lg"
          >
            <div v-if="!navigationOpen" class="mb-1 grid gap-0.5 border-b px-2 py-2">
              <span class="truncate text-sm font-medium" :title="accountName">{{ accountName }}</span>
              <span class="truncate text-xs text-muted-foreground" :title="accountRole">{{ accountRole }}</span>
            </div>
            <DropdownMenuItem @select="logout">
              <LogOut />退出登录
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarFooter>
    </Sidebar>

    <SidebarInset class="m-0 min-w-0 overflow-hidden bg-background">
      <header class="admin-topbar flex h-12 shrink-0 items-center gap-2 border-b border-border bg-background px-3 text-muted-foreground">
        <SidebarTrigger aria-label="展开或收起主导航" class="text-muted-foreground hover:text-foreground" />
        <AdminBreadcrumb :lines="routes.navigationLines" />
        <div class="ml-auto flex items-center gap-1">
          <ThemeHeaderTools v-model:open="searchOpen" />
        </div>
      </header>
      <AdminSubTabs
        v-if="hasSubTabs"
        :items="routes.secondaryMenus"
        :active-key="activeKey"
        :context-label="subTabsLabel"
        :context-type="subTabsType"
      />
      <nav
        v-else-if="isPdm"
        aria-label="CSS资料统计导航"
        class="shrink-0 border-b border-border bg-background px-4 lg:px-5 xl:px-6"
      >
        <div class="mx-auto flex w-full max-w-[1920px] items-center justify-between gap-4">
          <div class="flex min-w-0 items-center gap-5 overflow-x-auto">
            <RouterLink
              v-for="tab in pdmTabs"
              :key="tab.key"
              :to="tab.to"
              class="relative shrink-0 whitespace-nowrap py-2.5 text-[13px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              :class="pdmTab === tab.key
                ? 'font-semibold text-foreground after:absolute after:inset-x-0 after:bottom-0 after:h-[1.75px] after:rounded-full after:bg-foreground'
                : 'font-normal text-muted-foreground hover:text-foreground'"
              :aria-current="pdmTab === tab.key ? 'page' : undefined"
            >
              {{ tab.label }}
            </RouterLink>
          </div>
          <span class="hidden shrink-0 text-[11.5px] text-muted-foreground sm:inline">CSS 资料统计</span>
        </div>
      </nav>
      <div id="admin-main" tabindex="-1" class="admin-main min-h-0 flex-1 overflow-auto p-4 lg:p-5 xl:px-6 outline-none">
        <AdminPageView :ready="pageReady" :device-id="deviceSelection.id" :device-page="devicePage" />
      </div>
    </SidebarInset>
  </SidebarProvider>
</template>
