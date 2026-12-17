import type { PublicLineCatalog, PublicProductionLine } from '../api/generated/types.gen'

export type ProductionLine = PublicProductionLine
export type DeviceCatalog = PublicLineCatalog
export type WeldingLine = PublicProductionLine & { type: 'welding' }
