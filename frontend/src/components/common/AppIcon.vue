<script setup lang="ts">
import {
  Activity, Angle, ArrowDown, ArrowUp, Bolt, BriefcaseBusiness, CalendarDays, ChartColumn,
  ChartNoAxesCombined, Check, ChevronRight, CircleAlert, ClipboardCheck, ClipboardList, Clock,
  Cog, Cuboid, Database, Download, Factory, File, FileChartColumn, FileOutput, Flame, House,
  Laser, LayoutDashboard, LayoutGrid, Lightbulb, LogOut, MailClock, Ruler, Search, Send,
  Settings, ShieldUser, Siren, Sparkles, TrendingUp, Wind, Zap, type LucideIcon,
} from '@lucide/vue'

withDefaults(defineProps<{ name: string; size?: number | string; strokeWidth?: number | string; tone?: string }>(), { size: 18, strokeWidth: 2 })
const icons: Partial<Record<string, LucideIcon>> = {
  home: House, dashboard: LayoutDashboard, report: FileChartColumn, leadership: ChartNoAxesCombined,
  factory: Factory, equipment: Cog, 'laser-cutter': Laser, 'welding-torch': Flame, 'profile-cutter': Cuboid,
  alarm: Siren, 'mail-clock': MailClock, 'file-output': FileOutput, send: Send, settings: Settings,
  tasks: ClipboardList, 'completed-tasks': ClipboardCheck, ruler: Ruler, angle: Angle, clock: Clock, calendar: CalendarDays,
  zap: Zap, wind: Wind, trend: TrendingUp, activity: Activity, file: File, grid: LayoutGrid, sparkles: Sparkles,
  briefcase: BriefcaseBusiness, chart: ChartColumn, check: Check, alert: CircleAlert, 'arrow-up': ArrowUp,
  'arrow-down': ArrowDown, lightbulb: Lightbulb, search: Search, download: Download, 'chevron-right': ChevronRight,
  database: Database, admin: ShieldUser, logout: LogOut,
}
const tones: Partial<Record<string, string>> = { muted: 'text-muted-foreground', red: 'text-destructive', green: 'text-emerald-600 dark:text-emerald-400', amber: 'text-amber-600 dark:text-amber-400' }
</script>

<template>
  <component :is="icons[name] ?? Bolt" class="app-icon shrink-0" :class="tone && tones[tone]" :size="size" :stroke-width="strokeWidth" aria-hidden="true" />
</template>
