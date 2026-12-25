<script setup lang="ts">
import { computed } from 'vue'
import { Check, Search } from '@lucide/vue'
import AppDialog from '@/components/common/AppDialog.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group'
import { usePdmOptionSelection } from '@/composables/usePdmOptionSelection'
import type { PdmOption } from '@/utils/pdmFilters'

const props = defineProps<{ options: PdmOption[]; modelValue: string[]; error?: string }>()
const emit = defineEmits<{ 'update:modelValue': [ids: string[]]; close: [] }>()
const { search, filtered, selected, selection, toggle } = usePdmOptionSelection(props, () => true)
const searching = computed(() => !!search.value.trim())
</script>

<template>
  <AppDialog :model-value="true" title="选择项目" :style="{ width: 'min(560px, var(--overlay-width-compact))' }"
    @update:model-value="open => { if (!open) emit('close') }">
    <InputGroup>
      <InputGroupInput v-model="search" type="search" placeholder="搜索项目或船号" aria-label="搜索项目或船号" />
      <InputGroupAddon><Search aria-hidden="true" /></InputGroupAddon>
    </InputGroup>
    <template v-if="searching">
      <ul v-if="filtered.length" aria-label="搜索结果"
        class="mt-2 max-h-[min(26dvh,14rem)] overflow-y-auto overscroll-contain rounded-lg border p-1">
        <li v-for="project in filtered" :key="project.value">
          <Button type="button" variant="ghost" :aria-pressed="selected.has(project.value)"
            class="h-auto min-h-9 w-full justify-between px-3 text-left font-normal whitespace-normal aria-pressed:text-primary"
            @click="emit('update:modelValue', toggle(project.value))">
            <span class="min-w-0 break-words">{{ project.label }}</span>
            <Check v-if="selected.has(project.value)" aria-hidden="true" />
          </Button>
        </li>
      </ul>
      <p v-else role="status" class="py-4 text-center text-sm text-muted-foreground">没有匹配的项目</p>
      <p class="mt-3 text-xs text-muted-foreground">已选项目</p>
    </template>
    <div class="-mx-1 flex flex-wrap gap-2 overflow-y-auto overscroll-contain p-1"
      :class="searching ? 'mt-1 max-h-[min(22dvh,12rem)]' : 'mt-3 max-h-[min(52dvh,26rem)]'"
      role="group" aria-label="已选项目">
      <Badge v-for="project in selection" :key="project.value" as="button" type="button" aria-pressed="true"
        class="min-h-8 max-w-full cursor-pointer gap-1.5 px-3 py-1.5 text-[13px] font-normal hover:bg-primary/90"
        @click="emit('update:modelValue', toggle(project.value))">
        <Check aria-hidden="true" class="size-3.5! shrink-0" />
        <span class="min-w-0 break-words whitespace-normal">{{ project.label }}</span>
      </Badge>
      <p v-if="!selection.length" role="status" class="w-full py-3 text-center text-sm text-muted-foreground">
        {{ options.length ? '暂未选择项目，当前统计全部项目' : '暂无可选项目' }}
      </p>
    </div>
    <p v-if="error" role="alert" class="mt-2 text-sm text-destructive">
      项目选择保存失败。{{ error }}
      <Button variant="outline" size="sm" @click="emit('update:modelValue', modelValue)">重试</Button>
    </p>
    <div class="mt-3 flex flex-wrap items-center justify-between gap-3 border-t pt-3">
      <span class="text-sm text-muted-foreground tabular-nums" aria-live="polite">
        已选 {{ selected.size }} 个，共 {{ options.length }} 个项目
      </span>
      <div class="flex items-center gap-2">
        <Button variant="ghost" size="sm" :disabled="!selected.size" @click="emit('update:modelValue', [])">清空选择</Button>
        <Button size="sm" @click="emit('close')">确认</Button>
      </div>
    </div>
  </AppDialog>
</template>
