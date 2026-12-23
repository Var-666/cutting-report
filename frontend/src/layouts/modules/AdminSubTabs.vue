<script setup lang="ts">
import { computed } from 'vue'
import { useRouterPush } from '@/composables/useRouterPush'

const props = defineProps<{
  items: App.Global.Menu[]
  activeKey: string
  contextLabel?: string
  contextType?: string
}>()

const { routerPushByKeyWithMetaQuery } = useRouterPush()

const tabs = computed(() => {
  const flat: App.Global.Menu[] = []
  const walk = (list: App.Global.Menu[]) => {
    for (const item of list) {
      if (item.children?.length) {
        if (item.routeName) flat.push(item)
        walk(item.children)
      } else {
        flat.push(item)
      }
    }
  }
  walk(props.items)
  return flat
})

const dotClass = computed(() => {
  if (props.contextType === 'cutting') return 'bg-(--home-cut)'
  if (props.contextType === 'welding') return 'bg-(--home-weld)'
  if (props.contextType === 'profile_cutting') return 'bg-(--home-prof)'
  return ''
})
</script>

<template>
  <nav
    v-if="tabs.length"
    aria-label="功能菜单"
    class="admin-subtabs shrink-0 border-b border-border bg-background px-4 lg:px-5 xl:px-6"
  >
    <div class="mx-auto flex w-full max-w-[1920px] items-center justify-between gap-4">
      <div class="flex min-w-0 items-center gap-5 overflow-x-auto">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          data-slot="admin-subtab"
          class="relative shrink-0 whitespace-nowrap py-2.5 text-[13px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          :class="activeKey === tab.key
            ? 'font-semibold text-foreground after:absolute after:inset-x-0 after:bottom-0 after:h-[1.75px] after:rounded-full after:bg-foreground'
            : 'font-normal text-muted-foreground hover:text-foreground'"
          :aria-current="activeKey === tab.key ? 'page' : undefined"
          @click="routerPushByKeyWithMetaQuery(tab.key)"
        >
          {{ tab.label }}
        </button>
      </div>
      <span v-if="contextLabel" class="hidden shrink-0 items-center gap-1.5 text-[11.5px] text-muted-foreground sm:inline-flex">
        <span v-if="dotClass" class="inline-block size-[7px] rounded-full" :class="dotClass" aria-hidden="true" />
        <span>{{ contextLabel }}</span>
      </span>
    </div>
  </nav>
</template>
