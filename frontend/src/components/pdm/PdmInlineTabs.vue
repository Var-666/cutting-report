<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { pdmDocumentKinds } from '@/utils/pdmFilters'
import { pdmNavigationKind } from '@/utils/pdmNavigation'

const props = defineProps<{
  professions: string[]
  loading: boolean
  error: string
}>()

const route = useRoute()
const activeTab = computed<'overview' | 'profession' | 'project'>(() => {
  if (route.query.profession != null) return 'profession'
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

function kindTo(label: string) {
  if (activeTab.value === 'profession') {
    return { name: 'pdm-statistics', query: { profession: activeProfession.value, type: label } }
  }
  return { name: 'pdm-statistics', query: { project: route.query.project ?? '', type: label } }
}
</script>

<template>
  <div
    v-if="activeTab !== 'overview' && !error"
    class="mb-4 flex flex-wrap items-center justify-between gap-3"
  >
    <div v-if="activeTab === 'profession'" class="flex flex-wrap items-center gap-1.5" role="group" aria-label="选择专业">
      <RouterLink
        v-for="name in professions"
        :key="name"
        :to="{ name: 'pdm-statistics', query: { profession: name, type: activeKindLabel } }"
        class="inline-flex h-[30px] items-center whitespace-nowrap rounded-full border px-3 text-[12.5px] transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        :class="activeProfession === name
          ? 'border-foreground bg-foreground font-semibold text-background'
          : 'border-border bg-card font-normal text-muted-foreground hover:border-foreground/25 hover:text-foreground'"
        :aria-current="activeProfession === name ? 'page' : undefined"
      >
        {{ name }}
      </RouterLink>
      <span v-if="!loading && !professions.length" class="text-xs text-muted-foreground">暂无专业</span>
    </div>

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
</template>
