<script setup lang="ts">
import { themeLayoutModeLabels } from '@/theme/options';
import { $t } from '@/locales';

defineOptions({
  name: 'LayoutModeCard'
});

interface Props {
  /** Layout mode */
  mode: UnionKey.ThemeLayoutMode;
  /** Disabled */
  disabled?: boolean;
}

const props = defineProps<Props>();

interface Emits {
  /** Layout mode change */
  (e: 'update:mode', mode: UnionKey.ThemeLayoutMode): void;
}

const emit = defineEmits<Emits>();

function handleChangeMode(mode: UnionKey.ThemeLayoutMode) {
  if (props.disabled) return;

  emit('update:mode', mode);
}
</script>

<template>
  <div class="grid grid-cols-2 gap-x-panel gap-y-inset md:grid-cols-3">
    <div
      v-for="(label, key) in themeLayoutModeLabels"
      :key="key"
      class="flex-col-center cursor-pointer"
      @click="handleChangeMode(key)"
    >
      <IconTooltip placement="bottom">
        <template #trigger>
          <div
            class="h-64px w-96px gap-[var(--gap-compact)] rd-[var(--radius-small)] p-[var(--gap-compact)] shadow ring-2 ring-transparent transition-all hover:ring-primary"
            :class="{ '!ring-primary': mode === key }"
          >
            <div class="h-full w-full gap-1" :class="[key.includes('vertical') ? 'flex' : 'flex-col']">
              <slot :name="key"></slot>
            </div>
          </div>
        </template>
        {{ $t(`theme.layout.layoutMode.${key}_detail`) }}
      </IconTooltip>
      <p class="mt-field text-[length:var(--font-auxiliary)]">{{ $t(label) }}</p>
    </div>
  </div>
</template>

<style scoped></style>
