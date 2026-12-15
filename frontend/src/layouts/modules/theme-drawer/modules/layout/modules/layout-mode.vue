<script setup lang="ts">
import { $t } from '@/locales';
import { useAppStore } from '@/store/modules/app';
import { useThemeStore } from '@/store/modules/theme';
import LayoutModeCard from '../../../components/layout-mode-card.vue';

defineOptions({
  name: 'LayoutMode'
});

const appStore = useAppStore();
const themeStore = useThemeStore();
</script>

<template>
  <NDivider>{{ $t('theme.layout.layoutMode.title') }}</NDivider>
  <LayoutModeCard v-model:mode="themeStore.layout.mode" :disabled="appStore.isMobile">
    <template #vertical>
      <div class="layout-sider h-full !bg-primary"></div>
      <div class="vertical-wrapper">
        <div class="layout-header bg-primary-200"></div>
        <div class="layout-main"></div>
      </div>
    </template>
    <template #vertical-mix>
      <div class="layout-sider layout-sider--rail h-full !bg-primary"></div>
      <div class="layout-sider layout-sider--menu h-full !bg-primary-300"></div>
      <div class="vertical-wrapper">
        <div class="layout-header bg-primary-200"></div>
        <div class="layout-main"></div>
      </div>
    </template>
    <template #vertical-hybrid-header-first>
      <div class="layout-sider layout-sider--rail h-full !bg-primary"></div>
      <div class="layout-sider layout-sider--menu h-full !bg-primary-300"></div>
      <div class="vertical-wrapper">
        <div class="layout-header bg-primary"></div>
        <div class="layout-main"></div>
      </div>
    </template>
    <template #horizontal>
      <div class="layout-header !bg-primary"></div>
      <div class="horizontal-wrapper">
        <div class="layout-main"></div>
      </div>
    </template>
    <template #top-hybrid-sidebar-first>
      <div class="layout-header !bg-primary-300"></div>
      <div class="horizontal-wrapper">
        <div class="layout-sider !bg-primary"></div>
        <div class="layout-main"></div>
      </div>
    </template>
    <template #top-hybrid-header-first>
      <div class="layout-header bg-primary"></div>
      <div class="horizontal-wrapper">
        <div class="layout-sider"></div>
        <div class="layout-main"></div>
      </div>
    </template>
  </LayoutModeCard>
</template>

<style scoped>
.layout-header {
  --uno: h-16px rd-[var(--radius-small)];
}

.layout-sider {
  width: 18px;
  --uno: bg-primary-300 rd-[var(--radius-small)];
}

.layout-sider--rail { width: 8px; }
.layout-sider--menu { width: 16px; }

.layout-main {
  --uno: flex-1 bg-primary-200 rd-[var(--radius-small)];
}

.vertical-wrapper {
  --uno: flex-1 flex-col gap-[var(--gap-compact)];
}

.horizontal-wrapper {
  --uno: flex-1 flex gap-[var(--gap-compact)];
}
</style>
