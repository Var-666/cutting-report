<script setup lang="ts">
import { computed } from 'vue';
import { SimpleScrollbar } from '@sa/materials';
import { GLOBAL_SIDER_MENU_ID } from '@/layouts/menuIds';
import { useAppStore } from '@/store/modules/app';
import { useRouteStore } from '@/store/modules/route';
import { useThemeStore } from '@/store/modules/theme';
import { useRouterPush } from '@/composables/useRouterPush';
import { useVerticalMenu } from '../context';

defineOptions({
  name: 'VerticalMenu'
});

const appStore = useAppStore();
const themeStore = useThemeStore();
const routeStore = useRouteStore();
const { routerPushByKeyWithMetaQuery } = useRouterPush();
const { selectedKey, expandedKeys } = useVerticalMenu('vertical');

const inverted = computed(() => !themeStore.darkMode && themeStore.sider.inverted);

const firstProductionKey = computed(() => routeStore.primaryMenus.find(menu => menu.key.startsWith('type:'))?.key);
</script>

<template>
  <Teleport :to="`#${GLOBAL_SIDER_MENU_ID}`">
    <SimpleScrollbar>
      <NMenu
        v-model:expanded-keys="expandedKeys"
        mode="vertical"
        :value="selectedKey"
        :collapsed="appStore.siderCollapse"
        :collapsed-width="themeStore.sider.collapsedWidth"
        :collapsed-icon-size="22"
        :options="routeStore.navigationMenus"
        :node-props="option => ({ class: firstProductionKey && (option.key === firstProductionKey || option.key === 'pdm-statistics') ? 'menu-scope-divider' : undefined })"
        :inverted="inverted"
        :indent="18"
        @update:value="routerPushByKeyWithMetaQuery"
      />
    </SimpleScrollbar>
  </Teleport>
</template>
