<script setup lang="ts">
import GlobalSettings from './modules/global-settings.vue';
import WatermarkSettings from './modules/watermark-settings.vue';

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
