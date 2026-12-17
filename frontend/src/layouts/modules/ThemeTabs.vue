<script setup lang="ts">
import { reportAsyncError } from '../../api/browserObservations.ts'

import { routeLineType, selectedLineType } from '../../utils/productionLines.ts'
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PageTab } from '../../vendor/soybean-admin/materials'
import { useThemeStore } from '../../store/modules/theme'
import { localStg } from '../../utils/storage'
import AppIcon from '@/components/common/AppIcon.vue'
import { getTabIdByRoute } from '../../utils/themeTabs.ts'
import { deviceSelection } from '../../state/devices.ts'

const theme = useThemeStore()
const route = useRoute()
const router = useRouter()
const root = ref<HTMLElement | null>(null)
const focusedTab = ref('')
let closing = false
const cached = localStg.get('tabs')
const paths = ref<string[]>(theme.tab.cache && Array.isArray(cached) ? cached.filter(path => typeof path === 'string' && path.startsWith('/admin/')) : [])
const idByPath = (path: string) => getTabIdByRoute(router.resolve(path))
const activeId = computed(() => getTabIdByRoute(route))
const homePath = computed(() => '/admin/home')
const tabs = computed(() => [...new Map([...new Set([homePath.value, ...paths.value])].flatMap(path => {
  const resolved = router.resolve(path)
  const lineType = routeLineType(resolved)
  const id = idByPath(path)
  if (lineType && lineType !== selectedLineType(deviceSelection.items, deviceSelection.id)) return []
    return resolved.matched.some(record => record.meta.role === 'admin') && !resolved.matched.some(record => record.redirect) && resolved.meta.title
    ? [[id, { id, path: id === homePath.value ? homePath.value : path, label: resolved.meta.title, icon: resolved.meta.icon }]] : []
})).values()])
watch(() => route.fullPath, async path => {
  const id = idByPath(path)
  if (id !== homePath.value) {
    const index = paths.value.findIndex(item => idByPath(item) === id)
    if (index < 0) paths.value.push(path)
    else paths.value[index] = path
  }
  await nextTick()
  root.value?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}, { immediate: true })
watch([paths, () => theme.tab.cache], () => {
  if (theme.tab.cache) localStg.set('tabs', paths.value)
  else localStg.remove('tabs')
}, { deep: true, immediate: true })
function tabElement(id: string) {
  return Array.from(root.value?.querySelectorAll<HTMLElement>('[data-tab-id]') ?? []).find(tab => tab.dataset.tabId === id)
}
function focusTab(id: string) {
  tabElement(id)?.focus()
}
function clearTabFocus(event: FocusEvent) {
  if (!(event.relatedTarget instanceof Node) || !root.value?.contains(event.relatedTarget)) focusedTab.value = ''
}
async function close(id: string) {
  if (closing || id === homePath.value) return
  const index = tabs.value.findIndex(tab => tab.id === id)
  if (index < 0) return
  const fallback = tabs.value.at(index - 1) ?? tabs.value.at(index + 1)
  const restoreFocus = tabElement(id) === document.activeElement
  closing = true
  try {
    if (activeId.value === id && await router.push(fallback?.path || homePath.value)) {
      if (restoreFocus) focusTab(id)
      return
    }
    paths.value = paths.value.filter(item => idByPath(item) !== id)
    await nextTick()
    if (restoreFocus) focusTab(fallback?.id ?? activeId.value)
  } finally { closing = false }
}
function handleTabKey(event: KeyboardEvent, id: string, path: string) {
  if (event.key === 'Delete') close(id).catch(reportAsyncError)
  else if (event.key === 'Enter' || event.key === ' ') router.push(path).catch(reportAsyncError)
  else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    const index = tabs.value.findIndex(tab => tab.id === id)
    const next = index + (event.key === 'ArrowLeft' ? -1 : 1)
    focusTab(tabs.value[(next + tabs.value.length) % tabs.value.length].id)
  } else return
  event.preventDefault()
}
function middleClick(event: MouseEvent, id: string) {
  if (event.button !== 1 || !theme.tab.closeTabByMiddleClick) return
  event.preventDefault()
  close(id).catch(reportAsyncError)
}
function scrollTabs(event: WheelEvent) {
  const element = event.currentTarget as HTMLElement
  const delta = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY
  const previous = element.scrollLeft
  element.scrollLeft += delta
  if (element.scrollLeft !== previous) event.preventDefault()
}
</script>
<template>
  <DarkModeContainer class="h-full min-w-0 flex-y-center px-panel shadow-tab">
    <div ref="root" class="theme-tabs h-full min-w-0 flex flex-1 overflow-x-auto" :class="theme.tab.mode === 'button' ? 'items-center gap-inset' : 'items-end'" role="tablist" aria-label="已打开页面" @wheel="scrollTabs" @focusout="clearTabFocus">
      <PageTab v-for="tab in tabs" :key="tab.id" class="flex-shrink-0" :mode="theme.tab.mode" :dark-mode="theme.darkMode"
        :active="tab.id === activeId" :active-color="theme.themeColor" :closable="tab.id !== homePath"
        :data-active="tab.id === activeId" :data-tab-id="tab.id" role="tab" :aria-selected="tab.id === activeId"
        :tabindex="tab.id === (focusedTab || activeId) ? 0 : -1" @focus="focusedTab = tab.id" @click="router.push(tab.path)"
        @keydown="handleTabKey($event, tab.id, tab.path)" @mousedown="middleClick($event, tab.id)" @close="close(tab.id)">
        <template #prefix><AppIcon :name="tab.icon || ''" :size="16" tone="current" /></template>
        <span class="max-w-240px ellipsis-text">{{ tab.label }}</span>
      </PageTab>
    </div>
  </DarkModeContainer>
</template>

<style scoped>
.theme-tabs { scrollbar-width:none; }
.theme-tabs::-webkit-scrollbar { display:none; }
.theme-tabs [role="tab"]:focus-visible { outline:var(--focus-ring-width) solid var(--text-color-1); outline-offset:calc(-1 * var(--focus-ring-offset)); }
</style>
