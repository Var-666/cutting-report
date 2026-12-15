<script lang="ts" setup>
import { $t } from '@/locales';

defineOptions({ name: 'SearchResult' });

interface Props {
  options: App.Global.Menu[];
}

defineProps<Props>();

interface Emits {
  (e: 'enter', path: string): void;
}

const emit = defineEmits<Emits>();

const active = defineModel<string>('path', { required: true });

async function handleMouseEnter(item: App.Global.Menu) {
  active.value = item.routePath;
}

</script>

<template>
  <NScrollbar>
    <div class="pb-inset">
      <template v-for="item in options" :key="item.routePath">
        <div
          class="mt-field h-56px flex-y-center cursor-pointer justify-between rounded-[var(--radius-small)] search-option px-[var(--inset-compact)]"
          :class="{ 'search-option--active': item.routePath === active }"
          @click="emit('enter', item.routePath)"
          @mouseenter="handleMouseEnter(item)"
        >
          <component :is="item.icon" />
          <span class="ml-5px flex-1">
            {{ (item.i18nKey && $t(item.i18nKey)) || item.label }}
          </span>
          <icon-ant-design-enter-outlined class="icon mr-3px p-[var(--space-half)] text-[length:var(--search-key-size)]" />
        </div>
      </template>
    </div>
  </NScrollbar>
</template>

<style scoped>
.search-option { background:var(--theme-hover-color); color:var(--text-color-1); }
.search-option--active {
  background:rgb(var(--primary-color));
  color:var(--theme-on-primary-color);
  color:contrast-color(rgb(var(--primary-color)));
}
</style>
