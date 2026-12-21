<script setup lang="ts">
import { Button } from '@/components/ui/button'
import { RouterLink } from 'vue-router'
import AppIcon from '@/components/common/AppIcon.vue'

defineProps({
  headingId: { type: String, default: '' },
  title: { type: String, required: true },
  icon: { type: String, required: true },
  to: { type: String, default: '' },
  action: { type: String, default: '' },
})
</script>

<template>
  <header class="flex items-center justify-between gap-3">
    <h2 :id="headingId" class="m-0 min-w-0 flex items-center gap-2 text-[length:var(--font-section-title)] font-semibold">
      <AppIcon :name="icon" :size="18" tone="current" class="text-primary" /><span>{{ title }}</span>
    </h2>
    <RouterLink v-if="to" v-slot="{ href, navigate }" :to="to" custom>
      <Button variant="link" as="a" :href="href" class="shrink-0 transition-colors" @click="navigate">{{ action }}<AppIcon name="chevron-right" :size="14" tone="current" /></Button>
    </RouterLink>
  </header>
</template>
