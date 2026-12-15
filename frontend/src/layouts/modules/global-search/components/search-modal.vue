<script lang="ts" setup>
import { reportAsyncError } from '../../../../api/browserObservations.ts'

import { computed, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { $t } from '@/locales';
import { useAppStore } from '@/store/modules/app';
import { useRouteStore } from '@/store/modules/route';
import SearchFooter from './search-footer.vue';
import SearchResult from './search-result.vue';

defineOptions({ name: 'SearchModal' });

const router = useRouter();
const appStore = useAppStore();
const routeStore = useRouteStore();

const isMobile = computed(() => appStore.isMobile);

const keyword = ref('');
const activePath = ref('');
const visible = defineModel<boolean>('show', { required: true });

const resultOptions = computed(() => {
  const trimKeyword = keyword.value.toLocaleLowerCase().trim();
  if (!trimKeyword) return [];
  return routeStore.searchMenus.filter(menu => {
    const title = (menu.i18nKey ? $t(menu.i18nKey) : menu.label).toLocaleLowerCase();
    return title.includes(trimKeyword);
  });
});
watch(resultOptions, options => { activePath.value = options[0]?.routePath ?? ''; }, { flush: 'sync' });
watch(visible, show => { if (show) keyword.value = ''; });

function handleClose() {
  visible.value = false;
}

/** key up */
function handleUp() {
  const { length } = resultOptions.value;
  if (length === 0) return;

  const index = getActivePathIndex();
  if (index === -1) return;

  const activeIndex = index === 0 ? length - 1 : index - 1;

  activePath.value = resultOptions.value[activeIndex].routePath;
}

/** key down */
function handleDown() {
  const { length } = resultOptions.value;
  if (length === 0) return;

  const index = getActivePathIndex();
  if (index === -1) return;

  const activeIndex = index === length - 1 ? 0 : index + 1;

  activePath.value = resultOptions.value[activeIndex].routePath;
}

function getActivePathIndex() {
  return resultOptions.value.findIndex(item => item.routePath === activePath.value);
}

/** key enter */
function navigate(path: string) {
  if (!visible.value || !resultOptions.value.some(item => item.routePath === path)) return;
  handleClose();
  router.push(path).catch(reportAsyncError);
}

function handleKeydown(event: KeyboardEvent) {
  if (!visible.value || event.isComposing || !resultOptions.value.length) return;
  if (event.key === 'Enter') navigate(activePath.value);
  else if (event.key === 'ArrowUp') handleUp();
  else if (event.key === 'ArrowDown') handleDown();
  else return;
  event.preventDefault();
}
</script>

<template>
  <NModal
    v-model:show="visible"
    :segmented="{ footer: 'soft' }"
    :closable="false"
    preset="card"
    auto-focus
    footer-style="padding: 0; margin: 0"
    class="fixed left-0 right-0"
    :class="[isMobile ? 'size-full top-0px rounded-0' : 'w-630px top-50px']"
  >
    <NInputGroup>
      <NInput v-model:value="keyword" clearable :placeholder="$t('common.keywordSearch')" @keydown="handleKeydown">
        <template #prefix>
          <icon-uil-search class="text-15px text-[var(--text-color-3)]" />
        </template>
      </NInput>
      <NButton v-if="isMobile" type="primary" ghost @click="handleClose">{{ $t('common.cancel') }}</NButton>
    </NInputGroup>

    <div class="mt-[var(--space-5)]">
      <NEmpty v-if="resultOptions.length === 0" :description="$t('common.noData')" />
      <SearchResult v-else v-model:path="activePath" :options="resultOptions" @enter="navigate" />
    </div>
    <template #footer>
      <SearchFooter v-if="!isMobile" />
    </template>
  </NModal>
</template>

<style scoped></style>
