<script setup lang="ts">
import { computed, ref } from 'vue';
import { $t } from '@/locales';
import { useAppStore } from '@/store/modules/app';
import AppearanceSettings from './modules/appearance/index.vue';
import ConfigOperation from './modules/config-operation.vue';
import GeneralSettings from './modules/general/index.vue';
import LayoutSettings from './modules/layout/index.vue';
import PresetSettings from './modules/preset/index.vue';

defineOptions({
  name: 'ThemeDrawer'
});

const appStore = useAppStore();
const activeTab = ref('appearance');

const drawerWidth = computed(() => {
  const width = 400;

  // On mobile devices, use 90% of viewport width with a maximum of 400px
  if (appStore.isMobile) {
    return `min(90vw, ${width}px)`;
  }

  return width;
});
</script>

<template>
  <NDrawer v-model:show="appStore.themeDrawerVisible" display-directive="show" :width="drawerWidth">
    <NDrawerContent :title="$t('theme.themeDrawerTitle')" :native-scrollbar="false" closable>
      <NTabs v-model:value="activeTab" type="segment" size="medium" class="mb-panel">
        <NTab name="appearance" :tab="$t('theme.tabs.appearance')"></NTab>
        <NTab name="layout" :tab="$t('theme.tabs.layout')"></NTab>
        <NTab name="general" :tab="$t('theme.tabs.general')"></NTab>
        <NTab name="preset" :tab="$t('theme.tabs.preset')"></NTab>
      </NTabs>

      <div class="theme-settings min-h-400px">
        <KeepAlive>
          <AppearanceSettings v-if="activeTab === 'appearance'" />
          <LayoutSettings v-else-if="activeTab === 'layout'" />
          <GeneralSettings v-else-if="activeTab === 'general'" />
          <PresetSettings v-else-if="activeTab === 'preset'" />
        </KeepAlive>
      </div>

      <template #footer>
        <ConfigOperation />
      </template>
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.theme-settings { --settings-input-width: 120px; }

:deep(.n-tab) {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

:deep(.n-tab-pane) {
  padding: 0;
}

:deep(.setting-list-move),
:deep(.setting-list-enter-active),
:deep(.setting-list-leave-active) {
  --uno: transition-all-300;
}

:deep(.setting-list-enter-from),
:deep(.setting-list-leave-to) {
  --uno: opacity-0 -translate-x-30px;
}

:deep(.setting-list-leave-active) {
  --uno: absolute;
}
</style>
