<script setup lang="ts">
import ThemePreset from './modules/theme-preset.vue';

defineOptions({
  name: 'PresetSettings'
});
</script>

<template>
  <div class="flex-col-stretch gap-panel">
    <ThemePreset />
  </div>
</template>

<style scoped></style>
