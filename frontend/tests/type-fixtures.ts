import type { CuttingFile, PublicProductionLine, WeldingMeta, WeldingSummary } from '../src/api/generated/types.gen'

export function cuttingLine(id: string): PublicProductionLine {
  return { id, type: 'cutting', enabled: true, name: id, source_key: 'test-source',
    type_name: '切割', capabilities: ['reports'], home_path: '/admin/cutting/home' }
}

export function weldingLine(id: string): PublicProductionLine {
  return { ...cuttingLine(id), type: 'welding', type_name: '焊接', home_path: '/admin/welding/reports' }
}

export function cuttingFile(id: string, name: string): CuttingFile {
  return {
    document_id: id, version_id: 'v1', version: 'V1', normalized_path: `files/${name}`, document_no: name,
    pbs_info: null, operator: null, operator_job_no: null, operate_time: null, physical_version_no: null,
    physical_file_name: name, physical_file_date: null, physical_file_operator: null,
    physical_file_operator_job_no: null, physical_version_code: null, status: 'ready',
    status_label: '可派发', path_available: true, path_error: null,
  }
}

export const emptyWeldingSummary = {
  source_rows: 0, job_count: 0, involved_part_count: 0, weld_length_m: 0, working_hours: 0,
  output_per_hour: null, device_count: 0, robot_station_count: 0, invalid_time_rows: 0,
  invalid_serial_rows: 0, invalid_length_rows: 0, invalid_duration_rows: 0, unverified_state_rows: 0,
  flat_wrap_length_m: 0, flat_length_m: 0, vertical_wrap_length_m: 0, vertical_length_m: 0,
  unknown_length_m: 0, wrap_length_m: 0, completed_part_count: null, arc_rate: null,
  weld_rate: null, additional_wrap_length_m: null,
} satisfies WeldingSummary

export function weldingMeta(changes: Partial<WeldingMeta> = {}): WeldingMeta {
  return {
    line_key: 'welding', timezone: 'Asia/Shanghai', calculated_at: '2026-08-21T00:00:00+08:00',
    data_updated_at: {}, devices: [], units: {}, pending_metrics: {}, quality: {},
    unlinked_part_count: 0, ambiguous_part_count: 0, notices: [], ...changes,
  }
}

export function deferred<T>() {
  let resolve: (value: T) => void = () => { throw new Error('Request was not started') }
  let reject: (reason: unknown) => void = () => { throw new Error('Request was not started') }
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}
