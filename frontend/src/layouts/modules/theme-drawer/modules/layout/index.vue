<script setup lang="ts">
import { useThemeStore } from '@/store/modules/theme';
import ContentSettings from './modules/content-settings.vue';
import HeaderSettings from './modules/header-settings.vue';
import LayoutMode from './modules/layout-mode.vue';
import SiderSettings from './modules/sider-settings.vue';
import TabSettings from './modules/tab-settings.vue';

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
