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
      <Button variant="outline" class="h-(--control-height) w-full justify-between gap-1 px-3" :loading="loading" :disabled="disabled || loading">
        <Download v-if="!loading" />导出报表<ChevronDown class="text-muted-foreground" />
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" class="min-w-(--reka-dropdown-menu-trigger-width)">
      <DropdownMenuItem @select="$emit('select', 'html')">导出 HTML</DropdownMenuItem>
      <DropdownMenuItem @select="$emit('select', 'pdf')">下载 PDF</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
