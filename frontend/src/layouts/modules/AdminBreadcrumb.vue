<script setup lang="ts">
import { can, session } from '@/state/session'
import { computed } from 'vue'
import { useRoute, useRouter, type RouteLocationRaw } from 'vue-router'
import {
  Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator,
} from '@/components/ui/breadcrumb'
import type { ProductionLine } from '@/types/devices'
import { pdmNavigationKind } from '@/utils/pdmNavigation'
import { lineHome } from '@/utils/productionLines'
import { queryText } from '@/utils/reportRouteState'

const props = defineProps<{ lines: ProductionLine[] }>()
const route = useRoute()
const router = useRouter()
const items = computed(() => {
  const delegated = session.user?.role === 'member'
  const trail: { label: string; to?: RouteLocationRaw }[] = []
  if (!delegated || can('admin-home')) trail.push({ label: '首页', to: { name: 'admin-home' } })
  if (route.name === 'admin-home') return [{ label: '工作台' }]

  const line = route.meta.line && props.lines.find(item => item.id === queryText(route.query.line))
  if (line) {
    const home = router.resolve(lineHome(props.lines, line.id))
    trail.push({
      label: line.name,
      to: home.path === route.path ? undefined : { path: home.path, query: { ...home.query, line: line.id } },
    })
  }
  for (const record of route.matched) {
    if (!record.meta.title) continue
    trail.push({
      label: record.meta.title,
      to: delegated && !record.name ? undefined : { path: record.path, query: line ? { line: line.id } : {} },
    })
  }
  if (route.name === 'pdm-statistics') {
    const scope = route.query.project != null ? '项目' : queryText(route.query.profession)
    if (scope) trail.push({ label: scope }, { label: pdmNavigationKind(route.query.type)?.label ?? '设备资料' })
  }
  return trail
})
</script>

<template>
  <Breadcrumb aria-label="当前位置" class="min-w-0">
    <BreadcrumbList class="flex-nowrap">
      <template v-for="(item, index) in items" :key="index">
        <BreadcrumbSeparator v-if="index" />
        <BreadcrumbItem class="min-w-0" :title="item.label">
          <BreadcrumbPage v-if="index === items.length - 1" class="truncate font-medium">{{ item.label }}</BreadcrumbPage>
          <RouterLink v-else-if="item.to" v-slot="{ href, navigate }" :to="item.to" custom>
            <BreadcrumbLink class="truncate" :href="href" @click="navigate">{{ item.label }}</BreadcrumbLink>
          </RouterLink>
          <span v-else class="truncate">{{ item.label }}</span>
        </BreadcrumbItem>
      </template>
    </BreadcrumbList>
  </Breadcrumb>
</template>
