<script setup lang="ts">
import type { SelectContentEmits, SelectContentProps } from "reka-ui"
import type { HTMLAttributes } from "vue"
import { ref } from "vue"
import { ChevronDown, ChevronUp } from "@lucide/vue"
import { reactiveOmit, useResizeObserver } from "@vueuse/core"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import {
  SelectContent,
  SelectPortal,
  SelectViewport,
  useForwardPropsEmits,
} from "reka-ui"
import { SelectScrollDownButton, SelectScrollUpButton } from "."

defineOptions({
  inheritAttrs: false,
})

const props = withDefaults(
  defineProps<SelectContentProps & { class?: HTMLAttributes["class"], scrollOnClick?: boolean }>(),
  {
    position: "popper",
  },
)
const emits = defineEmits<SelectContentEmits>()

const delegatedProps = reactiveOmit(props, "class", "scrollOnClick")

const forwarded = useForwardPropsEmits(delegatedProps, emits)
const viewport = ref<InstanceType<typeof SelectViewport>>()
const atTop = ref(true)
const atBottom = ref(false)
const arrowClass = "w-full rounded-none text-muted-foreground disabled:opacity-30"
let scrollTarget: number | undefined

function resetScrollTarget() {
  scrollTarget = undefined
}

function updateEdges() {
  const list: HTMLElement | undefined = viewport.value?.$el
  if (!list) return
  atTop.value = list.scrollTop <= 0
  atBottom.value = list.scrollTop + list.clientHeight >= list.scrollHeight - 1
}
if (props.scrollOnClick) useResizeObserver(viewport, () => {
  resetScrollTarget()
  updateEdges()
})

function scrollOneRow(direction: -1 | 1) {
  const list: HTMLElement | undefined = viewport.value?.$el
  const row = list?.querySelector<HTMLElement>('[role="option"]')
  if (!list || !row) return
  // Accumulate rapid clicks even when the previous scroll is still animating.
  const next = (scrollTarget ?? list.scrollTop) + direction * row.offsetHeight
  scrollTarget = Math.max(0, Math.min(next, list.scrollHeight - list.clientHeight))
  list.scrollTo({
    top: scrollTarget,
    behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
  })
}
</script>

<template>
  <SelectPortal>
    <SelectContent
      data-slot="select-content"
      v-bind="{ ...$attrs, ...forwarded }"
      :class="cn(
        'bg-popover text-popover-foreground data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 relative z-50 max-h-(--reka-select-content-available-height) min-w-[8rem] overflow-x-hidden overflow-y-auto rounded-md border shadow-md',
        position === 'popper'
          && 'data-[side=bottom]:translate-y-1 data-[side=left]:-translate-x-1 data-[side=right]:translate-x-1 data-[side=top]:-translate-y-1',
        props.class,
      )
      "
    >
      <Button v-if="scrollOnClick" size="xs" variant="ghost" tabindex="-1" aria-label="向上滚动一项"
        :class="arrowClass" :disabled="atTop" @mousedown.prevent @click="scrollOneRow(-1)">
        <ChevronUp class="size-4" />
      </Button>
      <SelectScrollUpButton v-else />
      <SelectViewport ref="viewport"
        v-on="scrollOnClick ? { scroll: updateEdges, scrollend: resetScrollTarget, wheel: resetScrollTarget, keydown: resetScrollTarget } : {}"
        :class="cn('p-1', position === 'popper' && 'h-(--reka-select-trigger-height) w-full min-w-(--reka-select-trigger-width) scroll-my-1')">
        <slot />
      </SelectViewport>
      <Button v-if="scrollOnClick" size="xs" variant="ghost" tabindex="-1" aria-label="向下滚动一项"
        :class="arrowClass" :disabled="atBottom" @mousedown.prevent @click="scrollOneRow(1)">
        <ChevronDown class="size-4" />
      </Button>
      <SelectScrollDownButton v-else />
    </SelectContent>
  </SelectPortal>
</template>
