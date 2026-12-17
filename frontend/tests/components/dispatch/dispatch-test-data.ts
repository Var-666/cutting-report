import type { CuttingFile, CuttingStatus } from '@/types/cutting'
import { cuttingFile } from '../../fixtures/type-fixtures'

export const dispatchReady: CuttingStatus = {
  can_push: true, can_download: true, can_query: true, safe_mode: false,
  pdm: { mode: 'sqlserver', enabled: true, label: 'PDM' },
  file_source: { mode: 'sqlserver', enabled: true, label: 'PDM', message: '' },
  file_server: { host: 'files.example.test', physical_root: null },
  magic_box: { configured: true, implemented: true, machine_ips: ['10.147.1.40', '10.147.1.38'] },
}

export function selectableFile(id: string | number, documentNo = 'S806C080A001.gen'): CuttingFile {
  return { ...cuttingFile(String(id), documentNo), normalized_path: `files/${id}.gen` }
}
