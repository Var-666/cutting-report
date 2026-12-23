<script setup lang="ts">
import { computed } from 'vue'
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem, useSidebar } from '@/components/ui/sidebar'
import { useRouterPush } from '@/composables/useRouterPush'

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
      <SidebarMenuButton
        :is-active="item.key === active"
        :aria-current="item.key === active ? 'page' : undefined"
        :aria-label="rail ? item.label : undefined"
        :title="rail ? item.label : undefined"
        @click="navigate(item.key)"
      >
        <component :is="item.icon" v-if="item.icon" />
        <span v-if="!rail">{{ item.label }}</span>
      </SidebarMenuButton>
    </SidebarMenuItem>
  </SidebarMenu>
</template>
