import { reportAsyncError } from '../../../../api/browserObservations.ts'
import { computed, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
type RouteKey = string;
import { useContext } from '@sa/hooks';
import { useAppStore } from '@/store/modules/app';
import { useRouteStore } from '@/store/modules/route';
import { useThemeStore } from '@/store/modules/theme';
import { useRouterPush } from '@/composables/useRouterPush';

export const [provideMixMenuContext, useMixMenuContext] = useContext(
  {
    name: 'MixMenu',
    key: Symbol.for('MixMenu')
  },
  useMixMenu
);

function useMixMenu() {
  const route = useRoute();
  const routeStore = useRouteStore();
  const themeStore = useThemeStore();
  const { selectedKey } = useMenu();
  const { routerPushByKeyWithMetaQuery } = useRouterPush();

  const allMenus = computed<App.Global.Menu[]>(() => routeStore.navigationMenus);

  const firstLevelMenus = computed<App.Global.Menu[]>(() =>
    routeStore.navigationMenus.map(menu => {
      const { children: _, ...rest } = menu;

      return rest;
    })
  );

  const activeFirstLevelMenuKey = ref('');

  const activeSecondLevelMenuKey = ref('');
  const first = computed(() => allMenus.value.find(menu => menu.key === activeFirstLevelMenuKey.value));
  const secondLevelMenus = computed(() => first.value?.children || []);
  const childLevelMenus = computed(() =>
    secondLevelMenus.value.find(menu => menu.key === activeSecondLevelMenuKey.value)?.children || []
  );
  const isActiveFirstLevelMenuHasChildren = computed(() => secondLevelMenus.value.length > 0);
  const hasChildLevelMenus = computed(() => childLevelMenus.value.length > 0);

  function getActiveFirstLevelMenuKey() {
    activeFirstLevelMenuKey.value = routeStore.getSelectedMenuKeyPath(selectedKey.value, allMenus.value)[0];
  }

  function getActiveSecondLevelMenuKey() {
    activeSecondLevelMenuKey.value = routeStore.getSelectedMenuKeyPath(selectedKey.value, allMenus.value)[1] || '';
  }

  function handleSelectFirstLevelMenu(key: RouteKey) {
    activeFirstLevelMenuKey.value = key;
    if (!isActiveFirstLevelMenuHasChildren.value || first.value?.routeName) {
      routerPushByKeyWithMetaQuery(key)?.catch(reportAsyncError);
    }
  }

  function handleSelectSecondLevelMenu(key: RouteKey) {
    activeSecondLevelMenuKey.value = key;
    if (!hasChildLevelMenus.value) routerPushByKeyWithMetaQuery(key)?.catch(reportAsyncError);
  }

  function activeDeepestLevelMenuKey() {
    if (!themeStore.sider.autoSelectFirstMenu) return;
    let menu = secondLevelMenus.value.at(0);
    while (menu?.children?.length) menu = menu.children[0];
    if (menu?.routeKey) handleSelectSecondLevelMenu(menu.routeKey);
  }

  function handleSelectMenu(key: RouteKey) {
    handleSelectFirstLevelMenu(key);
    activeDeepestLevelMenuKey();
  }

  watch(
    [() => route.name, () => routeStore.navigationMenus],
    () => {
      getActiveFirstLevelMenuKey();
      // if there are child level menus, get the active second level menu key
      if (hasChildLevelMenus.value) {
        getActiveSecondLevelMenuKey();
      }
    },
    { immediate: true }
  );

  return {
    firstLevelMenus,
    activeFirstLevelMenuKey,
    handleSelectMenu,
    isActiveFirstLevelMenuHasChildren,
    handleSelectFirstLevelMenu,
    getActiveFirstLevelMenuKey,
    secondLevelMenus,
    activeSecondLevelMenuKey,
    handleSelectSecondLevelMenu,
    getActiveSecondLevelMenuKey,
    childLevelMenus,
    hasChildLevelMenus,
    activeDeepestLevelMenuKey
  };
}

export function useMenu() {
  const route = useRoute();
  const routeStore = useRouteStore();

  const selectedKey = computed(() => {
    const { hideInMenu, activeMenu } = route.meta;
    const name = route.name as string;

    const routeName = (hideInMenu ? activeMenu : name) || name;
    if (routeName === 'welding-report' || routeName === 'profile-cutting-report') return routeStore.primaryKey;

    return ['settings', 'operations'].includes(routeName) ? `/admin/${routeName}` : routeName;
  });

  return {
    selectedKey
  };
}

export function useVerticalMenu(mode: 'vertical' | 'hybrid' | 'vertical-mix') {
  const route = useRoute();
  const appStore = useAppStore();
  const routeStore = useRouteStore();
  const { selectedKey } = useMenu();
  const expandedKeys = ref<string[]>([]);

  // The mix drawer keeps its own expansion when the device rail collapses.
  function updateExpandedKeys() {
    const collapsed = mode !== 'vertical-mix' && appStore.siderCollapse;
    const menus = mode === 'vertical' ? routeStore.navigationMenus : undefined;
    expandedKeys.value = collapsed || !selectedKey.value ? [] : routeStore.getSelectedMenuKeyPath(selectedKey.value, menus);
  }

  const sources = mode === 'vertical-mix'
    ? [() => route.name]
    : [() => route.name, () => routeStore.navigationMenus, () => appStore.siderCollapse];
  watch(sources, updateExpandedKeys, { immediate: true });

  return { selectedKey, expandedKeys };
}
