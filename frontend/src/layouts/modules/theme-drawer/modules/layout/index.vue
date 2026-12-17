<script setup lang="ts">
import { useThemeStore } from '@/store/modules/theme';
import ContentSettings from './modules/ContentSettings.vue';
import HeaderSettings from './modules/HeaderSettings.vue';
import LayoutMode from './modules/LayoutMode.vue';
import SiderSettings from './modules/SiderSettings.vue';
import TabSettings from './modules/TabSettings.vue';

defineOptions({
  name: 'LayoutSettings'
});

const themeStore = useThemeStore();
</script>

<template>
  <div class="flex-col-stretch gap-panel">
    <LayoutMode />
    <TabSettings />
    <HeaderSettings />
    <!-- The top menu mode does not have a sidebar -->
    <SiderSettings v-if="themeStore.layout.mode !== 'horizontal'" />
    <ContentSettings />
  </div>
</template>

<style scoped></style>
