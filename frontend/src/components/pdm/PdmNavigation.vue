<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ChevronRight, Layers, LayoutDashboard } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from '@/components/ui/sidebar'
import PdmKindMenu from './PdmKindMenu.vue'

defineProps<{ professions: string[]; loading: boolean; error: string }>()
defineEmits<{ retry: [] }>()
const route = useRoute()
const overview = { name: 'pdm-statistics' }
const activeMenu = ref('')

const professionsOpen = ref(true)
watch(() => route.query, ({ profession, project }) => {
  if (typeof profession === 'string' && profession) {
    professionsOpen.value = true
    activeMenu.value = 'profession:' + profession
  } else {
    activeMenu.value = project != null ? 'project' : ''
  }
}, { immediate: true })
</script>

<template>
  <SidebarMenuButton as-child :is-active="!route.query.profession && route.query.project == null">
    <RouterLink :to="overview"><LayoutDashboard /><span>CSS资料总览</span></RouterLink>
  </SidebarMenuButton>
  <div v-if="error" role="alert" class="p-2 text-xs text-muted-foreground">
    资料目录加载失败<Button variant="link" size="xs" @click="$emit('retry')">重试</Button>
  </div>
  <p v-else-if="loading" class="p-2 text-xs text-muted-foreground" role="status">加载资料目录…</p>
  <div v-else class="mt-2">
    <Collapsible v-model:open="professionsOpen" class="group/professions">
      <CollapsibleTrigger as-child>
        <SidebarMenuButton :is-active="!professionsOpen && !!route.query.profession">
          <Layers /><span>专业</span>
          <ChevronRight class="ml-auto size-3.5! transition-transform duration-150 group-data-[state=open]/professions:rotate-90 motion-reduce:transition-none" />
        </SidebarMenuButton>
      </CollapsibleTrigger>
      <CollapsibleContent class="overflow-hidden duration-150 motion-safe:data-[state=open]:animate-collapsible-down motion-safe:data-[state=closed]:animate-collapsible-up">
        <SidebarMenu class="pt-1" aria-label="专业">
          <SidebarMenuItem v-for="name in professions" :key="name">
            <PdmKindMenu v-model="activeMenu" :profession="name" />
          </SidebarMenuItem>
        </SidebarMenu>
        <p v-if="!professions.length" class="py-2 pl-8 text-xs text-muted-foreground">暂无专业</p>
      </CollapsibleContent>
    </Collapsible>
    <div class="mt-2 border-t border-sidebar-border pt-2">
      <PdmKindMenu v-model="activeMenu" />
    </div>
  </div>
</template>
