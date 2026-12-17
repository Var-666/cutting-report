<script setup lang="ts">
import GlobalSettings from './modules/GlobalSettings.vue';
import WatermarkSettings from './modules/WatermarkSettings.vue';

defineOptions({
  name: 'GeneralSettings'
});
</script>

<template>
  <div class="flex-col-stretch gap-panel">
    <GlobalSettings />
    <WatermarkSettings />
  </div>
</template>

<style scoped></style>
