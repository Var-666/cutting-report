<script setup lang="ts">
import type { ListboxRootEmits, ListboxRootProps } from "reka-ui"
import type { HTMLAttributes } from "vue"
import { reactiveOmit } from "@vueuse/core"
import { cn } from "@/lib/utils"
import { ListboxRoot, useForwardPropsEmits } from "reka-ui"
import { computed, reactive } from "vue"
import { useSearchMatcher } from "@/composables/useSearchMatcher"
import { provideCommandContext } from "."

const props = withDefaults(defineProps<ListboxRootProps & { class?: HTMLAttributes["class"] }>(), {
  modelValue: "",
  highlightOnHover: true,
})

const emits = defineEmits<ListboxRootEmits>()

const delegatedProps = reactiveOmit(props, "class")

const forwarded = useForwardPropsEmits(delegatedProps, emits)

const filterState = reactive({ search: "" })
const matches = useSearchMatcher(() => filterState.search)
const visibleItems = reactive(new Map<string, string | undefined>())
const visibleGroups = computed(() => new Set(visibleItems.values()))

provideCommandContext({
  filterState,
  visibleItems,
  visibleGroups,
  matches,
})
</script>

<template>
  <ListboxRoot
    data-slot="command"
    v-bind="forwarded"
    :class="cn('bg-popover text-popover-foreground flex h-full w-full flex-col overflow-hidden rounded-md', props.class)"
  >
    <slot />
  </ListboxRoot>
</template>
