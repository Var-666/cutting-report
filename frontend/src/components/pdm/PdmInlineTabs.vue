<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Check, ChevronDown } from '@lucide/vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { pdmDocumentKinds } from '@/utils/pdmFilters'
import { pdmNavigationKind } from '@/utils/pdmNavigation'

const props = defineProps<{
  professions: string[]
  loading: boolean
  error: string
}>()

const route = useRoute()
const profDropOpen = ref(false)
const profKeyword = ref('')

const activeTab = computed<'overview' | 'profession' | 'project'>(() => {
  if (typeof route.query.profession === 'string' && route.query.profession) return 'profession'
  if (route.query.project != null) return 'project'
  return 'overview'
})

const activeKind = computed(() => pdmNavigationKind(route.query.type)?.value ?? 'equipment')
const activeKindLabel = computed(() => pdmDocumentKinds.find(kind => kind.value === activeKind.value)?.label ?? '设备资料')
const activeProfession = computed(() =>
  typeof route.query.profession === 'string' && route.query.profession
    ? route.query.profession
    : (props.professions[0] ?? ''),
)

const filteredProfessions = computed(() => {
  const q = profKeyword.value.trim().toLowerCase()
  return q ? props.professions.filter(name => name.toLowerCase().includes(q)) : props.professions
})

const useDropdown = computed(() => props.professions.length > 6)
const professionDisabled = computed(() => activeTab.value !== 'profession' && !activeProfession.value)
const professionDisabledReason = computed(() => {
  if (props.error) return '资料目录不可用，请先检查 PDM 数据源'
  if (props.loading) return '正在加载资料目录'
  return '暂无可用专业'
})

function kindTo(label: string) {
  if (activeTab.value === 'profession') {
    return { name: 'pdm-statistics', query: { profession: activeProfession.value, type: label } }
  }
  return { name: 'pdm-statistics', query: { project: route.query.project ?? '', type: label } }
}

function tabTo(tab: 'overview' | 'profession' | 'project') {
  if (tab === 'overview') return { name: 'pdm-statistics' }
  if (tab === 'profession') {
    const target = activeProfession.value
    return target
      ? { name: 'pdm-statistics', query: { profession: target, type: activeKindLabel.value } }
      : { name: 'pdm-statistics' }
  }
  return { name: 'pdm-statistics', query: { project: route.query.project ?? '', type: activeKindLabel.value } }
}
</script>

<template>
  <div class="-mx-4 -mt-4 mb-5 space-y-3 lg:-mx-5 lg:-mt-5 xl:-mx-6">
    <div class="sticky -top-4 z-20 flex items-center justify-between gap-4 border-b border-border bg-background px-4 lg:-top-5 lg:px-5 xl:px-6">
      <nav aria-label="CSS资料统计导航" class="flex min-w-0 items-center gap-5 overflow-x-auto">
        <RouterLink
          :to="tabTo('overview')"
          class="relative shrink-0 whitespace-nowrap py-2.5 text-[13px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          :class="activeTab === 'overview'
            ? 'font-semibold text-foreground after:absolute after:inset-x-0 after:bottom-0 after:h-[1.75px] after:rounded-full after:bg-foreground'
            : 'font-normal text-muted-foreground hover:text-foreground'"
          :aria-current="activeTab === 'overview' ? 'page' : undefined"
        >
          总览
        </RouterLink>
        <span
          v-if="professionDisabled"
          role="link"
          aria-disabled="true"
          :title="professionDisabledReason"
          class="relative shrink-0 cursor-not-allowed whitespace-nowrap py-2.5 text-[13px] font-normal text-muted-foreground/50 select-none"
        >
          按专业
        </span>
        <RouterLink
          v-else
          :to="tabTo('profession')"
          class="relative shrink-0 whitespace-nowrap py-2.5 text-[13px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          :class="activeTab === 'profession'
            ? 'font-semibold text-foreground after:absolute after:inset-x-0 after:bottom-0 after:h-[1.75px] after:rounded-full after:bg-foreground'
            : 'font-normal text-muted-foreground hover:text-foreground'"
          :aria-current="activeTab === 'profession' ? 'page' : undefined"
        >
          按专业
        </RouterLink>
        <RouterLink
          :to="tabTo('project')"
          class="relative shrink-0 whitespace-nowrap py-2.5 text-[13px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          :class="activeTab === 'project'
            ? 'font-semibold text-foreground after:absolute after:inset-x-0 after:bottom-0 after:h-[1.75px] after:rounded-full after:bg-foreground'
            : 'font-normal text-muted-foreground hover:text-foreground'"
          :aria-current="activeTab === 'project' ? 'page' : undefined"
        >
          按项目
        </RouterLink>
      </nav>
      <span v-if="loading && !error" role="status" class="text-xs text-muted-foreground">加载资料目录…</span>
      <span v-else class="hidden shrink-0 text-[11.5px] text-muted-foreground sm:inline">CSS 资料统计</span>
    </div>

    <div
      v-if="activeTab !== 'overview' && !error"
      class="flex flex-wrap items-center justify-between gap-3 px-4 lg:px-5 xl:px-6"
    >
      <!-- Profession picker: pill strip ≤6, searchable dropdown >6 -->
      <template v-if="activeTab === 'profession'">
        <div v-if="!useDropdown" class="flex flex-wrap items-center gap-1.5" role="group" aria-label="选择专业">
          <RouterLink
            v-for="name in professions"
            :key="name"
            :to="{ name: 'pdm-statistics', query: { profession: name, type: activeKindLabel } }"
            class="inline-flex h-[30px] items-center rounded-full border px-3 text-[12.5px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            :class="activeProfession === name
              ? 'border-foreground bg-foreground font-semibold text-background'
              : 'border-border bg-card font-normal text-muted-foreground hover:border-foreground/25 hover:text-foreground'"
            :aria-current="activeProfession === name ? 'page' : undefined"
          >
            {{ name }}
          </RouterLink>
          <span v-if="!loading && !professions.length" class="text-xs text-muted-foreground">暂无专业</span>
        </div>

        <div v-else class="flex items-center gap-2.5">
          <Popover v-model:open="profDropOpen">
            <PopoverTrigger as-child>
              <button
                type="button"
                data-slot="pdm-profession-trigger"
                class="inline-flex h-8 items-center gap-2 rounded-[8px] border border-border bg-card px-3 text-[12.5px] text-foreground transition-colors hover:border-foreground/25 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                aria-label="选择专业"
              >
                <span class="text-muted-foreground">专业：</span>
                <span class="font-semibold">{{ activeProfession || '未选择' }}</span>
                <ChevronDown class="size-3.5 text-muted-foreground" />
              </button>
            </PopoverTrigger>
            <PopoverContent align="start" class="w-60 overflow-hidden p-0" aria-label="专业列表">
              <div class="border-b border-border p-2">
                <input
                  v-model="profKeyword"
                  type="search"
                  placeholder="搜索专业…"
                  aria-label="搜索专业"
                  class="h-8 w-full rounded-[6px] border border-input bg-background px-2.5 text-[12.5px] text-foreground outline-none placeholder:text-muted-foreground focus:border-foreground/35"
                />
              </div>
              <div class="max-h-64 overflow-y-auto p-1">
                <RouterLink
                  v-for="name in filteredProfessions"
                  :key="name"
                  :to="{ name: 'pdm-statistics', query: { profession: name, type: activeKindLabel } }"
                  class="flex h-8 items-center gap-2 rounded-[6px] px-2 text-[12.5px] transition-colors hover:bg-muted/70"
                  :class="activeProfession === name ? 'bg-muted font-semibold text-foreground' : 'text-foreground/80'"
                  :aria-current="activeProfession === name ? 'page' : undefined"
                  @click="profDropOpen = false; profKeyword = ''"
                >
                  <span class="min-w-0 flex-1 truncate">{{ name }}</span>
                  <Check v-if="activeProfession === name" class="size-3.5 shrink-0 text-foreground" />
                </RouterLink>
                <p v-if="!filteredProfessions.length" class="py-4 text-center text-xs text-muted-foreground">无匹配专业</p>
              </div>
            </PopoverContent>
          </Popover>
          <span class="text-xs tabular-nums text-muted-foreground">共 {{ professions.length }} 个专业</span>
        </div>
      </template>

      <span v-else class="text-xs text-muted-foreground">
        按项目查看与对比，可在下方调整已选项目
      </span>

      <!-- Neutral segmented switch: 设备资料 | 详设图纸 -->
      <nav
        :aria-label="`${activeTab === 'profession' ? activeProfession : '项目'}资料类型`"
        class="inline-flex shrink-0 items-center gap-0.5 rounded-[8px] bg-muted p-[3px]"
      >
        <RouterLink
          v-for="kind in pdmDocumentKinds"
          :key="kind.value"
          :to="kindTo(kind.label)"
          class="inline-flex h-[26px] items-center rounded-[6px] px-3 text-[12px] whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          :class="activeKind === kind.value
            ? 'bg-card font-semibold text-foreground shadow-xs'
            : 'font-medium text-muted-foreground hover:text-foreground'"
          :aria-current="activeKind === kind.value ? 'page' : undefined"
        >
          {{ kind.label }}
        </RouterLink>
      </nav>
    </div>
  </div>
</template>
