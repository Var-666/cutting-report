<script setup lang="ts">
import {
  Activity, ArrowDown, ArrowUp, Bell, Bolt, BriefcaseBusiness, CalendarDays, ChartColumn,
  Check, ChevronRight, CircleAlert, ClipboardList, Clock, Database, Download, Factory,
  File, FileChartColumn, Flame, House, LayoutGrid, Lightbulb, LogOut, Ruler, ScanLine,
  Search, Send, Settings, Sparkles, TrendingUp, User, Wind, Zap, type LucideIcon,
} from '@lucide/vue'

withDefaults(defineProps<{ name: string; size?: number | string; strokeWidth?: number | string; tone?: string }>(), { size: 18, strokeWidth: 2 })
const icons: Partial<Record<string, LucideIcon>> = {
  home: House, report: FileChartColumn, bell: Bell, send: Send, settings: Settings, calendar: CalendarDays,
  tasks: ClipboardList, ruler: Ruler, clock: Clock, factory: Factory, 'laser-cutter': ScanLine, 'welding-torch': Flame,
  zap: Zap, wind: Wind, trend: TrendingUp, activity: Activity, file: File, grid: LayoutGrid, sparkles: Sparkles,
  briefcase: BriefcaseBusiness, chart: ChartColumn, check: Check, alert: CircleAlert, 'arrow-up': ArrowUp,
  'arrow-down': ArrowDown, lightbulb: Lightbulb, search: Search, download: Download, 'chevron-right': ChevronRight,
  database: Database, user: User, logout: LogOut,
}
const tones: Partial<Record<string, string>> = { muted: 'text-muted-foreground', red: 'text-destructive', green: 'text-emerald-600 dark:text-emerald-400', amber: 'text-amber-600 dark:text-amber-400' }
</script>

<template>
  <component :is="icons[name] ?? Bolt" class="app-icon shrink-0" :class="tone && tones[tone]" :size="size" :stroke-width="strokeWidth" aria-hidden="true" />
</template>
