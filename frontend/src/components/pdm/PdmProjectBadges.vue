<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { X } from '@lucide/vue'
import { useResizeObserver, useTimeoutFn } from '@vueuse/core'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import type { PdmOption } from '@/utils/pdmFilters'

const props = defineProps<{ projects: PdmOption[]; readonly?: boolean }>()
defineEmits<{ remove: [id: string] }>()
const row = ref<HTMLElement>()
const visible = ref(props.projects.length)
const overflow = computed(() => props.projects.slice(visible.value))

const moreOpen = ref(false)
let openedByHover = false
function enterTrigger(event: PointerEvent) {
  if (event.pointerType !== 'mouse') return
  keepOpen()
  if (!moreOpen.value) {
    openedByHover = true
    moreOpen.value = true
  }
}
function leaveHover() {
  if (openedByHover) closeSoon()
}
function focusOverflow(event: Event) {
  if (openedByHover) event.preventDefault()
}
function restoreFocus(event: Event) {
  if (openedByHover) event.preventDefault()
  openedByHover = false
}
const { start: closeSoon, stop: keepOpen } = useTimeoutFn(() => { moreOpen.value = false }, 180, { immediate: false })
watch(overflow, items => { if (!items.length) moreOpen.value = false })

function fitProjects() {
  const list = row.value
  if (!list?.clientWidth) {
    visible.value = props.projects.length
    return
  }
  const gap = parseFloat(getComputedStyle(list).columnGap) || 0
  const available = list.clientWidth
  const reserved = (list.querySelector<HTMLElement>('[data-overflow-trigger]')?.offsetWidth ?? 0) + gap
  let used = 0
  let fit = 0
  for (const [index, item] of list.querySelectorAll('li').entries()) {
    used += item.offsetWidth + (index ? gap : 0)
    if (used > available) break
    if (used + reserved <= available || index === props.projects.length - 1) fit = index + 1
  }
  visible.value = fit
}
onMounted(fitProjects)
watch(() => props.projects, fitProjects, { flush: 'post' })
useResizeObserver(row, fitProjects)
</script>

<template>
  <div ref="row" data-pdm-project-badges class="relative flex min-w-0 flex-1 items-center gap-1.5 overflow-clip py-1">
    <ul :aria-label="readonly ? '已选项目' : '对比项目'" class="contents">
      <Badge v-for="(project, index) in projects" :key="project.value" as="li" variant="secondary"
        class="max-w-56 gap-1 rounded-md font-normal" :class="{ 'pr-0.5': !readonly, 'invisible absolute left-0': index >= visible }">
        <span class="truncate" :title="project.label">{{ project.label }}</span>
        <Button v-if="!readonly" variant="ghost" size="icon-xs" :aria-label="'移除项目 ' + project.label"
          class="size-5 rounded-sm hover:bg-primary/15 hover:text-current focus-visible:ring-inset"
          @click="$emit('remove', project.value)">
          <X class="size-3.5" />
        </Button>
      </Badge>
    </ul>
    <Popover v-model:open="moreOpen">
      <PopoverTrigger as-child>
        <Button variant="ghost" size="sm" data-overflow-trigger type="button" class="h-7 bg-muted px-2 text-xs tabular-nums focus-visible:ring-inset"
          :class="{ 'invisible absolute left-0': !overflow.length }" :aria-label="'另有 ' + overflow.length + ' 个项目'"
          :style="{ width: 'calc(' + (String(projects.length).length + 1) + 'ch + 1.25rem)' }"
          @pointerenter="enterTrigger" @pointerleave="leaveHover">
          +{{ overflow.length }}
        </Button>
      </PopoverTrigger>
      <PopoverContent data-pdm-project-badges align="end" :collision-padding="12"
        class="w-72 p-1" @open-auto-focus="focusOverflow" @close-auto-focus="restoreFocus"
        @pointerenter="keepOpen()" @pointerleave="leaveHover" @focusin="keepOpen(); openedByHover = false">
        <ul class="max-h-60 overflow-y-auto">
          <li v-for="project in overflow" :key="project.value"
            class="flex items-center justify-between gap-2 rounded-md py-1 pr-1 pl-2 text-sm hover:bg-muted">
            <span class="min-w-0 break-words">{{ project.label }}</span>
            <Button v-if="!readonly" variant="ghost" size="icon-xs" :aria-label="'移除项目 ' + project.label"
              class="text-muted-foreground hover:text-foreground"
              @click="moreOpen = false; $emit('remove', project.value)">
              <X class="size-3.5" />
            </Button>
          </li>
        </ul>
      </PopoverContent>
    </Popover>
  </div>
</template>
