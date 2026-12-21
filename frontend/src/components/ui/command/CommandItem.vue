<script setup lang="ts">
import type { ListboxItemEmits, ListboxItemProps } from "reka-ui"
import type { HTMLAttributes } from "vue"
import { reactiveOmit } from "@vueuse/core"
import { cn } from "@/lib/utils"
import { ListboxItem, useForwardPropsEmits, useId } from "reka-ui"
import { computed, watchEffect } from "vue"
import { useCommand, useCommandGroup } from "."

const props = defineProps<ListboxItemProps & { textValue: string; class?: HTMLAttributes["class"] }>()
const emits = defineEmits<ListboxItemEmits>()

const delegatedProps = reactiveOmit(props, "class", "textValue")

const forwarded = useForwardPropsEmits(delegatedProps, emits)

const id = useId()
const { filterState, matches, visibleItems } = useCommand()
const group = useCommandGroup()
const isRender = computed(() => matches(props.textValue))

watchEffect((onCleanup) => {
  if (!isRender.value)
    return
  visibleItems.set(id, group.id)
  onCleanup(() => visibleItems.delete(id))
})
</script>

<template>
  <ListboxItem
    v-if="isRender"
    v-bind="forwarded"
    :id="id"
    data-slot="command-item"
    :class="cn(`data-[highlighted]:bg-accent data-[highlighted]:text-accent-foreground [&_svg:not([class*='text-'])]:text-muted-foreground relative flex cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-hidden select-none data-[disabled]:pointer-events-none data-[disabled]:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4`, props.class)"
    @select="() => {
      filterState.search = ''
    }"
  >
    <slot />
  </ListboxItem>
</template>
