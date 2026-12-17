<script setup lang="ts">
import ThemeColor from './modules/ThemeColor.vue';
import ThemeRadius from './modules/ThemeRadius.vue';
import ThemeScheme from './modules/ThemeScheme.vue';

defineOptions({
  name: 'AppearanceSettings'
});
</script>

<template>
  <div class="flex-col-stretch gap-panel">
    <ThemeScheme />
    <ThemeColor />
    <ThemeRadius />
  </div>
</template>

<style scoped></style>
