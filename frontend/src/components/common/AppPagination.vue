<script setup lang="ts">
import { ChevronLeft, ChevronRight, Ellipsis } from '@lucide/vue'
import { Pagination, PaginationContent, PaginationItem, PaginationPrevious, PaginationNext } from '@/components/ui/pagination'
import { Button } from '@/components/ui/button'

withDefaults(defineProps<{ page: number; pageSize: number; total: number; disabled?: boolean; compact?: boolean; label?: string }>(), { label: '' })
defineEmits<{ page: [page: number] }>()
</script>
<template>
  <Pagination :aria-label="label + '分页'" class="mx-0 w-auto" :page="page" :items-per-page="pageSize" :total="total" :disabled="disabled" show-edges :sibling-count="1" @update:page="$emit('page', $event)">
    <PaginationContent v-slot="{ items }" class="flex-wrap">
      <PaginationPrevious :size="compact ? 'sm' : 'icon-sm'" :aria-label="label + '上一页'"><span v-if="compact">上一页</span><ChevronLeft v-else /></PaginationPrevious>
      <span v-if="compact" class="px-1.5 text-xs text-foreground tabular-nums">{{ page }} / {{ Math.max(1, Math.ceil(total / pageSize)) }}</span>
      <template v-else v-for="(item, i) in items" :key="i">
        <PaginationItem v-if="item.type === 'page'" size="icon-sm" :value="item.value" :is-active="item.value === page" :aria-current="item.value === page ? 'page' : undefined" :aria-label="label + '第 ' + item.value + ' 页'">{{ item.value }}</PaginationItem>
        <Button v-else variant="ghost" size="icon-sm" :disabled="disabled" :aria-label="label + (i === 1 ? '向前翻页' : '向后翻页')"
          @click="$emit('page', i === 1 ? Math.max(1, page - 5) : Math.min(Math.ceil(total / pageSize), page + 5))"><Ellipsis /></Button>
      </template>
      <PaginationNext :size="compact ? 'sm' : 'icon-sm'" :aria-label="label + '下一页'"><span v-if="compact">下一页</span><ChevronRight v-else /></PaginationNext>
    </PaginationContent>
  </Pagination>
</template>
