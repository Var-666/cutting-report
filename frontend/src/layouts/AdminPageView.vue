<script setup lang="ts">
import { computed } from 'vue'
import { RouterView, useRoute } from 'vue-router'

defineProps<{ ready: boolean; deviceId: string; devicePage: boolean; transitionName: string }>()
const route = useRoute()
const cuttingReports = computed(() => route.matched[1]?.path === '/admin/reports')
const weldingReport = computed(() => route.name === 'welding-report')
</script>

<template>
  <RouterView v-if="ready" v-slot="{ Component }">
    <div class="min-w-0">
      <KeepAlive :key="`cutting:${deviceId}`" :max="1">
        <component v-if="cuttingReports" :is="Component" />
      </KeepAlive>
      <KeepAlive :key="`welding:${deviceId}`" :max="1">
        <component v-if="weldingReport" :is="Component" />
      </KeepAlive>
      <Transition :name="cuttingReports || weldingReport ? '' : transitionName" mode="out-in">
        <div v-if="!cuttingReports && !weldingReport" :key="`${route.matched[1]?.path}:${devicePage ? deviceId : ''}`" class="min-w-0"><component :is="Component" /></div>
      </Transition>
    </div>
  </RouterView>
</template>
