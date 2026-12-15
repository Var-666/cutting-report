<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { useBoolean } from '@sa/hooks';
import { SimpleScrollbar } from '@sa/materials';
import { GLOBAL_SIDER_MENU_ID } from '@/constants/app';
import { useAppStore } from '@/store/modules/app';
import { useRouteStore } from '@/store/modules/route';
import { useThemeStore } from '@/store/modules/theme';
import { useRouterPush } from '@/hooks/common/router';
import { useMenu } from '../context';
import { useDeviceSelection } from '@/composables/useDeviceSelection.ts';
import GlobalLogo from '../../global-logo/index.vue';

defineOptions({
  name: 'VerticalMixMenu'
});

const route = useRoute();
const appStore = useAppStore();
const themeStore = useThemeStore();
const routeStore = useRouteStore();
const { routerPushByKeyWithMetaQuery } = useRouterPush();
const { bool: drawerVisible, setBool: setDrawerVisible } = useBoolean();
const { deviceSelection, switching, loadDevices } = useDeviceSelection();
const { selectedKey } = useMenu();

const expandedTypes = ref(['type:cutting', 'type:welding']);
const firstProductionKey = computed(() => routeStore.primaryMenus.find(menu => menu.key.startsWith('type:'))?.key);

const showDrawer = computed(() => routeStore.secondaryMenus.length > 0 && (drawerVisible.value || appStore.mixSiderFixed));

function handleResetActiveMenu() {
  setDrawerVisible(false);
}

const secondaryTitle = computed(() => {
  if (routeStore.section === 'settings') return '系统设置'
  if (routeStore.section === 'operations') return '系统运维'
  return routeStore.activeLine?.name || '产线功能'
})

const expandedKeys = ref<string[]>([]);

function updateExpandedKeys() {
  if (!selectedKey.value) {
    expandedKeys.value = [];
    return;
  }
  expandedKeys.value = routeStore.getSelectedMenuKeyPath(selectedKey.value);
}

watch(
  () => route.name,
  () => {
    updateExpandedKeys();
  },
  { immediate: true }
);
</script>

<template>
  <Teleport :to="`#${GLOBAL_SIDER_MENU_ID}`">
    <div class="vertical-mix-navigation h-full flex" @mouseleave="handleResetActiveMenu" @focusout="event => { if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) handleResetActiveMenu() }">
      <DarkModeContainer id="admin-device-rail" class="device-rail h-full flex-col-stretch" :style="{ width: (appStore.siderCollapse ? themeStore.sider.mixCollapsedWidth : Math.max(themeStore.sider.mixWidth, themeStore.sider.mixChildMenuWidth)) + 'px' }" @mouseenter="setDrawerVisible(true)" @focusin="setDrawerVisible(true)">
        <GlobalLogo :show-title="false" :style="{ height: themeStore.header.height + 'px' }" />
        <SimpleScrollbar>
          <nav aria-label="公共功能与生产产线" :aria-busy="switching || deviceSelection.loading">
            <NMenu
              v-model:expanded-keys="expandedTypes"
              mode="vertical"
              :value="routeStore.primaryKey"
              :options="routeStore.primaryMenus"
              :node-props="option => ({ class: firstProductionKey && (option.key === firstProductionKey || option.key === 'pdm-statistics') ? 'menu-scope-divider' : undefined })"
              :collapsed="appStore.siderCollapse"
              :collapsed-width="themeStore.sider.mixCollapsedWidth"
              :collapsed-icon-size="20"
              :indent="18"
              @update:value="routerPushByKeyWithMetaQuery"
            />
            <span v-if="deviceSelection.loading" class="device-rail-state" role="status">加载中…</span>
            <div v-else-if="deviceSelection.error" class="device-rail-state" role="alert" :title="deviceSelection.error">加载失败<NButton attr-type="button" @click="loadDevices()">重试</NButton></div>
            <span v-else-if="deviceSelection.ready && !deviceSelection.items.length" class="device-rail-state" role="status">暂无设备</span>
          </nav>
        </SimpleScrollbar>
        <NMenu v-if="routeStore.settingsMenu" class="shared-settings" mode="vertical" :value="routeStore.primaryKey"
          :options="[{ ...routeStore.settingsMenu, children: undefined }]" :collapsed="appStore.siderCollapse"
          :collapsed-width="themeStore.sider.mixCollapsedWidth" :collapsed-icon-size="20" :indent="18"
          @update:value="routerPushByKeyWithMetaQuery" />
      </DarkModeContainer>
      <div
        class="relative h-full transition-width-300"
        :style="{ width: appStore.mixSiderFixed && routeStore.secondaryMenus.length ? themeStore.sider.mixChildMenuWidth + 'px' : '0px' }"
      >
        <DarkModeContainer
          class="device-menu absolute-lt h-full flex-col-stretch nowrap-hidden shadow-sm transition-all-300"
          :style="{ width: showDrawer ? themeStore.sider.mixChildMenuWidth + 'px' : '0px' }"
          :inert="!showDrawer"
          :aria-hidden="!showDrawer || undefined"
        >
          <header class="device-menu-heading flex-y-center justify-between px-inset" :style="{ height: themeStore.header.height + 'px' }">
            <h2 class="device-menu-title" :title="secondaryTitle">{{ secondaryTitle }}</h2>
            <PinToggler
              :pin="appStore.mixSiderFixed"
              @click="appStore.toggleMixSiderFixed"
            />
          </header>
          <SimpleScrollbar>
            <NMenu
              v-model:expanded-keys="expandedKeys"
              mode="vertical"
              :value="selectedKey"
              :options="routeStore.secondaryMenus"
              :indent="18"
              @update:value="routerPushByKeyWithMetaQuery"
            />
          </SimpleScrollbar>
        </DarkModeContainer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.shared-settings { flex-shrink:0; border-top:var(--border-width) solid var(--theme-border-color); }
.device-rail { flex-shrink:0; border-right:var(--border-width) solid var(--theme-border-color); }
.device-rail :deep(.soybean-brand) { padding:0; }
.device-rail-state button:focus-visible { outline:var(--focus-ring-width) solid rgb(var(--primary-color)); outline-offset:var(--focus-ring-offset); }
.device-rail-state { font-size:var(--font-caption); text-align:center; overflow-wrap:anywhere; }
.device-rail-state button { display:block; margin:var(--gap-compact) auto; border:0; border-radius:var(--radius-small); background:transparent; color:inherit; cursor:pointer; }
.device-menu { border-right:var(--border-width) solid var(--theme-border-color); }
.device-menu-heading { gap:var(--space-1); border-bottom:var(--border-width) solid var(--theme-border-color); }
.device-menu-title { min-width:0; margin:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:var(--font-auxiliary); font-weight:600; }
:is(.device-rail,.device-menu) :deep(.n-submenu-children) { position:relative; }
:is(.device-rail,.device-menu) :deep(.n-submenu-children)::before { content:''; position:absolute; z-index:1; inset-block:var(--space-1); left:27px; width:var(--border-width); background:var(--theme-border-color); pointer-events:none; }
</style>
