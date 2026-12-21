<script setup lang="ts">
import { FieldLabel } from '@/components/ui/field'
import { Button } from '@/components/ui/button'
import { computed } from 'vue'
import AppSelect from './AppSelect.vue'
import AppIcon from './AppIcon.vue'
import { useDeviceSelection } from '@/composables/useDeviceSelection.ts'
import { productionGroups } from '@/utils/productionLines.ts'

const { deviceSelection, switching, switchDevice, loadDevices } = useDeviceSelection()
const groups = computed(() => productionGroups(deviceSelection.items))
</script>

<template>
  <section class="device-switcher" aria-label="当前设备">
    <FieldLabel v-if="deviceSelection.ready" class="device-switcher__field">
      <AppIcon class="device-switcher__icon" name="factory" :size="16" tone="current" />
      <AppSelect :model-value="deviceSelection.id" aria-label="按设备类型选择产线或设备" :disabled="switching" @update:model-value="switchDevice">
        <optgroup v-for="group in groups" :key="group.id" :label="group.name"><option v-for="item in group.items" :key="item.id" :value="item.id">{{ item.name }}</option></optgroup>
      </AppSelect>
    </FieldLabel>
    <span v-else-if="deviceSelection.loading" class="device-switcher__loading" role="status"><AppIcon name="factory" :size="16" tone="current" />正在读取设备…</span>
    <div v-else-if="deviceSelection.error" class="device-switcher__error" role="alert" :title="deviceSelection.error">
      <span>设备读取失败</span><Button variant="outline" type="button" @click="loadDevices()">重试</Button>
    </div>
  </section>
</template>

<style scoped>
.device-switcher{display:flex;align-items:center;width:min(100%,14rem);min-width:0;color:rgb(var(--primary-color));font-size:var(--font-body)}
.device-switcher__field{display:flex;align-items:center;gap:var(--space-2);width:100%;margin:0}
.device-switcher__field>.app-select{flex:1;min-width:0}
.device-switcher__icon{flex:0 0 auto}
.device-switcher__loading,.device-switcher__error{display:flex;align-items:center;gap:var(--space-2);min-height:var(--control-height-sm);font-size:var(--font-auxiliary)}
.device-switcher__loading{color:var(--text-color-3)}.device-switcher__error{color:rgb(var(--warning-color))}.device-switcher__error button{min-height:var(--feedback-action-size);padding:0 var(--space-2);font-size:var(--font-control)}
@media(max-width:600px){.device-switcher{width:176px}}
</style>
