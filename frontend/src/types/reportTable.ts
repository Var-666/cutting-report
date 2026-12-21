import type { HTMLAttributes, VNodeChild } from 'vue'

export interface ReportColumn<T extends object = object> {
  key: string
  title: string
  width?: number
  minWidth?: number
  align?: 'left' | 'center' | 'right'
  fixed?: 'left' | 'right'
  resizable?: boolean
  className?: string
  render?: (row: T, index: number) => VNodeChild
}
export type ReportRowProps<T> = (row: T, index: number) => HTMLAttributes
