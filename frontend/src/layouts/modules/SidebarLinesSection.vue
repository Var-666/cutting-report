<script setup lang="ts">
import { Button } from '@/components/ui/button'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Input } from '@/components/ui/input'
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { Check, ChevronRight, Search } from '@lucide/vue'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { SidebarGroupLabel, SidebarMenu, SidebarMenuButton, SidebarMenuItem, useSidebar } from '@/components/ui/sidebar'
import { can } from '@/state/session'
import { useDeviceSelection } from '@/composables/useDeviceSelection'
import { productionGroups } from '@/utils/productionLines'
import type { ProductionLine } from '@/types/devices'

const props = defineProps<{
  lines: ProductionLine[]
  activeKey: string
}>()

const { enterLine } = useDeviceSelection()
const { state, isMobile, setOpenMobile } = useSidebar()
const isCollapsed = computed(() => !isMobile.value && state.value === 'collapsed')

const groups = computed(() => productionGroups(props.lines))
const mode = computed<'flat' | 'grouped' | 'searchable'>(() => {
  if (props.lines.length <= 6) return 'flat'
  if (props.lines.length <= 15) return 'grouped'
  return 'searchable'
})

const activeLineId = computed(() => props.activeKey.startsWith('line:') ? props.activeKey.slice(5) : '')

// 7~15 lines: collapsible craft groups, defaulting to only the active group open.
const openGroups = ref<Record<string, boolean>>({})
watch(
  [groups, activeLineId],
  ([list, currentId]) => {
    const next: Record<string, boolean> = {}
    let matched = false
    for (const group of list) {
      if (currentId && group.items.some(item => item.id === currentId)) {
        next[group.id] = true
        matched = true
      } else {
        next[group.id] = Boolean(openGroups.value[group.id])
      }
    }
    if (!matched && list.length && !Object.values(next).some(Boolean)) {
      next[list[0].id] = true
    }
    openGroups.value = next
  },
  { immediate: true },
)

// >15 lines: pinned top 5 + searchable "全部产线" popover.
const MAX_PINNED = 5
const pinnedLines = computed(() => {
  const active = props.lines.find(line => line.id === activeLineId.value)
  const ordered = [...props.lines].sort((a, b) => Number(b.enabled) - Number(a.enabled))
  const top = ordered.slice(0, MAX_PINNED)
  if (!active || top.some(line => line.id === active.id)) return top
  return [active, ...top.slice(0, MAX_PINNED - 1)]
})

const popoverOpen = ref(false)
const keyword = ref('')
const filterType = ref('all')

const filteredLines = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return props.lines.filter(line => {
    if (filterType.value !== 'all' && line.type !== filterType.value) return false
    if (!q) return true
    return line.name.toLowerCase().includes(q) || line.type_name.toLowerCase().includes(q)
  })
})

async function selectLine(lineId: string) {
  popoverOpen.value = false
  keyword.value = ''
  await enterLine(lineId)
  setOpenMobile(false)
}
</script>

<template>
  <div v-if="lines.length || can('marking-report')" class="space-y-1">
    <SidebarGroupLabel v-if="!isCollapsed" class="h-6 text-muted-foreground">
      {{ mode === 'searchable' ? '常用产线' : '产线' }}
    </SidebarGroupLabel>

    <!-- ≤ 6 lines (or collapsed static rail): flat craft-dot list -->
    <SidebarMenu v-if="mode === 'flat' || isCollapsed">
      <SidebarMenuItem v-for="line in (mode === 'searchable' ? pinnedLines : lines)" :key="line.id">
        <SidebarMenuButton
          :is-active="activeKey === `line:${line.id}`"
          :aria-current="activeKey === `line:${line.id}` ? 'page' : undefined"
          :aria-label="isCollapsed ? line.name : undefined"
          :title="line.name"
          @click="selectLine(line.id)"
        >
          <span class="mx-[4px] inline-block size-[7px] shrink-0 rounded-full production-line-dot" :data-line-type="line.type" :class="{ 'opacity-40': !line.enabled }" aria-hidden="true" />
          <span v-if="!isCollapsed" class="min-w-0 flex-1 truncate">{{ line.name }}</span>
          <span v-if="!line.enabled && !isCollapsed" class="shrink-0 text-[11px] text-muted-foreground/75">未接入</span>
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>

    <!-- 7~15 lines: collapsible craft groups -->
    <div v-else-if="mode === 'grouped'" class="space-y-0.5">
      <Collapsible
        v-for="group in groups"
        :key="group.id"
        v-model:open="openGroups[group.id]"
        class="group/line-grp"
      >
        <CollapsibleTrigger as-child>
          <Button variant="ghost" size="sm"
            type="button"
            data-slot="line-group-trigger"
            class="w-full justify-start px-2 text-left text-xs h-[30px] text-sidebar-foreground"
            :class="group.items.some(item => item.id === activeLineId) && 'text-foreground'"
          >
            <span class="mx-[3px] inline-block size-[7px] shrink-0 rounded-full production-line-dot" :data-line-type="group.id" aria-hidden="true" />
            <span class="min-w-0 flex-1 truncate">{{ group.name }}</span>
            <span class="text-[11px] tabular-nums text-muted-foreground/80">{{ group.items.length }}</span>
            <ChevronRight class="size-3.5 shrink-0 text-muted-foreground/80 transition-transform duration-150 group-data-[state=open]/line-grp:rotate-90" />
          </Button>
        </CollapsibleTrigger>
        <CollapsibleContent class="mt-0.5 ml-[12px] border-l border-sidebar-border pl-2">
          <SidebarMenu>
            <SidebarMenuItem v-for="line in group.items" :key="line.id">
              <SidebarMenuButton
                class="h-[29px]! text-[12.5px]!"
                :is-active="activeKey === `line:${line.id}`"
                :aria-current="activeKey === `line:${line.id}` ? 'page' : undefined"
                :title="line.name"
                @click="selectLine(line.id)"
              >
                <span class="min-w-0 flex-1 truncate">{{ line.name }}</span>
                <span v-if="!line.enabled" class="shrink-0 text-[11px] text-muted-foreground/75">未接入</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </CollapsibleContent>
      </Collapsible>
    </div>

    <!-- > 15 lines: top 5 pinned + searchable popover -->
    <template v-else>
      <SidebarMenu>
        <SidebarMenuItem v-for="line in pinnedLines" :key="line.id">
          <SidebarMenuButton
            :is-active="activeKey === `line:${line.id}`"
            :aria-current="activeKey === `line:${line.id}` ? 'page' : undefined"
            :title="line.name"
            @click="selectLine(line.id)"
          >
            <span class="mx-[4px] inline-block size-[7px] shrink-0 rounded-full production-line-dot" :data-line-type="line.type" :class="{ 'opacity-40': !line.enabled }" aria-hidden="true" />
            <span class="min-w-0 flex-1 truncate">{{ line.name }}</span>
            <span v-if="!line.enabled" class="shrink-0 text-[11px] text-muted-foreground/75">未接入</span>
          </SidebarMenuButton>
        </SidebarMenuItem>
      </SidebarMenu>
    </template>

    <Popover v-if="mode === 'searchable'" v-model:open="popoverOpen">
      <PopoverTrigger as-child>
        <Button variant="outline" size="sm"
          type="button"
          data-slot="all-lines-trigger"
          class="w-full justify-start px-2 text-left text-xs mt-1.5 border-dashed border-sidebar-border text-sidebar-foreground"
          :class="isCollapsed && 'mx-auto w-9 justify-center px-0'"
          :aria-label="isCollapsed ? '全部产线' : undefined"
          title="全部产线"
        >
          <Search class="size-3.5 shrink-0 text-muted-foreground" />
          <template v-if="!isCollapsed">
            <span class="truncate">全部产线</span>
            <span class="ml-auto text-[11px] tabular-nums text-muted-foreground/80">{{ lines.length }}</span>
          </template>
        </Button>
      </PopoverTrigger>
      <PopoverContent side="right" align="start" :side-offset="10" class="w-72 overflow-hidden p-0" aria-label="全部产线">
        <div class="space-y-2 border-b border-border p-2.5">
          <Input
            v-model="keyword"
            type="search"
            placeholder="搜索产线名称…"
            aria-label="搜索产线名称"
            class="h-8 bg-background px-2.5"
          />
          <ToggleGroup type="single" :model-value="filterType" size="sm" :spacing="1" class="flex-wrap" aria-label="按产线分组筛选">
            <ToggleGroupItem value="all" data-slot="line-filter-chip" @click="filterType = 'all'">全部 {{ lines.length }}</ToggleGroupItem>
            <ToggleGroupItem :value="group.id" data-slot="line-filter-chip" v-for="group in groups" :key="group.id" @click="filterType = group.id">{{ group.name }} {{ group.items.length }}</ToggleGroupItem>
          </ToggleGroup>
        </div>
        <div class="max-h-72 overflow-y-auto p-1.5">
          <Button variant="ghost" size="sm"
            v-for="line in filteredLines"
            :key="line.id"
            type="button"
            data-slot="all-lines-item"
            class="w-full justify-start px-2 text-left text-xs"
            :class="activeKey === `line:${line.id}` ? 'bg-muted font-semibold text-foreground' : 'text-foreground/80'"
            @click="selectLine(line.id)"
          >
            <span class="inline-block size-[7px] shrink-0 rounded-full production-line-dot" :data-line-type="line.type" :class="{ 'opacity-40': !line.enabled }" aria-hidden="true" />
            <span class="min-w-0 flex-1 truncate">{{ line.name }}</span>
            <span v-if="!line.enabled" class="text-[11px] text-muted-foreground">未接入</span>
            <Check v-else-if="activeKey === `line:${line.id}`" class="size-3.5 shrink-0 text-foreground" />
          </Button>
          <p v-if="!filteredLines.length" class="py-6 text-center text-xs text-muted-foreground">未找到匹配产线</p>
        </div>
      </PopoverContent>
    </Popover>

    <SidebarMenu v-if="can('marking-report')">
      <SidebarMenuItem>
        <SidebarMenuButton as-child :is-active="activeKey === 'marking-report'" title="拼板流水线">
          <RouterLink :to="{ name: 'marking-report' }" aria-label="拼板流水线" @click="setOpenMobile(false)">
            <span class="mx-[4px] inline-block size-[7px] shrink-0 rounded-full production-line-dot" data-line-type="marking" aria-hidden="true" />
            <span v-if="!isCollapsed" class="min-w-0 flex-1 truncate">拼板流水线</span>
          </RouterLink>
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>
  </div>
</template>
