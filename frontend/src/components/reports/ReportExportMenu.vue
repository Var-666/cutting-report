<script setup lang="ts">
import { ChevronDown, Download } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import type { ExportFormat } from '@/types/api'

defineProps<{ disabled?: boolean; loading?: boolean }>()
defineEmits<{ select: [format: ExportFormat] }>()
</script>

<template>
  <DropdownMenu>
    <DropdownMenuTrigger as-child :disabled="disabled || loading">
      <Button variant="outline" class="h-(--control-height) w-full justify-between gap-1.5 rounded-[8px] px-2.5 text-[12.5px] font-medium" :loading="loading" :disabled="disabled || loading">
        <Download v-if="!loading" class="size-3.5" />导出报表<ChevronDown class="size-3.5 text-muted-foreground" />
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" class="min-w-(--reka-dropdown-menu-trigger-width)">
      <DropdownMenuItem @select="$emit('select', 'html')">导出 HTML</DropdownMenuItem>
      <DropdownMenuItem @select="$emit('select', 'pdf')">下载 PDF</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
