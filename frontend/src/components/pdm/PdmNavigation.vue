<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ChevronRight, Layers, LayoutDashboard, Pin, PinOff } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from '@/components/ui/sidebar'
import { reportProfessions } from '@/utils/pdmNavigation'
import PdmKindMenu from './PdmKindMenu.vue'

const route = useRoute()
const overview = computed(() => route.query.profession == null && route.query.project == null)
const pinned = ref(true)
const professionsOpen = ref(false)
const activeMenu = ref('')

watch(() => route.query, ({ profession, project }) => {
  if (typeof profession === 'string' && profession) {
    professionsOpen.value = true
    activeMenu.value = 'profession:' + profession
  } else {
    if (overview.value) professionsOpen.value = false
    activeMenu.value = project != null ? 'project' : ''
  }
}, { immediate: true })
</script>

<template>
  <aside class="group/pdm flex shrink-0 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar text-sidebar-foreground motion-safe:transition-[width]"
    :class="pinned ? 'w-44' : 'w-10 hover:w-44 has-[:focus-visible]:w-44'">
    <header class="admin-topbar flex h-12 shrink-0 items-center justify-between gap-1 border-b border-sidebar-border"
      :class="pinned ? 'px-3' : 'px-1 group-hover/pdm:px-3 group-has-[:focus-visible]/pdm:px-3'">
      <strong class="truncate px-2 text-sm font-medium" :class="!pinned && 'hidden group-hover/pdm:block group-has-[:focus-visible]/pdm:block'">CSS资料统计</strong>
      <Button variant="ghost" size="icon-sm" class="shrink-0 text-muted-foreground"
        :aria-label="pinned ? '取消固定菜单' : '固定菜单'" @click="pinned = !pinned">
        <PinOff v-if="pinned" /><Pin v-else />
      </Button>
    </header>
    <nav aria-label="CSS资料统计导航" class="min-h-0 overflow-auto overscroll-contain px-3 py-3"
      :class="!pinned && 'hidden group-hover/pdm:block group-has-[:focus-visible]/pdm:block'">
      <SidebarMenuButton as-child :is-active="overview">
        <RouterLink :to="{ name: 'pdm-statistics' }" :aria-current="overview ? 'page' : undefined">
          <LayoutDashboard /><span>CSS资料总览</span>
        </RouterLink>
      </SidebarMenuButton>
      <Collapsible v-model:open="professionsOpen" class="group/professions mt-2">
        <CollapsibleTrigger as-child>
          <SidebarMenuButton :is-active="!professionsOpen && !!route.query.profession">
            <Layers /><span>专业</span>
            <ChevronRight class="ml-auto size-3.5! transition-transform duration-150 group-data-[state=open]/professions:rotate-90 motion-reduce:transition-none" />
          </SidebarMenuButton>
        </CollapsibleTrigger>
        <CollapsibleContent class="overflow-hidden duration-150 motion-safe:data-[state=open]:animate-collapsible-down motion-safe:data-[state=closed]:animate-collapsible-up">
          <SidebarMenu class="pt-1 pl-5" aria-label="专业">
            <SidebarMenuItem v-for="name in reportProfessions" :key="name">
              <PdmKindMenu v-model="activeMenu" :profession="name" />
            </SidebarMenuItem>
          </SidebarMenu>
        </CollapsibleContent>
      </Collapsible>
      <div class="mt-2 border-t border-sidebar-border pt-2">
        <PdmKindMenu v-model="activeMenu" />
      </div>
    </nav>
  </aside>
</template>
