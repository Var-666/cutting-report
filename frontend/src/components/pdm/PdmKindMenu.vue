<script setup lang="ts">
import { computed } from 'vue'
import { useEventBus } from '@vueuse/core'
import { useRoute } from 'vue-router'
import { ChevronRight, FileStack, FolderOpen, Settings2 } from '@lucide/vue'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { SidebarMenuButton, SidebarMenuSub, SidebarMenuSubButton, SidebarMenuSubItem } from '@/components/ui/sidebar'
import { pdmDocumentKinds } from '@/utils/pdmFilters'
import { openPdmProjectDialog, pdmNavigationKind } from '@/utils/pdmNavigation'

const props = defineProps<{ profession?: string }>()
const activeMenu = defineModel<string>({ required: true })
const route = useRoute()
const projectDialog = useEventBus<void>(openPdmProjectDialog)
const label = computed(() => props.profession ?? '项目')
const menuKey = computed(() => props.profession ? 'profession:' + props.profession : 'project')
const scope = computed(() => props.profession
  ? { profession: props.profession }
  : { project: route.query.project ?? '' })
const active = computed(() => props.profession
  ? route.query.profession === props.profession
  : route.query.project != null)
const activeKind = computed(() => pdmNavigationKind(route.query.type)?.value ?? 'equipment')

function closeMenu(event: KeyboardEvent) {
  if (activeMenu.value !== menuKey.value) return
  const root = event.currentTarget as HTMLElement
  root.querySelector<HTMLButtonElement>('button')?.focus()
  activeMenu.value = ''
}
</script>

<template>
  <Collapsible :open="activeMenu === menuKey" class="group/kind"
    @update:open="activeMenu = $event ? menuKey : ''" @keydown.esc="closeMenu">
    <CollapsibleTrigger as-child>
      <SidebarMenuButton :is-active="active && activeMenu !== menuKey"
        class="data-[state=open]:font-medium data-[state=open]:text-foreground">
        <FolderOpen v-if="!profession" />
        <span class="truncate">{{ label }}</span>
        <ChevronRight class="ml-auto size-3.5! transition-transform duration-150 group-data-[state=open]/kind:rotate-90 motion-reduce:transition-none" />
      </SidebarMenuButton>
    </CollapsibleTrigger>
    <CollapsibleContent class="overflow-hidden duration-150 motion-safe:data-[state=open]:animate-collapsible-down motion-safe:data-[state=closed]:animate-collapsible-up">
      <SidebarMenuSub :aria-label="label + '资料类型'" class="my-1 mr-0 ml-4 gap-1 py-0 pr-0 pl-2">
        <SidebarMenuSubItem v-for="kind in pdmDocumentKinds" :key="kind.value">
          <SidebarMenuSubButton as-child :is-active="active && activeKind === kind.value"
            class="h-8 gap-2 text-[13px] transition-colors data-[active=true]:font-medium">
            <RouterLink :to="{ name: 'pdm-statistics', query: { ...scope, type: kind.label } }"
              :aria-haspopup="profession ? undefined : 'dialog'" @click.left.exact="!profession && projectDialog.emit()"
              :aria-current="active && activeKind === kind.value ? 'page' : undefined">
              <Settings2 v-if="kind.value === 'equipment'" class="size-3.5! text-primary!" />
              <FileStack v-else class="size-3.5! text-emerald-600! dark:text-emerald-400!" />
              <span>{{ kind.label }}</span>
            </RouterLink>
          </SidebarMenuSubButton>
        </SidebarMenuSubItem>
      </SidebarMenuSub>
    </CollapsibleContent>
  </Collapsible>
</template>
