<script setup lang="ts">
import { computed } from 'vue'
import { Button } from '@/components/ui/button'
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
</script>

<template>
  <nav
    v-if="tabs.length"
    aria-label="功能菜单"
    class="admin-subtabs admin-gutter shrink-0 border-b border-border bg-background"
  >
    <div class="admin-content flex items-center justify-between gap-4">
      <div class="flex min-w-0 items-center gap-5 overflow-x-auto">
        <Button variant="ghost"
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          data-slot="admin-subtab"
          class="relative h-auto rounded-none px-0 py-2.5 text-[13px] hover:bg-transparent hover:text-foreground focus-visible:ring-2 focus-visible:ring-inset dark:hover:bg-transparent"
          :class="activeKey === tab.key
            ? 'font-semibold text-foreground after:absolute after:inset-x-0 after:bottom-0 after:h-[1.75px] after:rounded-full after:bg-foreground'
            : 'font-normal text-muted-foreground'"
          :aria-current="activeKey === tab.key ? 'page' : undefined"
          @click="routerPushByKeyWithMetaQuery(tab.key)"
        >
          {{ tab.label }}
        </Button>
      </div>
      <span v-if="contextLabel" class="hidden max-w-1/3 shrink-0 items-center gap-1.5 text-xs text-muted-foreground sm:inline-flex">
        <span v-if="contextType" class="production-line-dot inline-block shrink-0 size-[7px] rounded-full" :data-line-type="contextType" aria-hidden="true" />
        <span class="truncate" :title="contextLabel">{{ contextLabel }}</span>
      </span>
    </div>
  </nav>
</template>
