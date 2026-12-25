import { computed, ref, toRaw, watch, type Ref } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { getDatabaseConfiguration, saveDatabaseConfiguration, saveWeldingConfiguration } from '../api/configuration'
import { queryClient } from '../api/queryClient'
import { loadDevices } from '../state/devices'
import type { DatabaseConfiguration, DatabaseSource, SaveResult, SqlConnection, WeldingConnection } from '../types/configuration'
import { toError } from '../utils/errors'
import { useUnsavedChanges } from './useUnsavedChanges'

type ConnectionEditor = { key: DatabaseSource; profile: SqlConnection } | { key: 'welding'; profile: WeldingConnection }
const configurationSources: { key: DatabaseSource; label: string; description: string }[] = [
  { key: 'production', label: '生产报表库', description: '当前切割产线绑定的数据源 · dbo.task 等生产数据' },
  { key: 'worker', label: '工人 HR 库', description: 'WORKER_SOURCE_KEY · dbo.HRbase_userInfo' },
  { key: 'file', label: '切割文件库', description: 'FILE_SOURCE_KEY · PDM 文件索引/内容' },
]

export function useDatabaseConfiguration(
  configurationLine: Ref<string>, weldingScope: Readonly<Ref<boolean>>,
  loadStatus: () => Promise<unknown>, applyWelding: (profile: WeldingConnection) => void,
) {
  const databaseConfiguration = ref<DatabaseConfiguration | null>(null)
  const configurationSaving = ref(false)
  const configurationError = ref('')
  const configurationResult = ref<SaveResult | null>(null)
  const { data: published, isFetching: configurationLoading, error: configurationFailure, refetch: loadConfiguration } = useQuery({
    queryKey: ['database-configuration', configurationLine], enabled: computed(() => !!configurationLine.value),
    queryFn: ({ signal }) => getDatabaseConfiguration(configurationLine.value, signal),
  }, queryClient)
  const hasUnsavedChanges = ref(false)
  const editor = ref<ConnectionEditor | null>(null)
  const editorDirty = ref(false)
  const canDiscard = useUnsavedChanges(
    computed(() => hasUnsavedChanges.value || editorDirty.value),
    '离开将丢弃未保存的数据库连接参数。',
    configurationSaving,
  )

  const savedConnections = computed(() => {
    const configuration = databaseConfiguration.value
    if (!configuration) return []
    return [
      ...(!weldingScope.value ? configurationSources.map(source => ({ ...source, engine: 'SQL Server', profile: configuration[source.key] })) : []),
      ...(configuration.welding ? [{ key: 'welding' as const, label: '小组立焊接线', description: '焊接生产数据 · 独立只读连接', engine: 'MySQL', profile: configuration.welding }] : []),
    ]
  })
  const editorTitle = computed(() => `编辑${savedConnections.value.find(source => source.key === editor.value?.key)?.label || '连接参数'}`)

  watch(configurationLine, async () => {
    editor.value = null
    editorDirty.value = false
    hasUnsavedChanges.value = false
    databaseConfiguration.value = null
    configurationResult.value = null
    configurationError.value = ''
    await loadStatus()
  })

  watch(configurationFailure, failure => { if (failure) configurationError.value = failure.message })
  watch(published, result => {
    if (!result) return
    // Credentials entered in the editor must never mutate a query cache entry.
    const draft: DatabaseConfiguration = structuredClone(toRaw(result))
    for (const source of configurationSources) draft[source.key].password = ''
    if (draft.welding) {
      draft.welding.password = ''
      applyWelding(draft.welding)
    }
    databaseConfiguration.value = draft
    hasUnsavedChanges.value = false
  })

  function editConnection(key: DatabaseSource | 'welding') {
    const configuration = databaseConfiguration.value
    if (!configuration || configurationSaving.value || editor.value) return
    if (key === 'welding') {
      if (!configuration.welding) return
      editor.value = { key, profile: { ...configuration.welding, enabled: true, password: '' } }
    } else editor.value = { key, profile: { ...configuration[key], password: '' } }
    editorDirty.value = false
    configurationError.value = ''
  }

  async function closeEditor() {
    if (!editor.value || !await canDiscard('关闭将丢弃未保存的连接参数。', editorDirty.value)) return
    editor.value = null
    editorDirty.value = false
  }

  async function saveEditor() {
    if (!editor.value || configurationSaving.value) return
    if (await saveConfiguration(editor.value.key === 'welding', editor.value)) {
      editor.value = null
      editorDirty.value = false
    }
  }

  async function saveConfiguration(weldingOnly = false, edited: ConnectionEditor | null = null) {
    if (configurationSaving.value) return false
    const line = configurationLine.value
    const keepSharedDraft = weldingOnly && !weldingScope.value && hasUnsavedChanges.value
    configurationSaving.value = true
    configurationError.value = ''
    configurationResult.value = null
    const currentConfiguration = () => databaseConfiguration.value
    try {
      const settings = currentConfiguration()
      if (!settings) return false
      if (!weldingOnly && settings.dispatch_catalog_mode === 'sqlserver' && !settings.file_database_enabled) {
        configurationError.value = '请先启用切割文件库，或关闭派发直查数据库。'
        return false
      }
      const weldingProfile = edited?.key === 'welding' ? edited.profile : settings.welding
      const payload: DatabaseConfiguration = {
        production: settings.production, worker: settings.worker, file: settings.file,
        data_source_mode: settings.data_source_mode,
        worker_database_auth_enabled: settings.worker_database_auth_enabled,
        file_database_enabled: settings.file_database_enabled,
        dispatch_catalog_mode: settings.dispatch_catalog_mode,
        welding: weldingProfile ? { ...weldingProfile, password: weldingProfile.password || null } : null,
      }
      for (const source of configurationSources) {
        const value = edited && edited.key === source.key ? edited.profile : settings[source.key]
        payload[source.key] = {
          host: value.host,
          port: value.port,
          database: value.database,
          username: value.username,
          password: value.password || null,
          driver: value.driver,
          encrypt: value.encrypt,
          trust_server_certificate: value.trust_server_certificate,
        }
      }
      const result = weldingOnly && payload.welding ? await saveWeldingConfiguration(payload.welding, line) : await saveDatabaseConfiguration(payload, line)
      const saved = currentConfiguration()
      if (!saved || line !== configurationLine.value) return false
      configurationResult.value = result
      for (const source of configurationSources) {
        const value = saved[source.key]
        if (value.password) value.password_configured = true
        value.password = ''
      }
      hasUnsavedChanges.value = false
      await Promise.all([loadStatus(), loadConfiguration()])
      const reloaded = currentConfiguration()
      if (keepSharedDraft && reloaded && line === configurationLine.value) {
        Object.assign(reloaded, {
          data_source_mode: payload.data_source_mode,
          worker_database_auth_enabled: payload.worker_database_auth_enabled,
          file_database_enabled: payload.file_database_enabled,
          dispatch_catalog_mode: payload.dispatch_catalog_mode,
        })
        hasUnsavedChanges.value = true
      }
      await loadDevices({ force: true, includeLines: true })
      return true
    } catch (caught) {
      const exception = toError(caught)
      if (line === configurationLine.value) configurationError.value = exception.message
      return false
    } finally {
      configurationSaving.value = false
    }
  }

  return {
    databaseConfiguration, configurationSaving, configurationError, configurationResult, configurationLoading,
    hasUnsavedChanges, editor, editorTitle, editorDirty, canDiscard, savedConnections,
    editConnection, closeEditor, saveEditor, saveConfiguration,
  }
}
