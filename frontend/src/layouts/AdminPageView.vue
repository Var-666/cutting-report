<script setup lang="ts">
import { computed } from 'vue'
import { RouterView, useRoute } from 'vue-router'

defineProps<{ ready: boolean; deviceId: string; devicePage: boolean; transitionName: string }>()
const route = useRoute()
const isReport = computed(() => route.matched[1]?.path === '/admin/reports'
  || route.name === 'profile-cutting-report' || route.name === 'welding-report')
</script>

<template>
  <RouterView v-if="ready" v-slot="{ Component }">
    <div class="min-w-0">
      <KeepAlive :key="deviceId" :max="1">
        <component v-if="isReport" :is="Component" />
      </KeepAlive>
      <Transition :name="isReport ? '' : transitionName" mode="out-in">
        <div v-if="!isReport" :key="`${route.matched[1]?.path}:${devicePage ? deviceId : ''}`" class="min-w-0"><component :is="Component" /></div>
      </Transition>
    </div>
  </RouterView>
</template>
