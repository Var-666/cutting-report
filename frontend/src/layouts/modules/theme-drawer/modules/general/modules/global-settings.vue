<script setup lang="ts">
import { $t } from '@/locales';
import { useThemeStore } from '@/store/modules/theme';
import SettingItem from '../../../components/setting-item.vue';

defineOptions({
  name: 'GlobalSettings'
});

const themeStore = useThemeStore();
</script>

<template>
  <NDivider>{{ $t('theme.general.title') }}</NDivider>
  <SettingItem :label="$t('theme.general.multilingual.visible')">
    <NSwitch v-model:value="themeStore.header.multilingual.visible" />
  </SettingItem>

  <SettingItem :label="$t('theme.general.globalSearch.visible')">
    <NSwitch v-model:value="themeStore.header.globalSearch.visible" />
  </SettingItem>
</template>
