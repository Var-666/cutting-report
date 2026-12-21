<script setup lang="ts">
import { Spinner } from '@/components/ui/spinner'
import type { PrimitiveProps } from "reka-ui"
import type { HTMLAttributes } from "vue"
import type { ButtonVariants } from "."
import { cn } from "@/lib/utils"
import { Primitive } from "reka-ui"
import { buttonVariants } from "."

interface Props extends PrimitiveProps {
  loading?: boolean
  disabled?: boolean
  variant?: ButtonVariants["variant"]
  size?: ButtonVariants["size"]
  class?: HTMLAttributes["class"]
}

const props = withDefaults(defineProps<Props>(), {
  as: "button",
})
</script>

<template>
  <Primitive
    data-slot="button"
    :type="as === 'button' && !asChild ? 'button' : undefined"
    :disabled="disabled || loading || undefined"
    :aria-busy="loading || undefined"
    :data-variant="variant"
    :data-size="size"
    :as="as"
    :as-child="asChild"
    :class="cn(buttonVariants({ variant, size }), props.class)"
  >
    <Spinner v-if="loading && !asChild" aria-hidden="true" />
    <slot />
  </Primitive>
</template>
