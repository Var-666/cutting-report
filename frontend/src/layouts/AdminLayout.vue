<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { LogOut, Pin, PinOff, Settings } from '@lucide/vue'
import { SidebarProvider, Sidebar, SidebarContent, SidebarFooter, SidebarHeader, SidebarInset, SidebarMenuButton, SidebarTrigger } from '@/components/ui/sidebar'
import { SIDEBAR_COOKIE_NAME } from '@/components/ui/sidebar/utils'
import { Button } from '@/components/ui/button'
import { useRouteStore } from '@/store/modules/route'
import { useDeviceSelection } from '@/composables/useDeviceSelection'
import { selectedLineType } from '@/utils/productionLines'
import { logout } from '@/router'
import projectLogo from '@/assets/project-logo.png'
import ThemeHeaderTools from './modules/ThemeHeaderTools.vue'
import AdminBreadcrumb from './modules/AdminBreadcrumb.vue'
import NavigationMenu from './modules/NavigationMenu.vue'
import AdminPageView from './AdminPageView.vue'

const routes = useRouteStore()
const route = useRoute()
const pinned = ref(true)
const railDismissed = ref(false)
const savedSidebar = document.cookie.split('; ').find(cookie => cookie.startsWith(`${SIDEBAR_COOKIE_NAME}=`))
const navigationPreference = ref(savedSidebar ? savedSidebar.endsWith('=true') : undefined)
const pdm = computed(() => routes.section === 'pdm')
const hasSecondary = computed(() => pdm.value || routes.secondaryMenus.length > 0)
const navigationOpen = computed(() => navigationPreference.value ?? !hasSecondary.value)
const { deviceSelection, switching, loadDevices } = useDeviceSelection()
const devicePage = computed(() => routes.section === 'line' && route.name !== 'cutting-dispatch')
const pageReady = computed(() => !devicePage.value || (deviceSelection.ready
  && (!route.meta.line || route.meta.line === selectedLineType(deviceSelection.items, deviceSelection.id))))
const activeKey = computed(() => routes.findMenu(route.meta.activeMenu || route.name || '')?.key || '')
</script>

<template>
  <SidebarProvider
    class="admin-shell h-dvh overflow-hidden bg-sidebar"
    :style="{ '--sidebar-width': '12rem', '--sidebar-width-icon': '3.5rem' }"
    :open="navigationOpen"
    @update:open="navigationPreference = $event"
  >
    <a class="skip-link" href="#admin-main">跳到主要内容</a>
    <Sidebar collapsible="icon" class="primary-navigation border-sidebar-border/50" aria-label="管理员导航"
      :data-dismissed="railDismissed" @mouseleave="railDismissed = false" @keydown.esc="railDismissed = true">
      <SidebarHeader class="p-3">
        <RouterLink to="/admin/home" aria-label="生产管理" class="flex h-9 items-center gap-2.5 overflow-hidden px-1 whitespace-nowrap font-semibold text-foreground">
          <img :src="projectLogo" alt="" class="size-6 shrink-0" /><span>生产管理</span>
        </RouterLink>
      </SidebarHeader>
      <SidebarContent class="px-3 group-data-[collapsible=icon]:overflow-y-auto">
        <nav aria-label="公共功能与生产产线" :aria-busy="switching || deviceSelection.loading">
          <NavigationMenu :items="routes.primaryMenus" :active="routes.primaryKey" primary @dismiss-rail="railDismissed = true" />
          <div v-if="routes.lineGroups.length" class="mt-4 border-t border-sidebar-border pt-4">
            <NavigationMenu :items="routes.lineGroups" :active="routes.primaryKey" primary @dismiss-rail="railDismissed = true" />
          </div>
          <span v-if="deviceSelection.loading" role="status">加载中…</span>
          <div v-else-if="deviceSelection.error" role="alert" :title="deviceSelection.error">加载失败<Button variant="outline" @click="loadDevices()">重试</Button></div>
          <span v-else-if="deviceSelection.ready && !deviceSelection.items.length" role="status">暂无设备</span>
        </nav>
      </SidebarContent>
      <SidebarFooter v-if="routes.settingsMenu" class="p-3">
        <SidebarMenuButton aria-label="系统设置" :is-active="routes.section === 'settings'" as-child>
          <RouterLink :to="routes.settingsMenu.routePath"><Settings /><span>系统设置</span></RouterLink>
        </SidebarMenuButton>
      </SidebarFooter>
    </Sidebar>
    <aside v-if="hasSecondary" class="group/secondary relative shrink-0 overflow-hidden bg-sidebar text-sidebar-foreground motion-safe:transition-[width,box-shadow] duration-200 ease-out"
      :data-pinned="pinned" :class="pinned ? 'w-44 max-md:w-40' : 'w-10 hover:w-44 hover:shadow-md has-[:focus-visible]:w-44 has-[:focus-visible]:shadow-md'">
      <div class="flex h-full flex-col">
        <header class="flex h-15 shrink-0 items-center justify-between gap-1" :class="pinned ? 'px-3' : 'px-1 group-hover/secondary:px-3 group-has-[:focus-visible]/secondary:px-3'">
          <strong class="truncate px-2 text-sm font-medium text-sidebar-foreground" :title="routes.section === 'line' ? routes.activeLine?.name : undefined" :class="!pinned && 'hidden group-hover/secondary:block group-has-[:focus-visible]/secondary:block'">{{ pdm ? 'CSS资料统计' : routes.section === 'settings' ? '系统设置' : routes.activeLine?.name }}</strong>
          <Button variant="ghost" size="icon-sm" class="shrink-0 text-muted-foreground" :aria-label="pinned ? '取消固定菜单' : '固定菜单'" @click="pinned = !pinned"><PinOff v-if="pinned" /><Pin v-else /></Button>
        </header>
        <nav class="secondary-menu min-h-0 overflow-auto overscroll-contain px-3" :class="!pinned && 'hidden group-hover/secondary:block group-has-[:focus-visible]/secondary:block'" aria-label="功能菜单">
          <div v-if="pdm" id="pdm-navigation" />
          <NavigationMenu v-else :items="routes.secondaryMenus" :active="activeKey" />
        </nav>
      </div>
    </aside>
    <SidebarInset class="m-0 min-w-0 overflow-hidden md:my-2 md:mr-2 md:rounded-xl">
      <header class="flex min-h-12 flex-wrap items-center gap-2 border-b bg-card px-3 text-muted-foreground">
        <SidebarTrigger aria-label="展开或收起主导航" />
        <AdminBreadcrumb :lines="deviceSelection.items" />
        <div class="ml-auto flex items-center gap-1">
          <ThemeHeaderTools />
          <Button variant="ghost" size="icon-sm" title="退出登录" aria-label="退出登录" @click="logout"><LogOut /><span class="sr-only">退出登录</span></Button>
        </div>
      </header>
      <div id="admin-main" tabindex="-1" class="admin-main min-h-0 flex-1 overflow-auto p-3 lg:p-4 xl:p-5 outline-none">
        <AdminPageView :ready="pageReady" :device-id="deviceSelection.id" :device-page="devicePage" />
      </div>
    </SidebarInset>
  </SidebarProvider>
</template>
