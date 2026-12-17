<script setup lang="ts">
import { computed } from 'vue';
import type { Component } from 'vue';
import { useAppStore } from '@/store/modules/app';
import { useThemeStore } from '@/store/modules/theme';
import HorizontalMenu from './modules/HorizontalMenu.vue';
import TopHybridHeaderFirst from './modules/TopHybridHeaderFirst.vue';
import TopHybridSidebarFirst from './modules/TopHybridSidebarFirst.vue';
import VerticalHybridHeaderFirst from './modules/VerticalHybridHeaderFirst.vue';
import VerticalMenu from './modules/VerticalMenu.vue';
import VerticalMixMenu from './modules/VerticalMixMenu.vue';

defineOptions({
  name: 'GlobalMenu'
});

const appStore = useAppStore();
const themeStore = useThemeStore();

const activeMenu = computed(() => {
  if (appStore.isMobile) return VerticalMenu;

  const menuMap: Record<UnionKey.ThemeLayoutMode, Component> = {
    vertical: VerticalMenu,
    'vertical-mix': VerticalMixMenu,
    'vertical-hybrid-header-first': VerticalHybridHeaderFirst,
    horizontal: HorizontalMenu,
    'top-hybrid-sidebar-first': TopHybridSidebarFirst,
    'top-hybrid-header-first': TopHybridHeaderFirst
  };

  return menuMap[themeStore.layout.mode];
});

const reRenderVertical = computed(() => themeStore.layout.mode === 'vertical' && appStore.isMobile);
</script>

<template>
  <component :is="activeMenu" :key="reRenderVertical" />
</template>

<style scoped></style>
