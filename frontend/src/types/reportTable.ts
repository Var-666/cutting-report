import type { ColumnWidthRule } from '@/utils/resolveTableWidths'
import type { HTMLAttributes, VNodeChild } from 'vue'

export interface ReportColumn<T extends object = object> extends ColumnWidthRule {
  title: string
  align?: 'left' | 'center' | 'right'
  fixed?: 'left' | 'right'
  resizable?: boolean
  sort?: { direction: 1 | -1 | undefined; toggle: () => void }
  className?: string
  render?: (row: T, index: number) => VNodeChild
}
export type ReportRowProps<T> = (row: T, index: number) => HTMLAttributes
