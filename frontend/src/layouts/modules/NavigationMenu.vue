<script setup lang="ts">
import { computed } from 'vue'
import { Check, ChevronRight } from '@lucide/vue'
import { PopoverClose } from 'reka-ui'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem, SidebarMenuAction, useSidebar } from '@/components/ui/sidebar'
import { useRouterPush } from '@/composables/useRouterPush'

const emit = defineEmits<{ dismissRail: [] }>()
const props = defineProps<{ items: App.Global.Menu[]; active: string; primary?: boolean }>()
const { routerPushByKeyWithMetaQuery } = useRouterPush()
const { setOpenMobile, state, isMobile } = useSidebar()
const rail = computed(() => props.primary && !isMobile.value && state.value === 'collapsed')

async function navigate(key: string) {
  await routerPushByKeyWithMetaQuery(key)
  setOpenMobile(false)
}
</script>

<template>
  <SidebarMenu>
    <SidebarMenuItem v-for="item in items" :key="item.key">
      <Popover v-if="rail && item.children?.length">
        <PopoverTrigger as-child>
          <SidebarMenuButton :aria-label="item.label" :is-active="item.children.some(child => child.key === active)">
            <component :is="item.icon" v-if="item.icon" /><span>{{ item.label }}</span>
          </SidebarMenuButton>
        </PopoverTrigger>
        <PopoverContent @escape-key-down="emit('dismissRail')" side="right" align="start" :side-offset="12" :aria-label="item.label" class="max-h-(--reka-popover-content-available-height) w-52 overflow-y-auto p-1.5">
          <p class="px-2 py-1.5 text-xs font-medium text-muted-foreground">{{ item.label }}</p>
          <PopoverClose v-for="line in item.children" :key="line.key" as-child>
            <Button variant="ghost" class="w-full justify-start px-2 text-sm" :title="line.label" @click="navigate(line.key)">
              <span class="truncate">{{ line.label }}</span><Check v-if="line.key === active" class="ml-auto" />
            </Button>
          </PopoverClose>
        </PopoverContent>
      </Popover>
      <Collapsible v-else-if="item.children?.length" :default-open="true" class="group/menu mb-3">
        <SidebarMenuButton v-if="item.routeName" :is-active="item.key === active" :aria-current="item.key === active ? 'page' : undefined" @click="navigate(item.key)">
          <component :is="item.icon" v-if="item.icon" /><span>{{ item.label }}</span>
        </SidebarMenuButton>
        <CollapsibleTrigger v-if="item.routeName" as-child>
          <SidebarMenuAction :aria-label="'展开或收起' + item.label"><ChevronRight class="transition-transform duration-150 group-data-[state=open]/menu:rotate-90" /></SidebarMenuAction>
        </CollapsibleTrigger>
        <CollapsibleTrigger v-else as-child>
          <button class="flex h-8 w-full items-center gap-1 rounded-md px-2 text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-sidebar-ring focus-visible:outline-none">
            <component :is="item.icon" v-if="primary && item.icon" class="mr-1.5 size-4" />
            <span class="truncate">{{ item.label }}</span><ChevronRight class="size-3 transition-transform duration-150 group-data-[state=open]/menu:rotate-90" />
          </button>
        </CollapsibleTrigger>
        <CollapsibleContent class="mt-1" :class="primary && 'ml-4 border-l border-sidebar-border pl-2'">
          <NavigationMenu :items="item.children" :active="active" />
        </CollapsibleContent>
      </Collapsible>
      <SidebarMenuButton v-else :is-active="item.key === active" :aria-current="item.key === active ? 'page' : undefined" :aria-label="rail ? item.label : undefined" :title="rail ? undefined : item.label" @click="navigate(item.key)">
        <component :is="item.icon" v-if="item.icon" /><span>{{ item.label }}</span>
      </SidebarMenuButton>
    </SidebarMenuItem>
  </SidebarMenu>
</template>
