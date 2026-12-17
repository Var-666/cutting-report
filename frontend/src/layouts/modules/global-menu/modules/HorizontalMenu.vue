<script setup lang="ts">
import { GLOBAL_HEADER_MENU_ID } from '@/layouts/menuIds';
import { useRouteStore } from '@/store/modules/route';
import { useRouterPush } from '@/composables/useRouterPush';
import { useMenu } from '../context';

defineOptions({
  name: 'HorizontalMenu'
});

const routeStore = useRouteStore();
const { routerPushByKeyWithMetaQuery } = useRouterPush();
const { selectedKey } = useMenu();
</script>

<template>
  <Teleport :to="`#${GLOBAL_HEADER_MENU_ID}`">
    <NMenu
      mode="horizontal"
      :value="selectedKey"
      :options="routeStore.navigationMenus"
      :indent="18"
      responsive
      @update:value="routerPushByKeyWithMetaQuery"
    />
  </Teleport>
</template>

<style scoped></style>
