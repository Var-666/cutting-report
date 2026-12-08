import type { PublicProductionLine, WeldingSummary } from '../src/api/generated/types.gen'

export function cuttingLine(id: string): PublicProductionLine {
  return { id, type: 'cutting', enabled: true, name: id, source_key: 'test-source',
    type_name: '切割', capabilities: ['reports'], home_path: '/admin/cutting/home' }
}

export function weldingLine(id: string): PublicProductionLine {
  return { ...cuttingLine(id), type: 'welding', type_name: '焊接', home_path: '/admin/welding/reports' }
}

export const emptyWeldingSummary = {
  source_rows: 0, job_count: 0, involved_part_count: 0, weld_length_m: 0, working_hours: 0,
  output_per_hour: null, device_count: 0, robot_station_count: 0, invalid_time_rows: 0,
  invalid_serial_rows: 0, invalid_length_rows: 0, invalid_duration_rows: 0, unverified_state_rows: 0,
  flat_wrap_length_m: 0, flat_length_m: 0, vertical_wrap_length_m: 0, vertical_length_m: 0,
  unknown_length_m: 0, wrap_length_m: 0, completed_part_count: null, arc_rate: null,
  weld_rate: null, additional_wrap_length_m: null,
} satisfies WeldingSummary

export function deferred<T>() {
  let resolve: (value: T) => void = () => { throw new Error('Request was not started') }
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}
