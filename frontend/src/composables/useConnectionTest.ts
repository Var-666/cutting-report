import { computed, reactive, ref, watch, type Ref } from 'vue'
import { testDatabaseConnection, testWeldingConnection } from '../api/configuration'
import type { ConnectionTestResult, DatabaseStatus, WeldingConnection } from '../types/configuration'
import { toError } from '../utils/errors'

export function useConnectionTest(configurationLine: Ref<string>, weldingScope: Readonly<Ref<boolean>>) {
  const testing = ref(false)
  const testResult = ref<ConnectionTestResult | null>(null)
  const testError = ref('')
  const testSource = ref('sqlserver')
  const testIsWelding = computed(() => testSource.value === 'welding')
  const connection = reactive({
    host: '',
    port: 1433,
    database: '',
    username: '',
    password: '',
    driver: 'ODBC Driver 18 for SQL Server',
    encrypt: true,
    trust_server_certificate: true,
  })
  const weldingConnection = reactive({ host: '', port: 3306, database: 'weld_production_data', username: '', password: '', timezone: 'Asia/Shanghai' })
  const activeTestConnection = computed(() => testIsWelding.value ? weldingConnection : connection)
  let testRevision = 0
  watch(() => ({ ...activeTestConnection.value }), () => {
    testRevision += 1
    testResult.value = null
    testError.value = ''
  }, { flush: 'sync' })


  watch(configurationLine, () => {
    testResult.value = null
    testError.value = ''
    testSource.value = weldingScope.value ? 'welding' : 'sqlserver'
  })

  function applyStatus(status: DatabaseStatus) {
    connection.driver = status.driver
    connection.host = status.configured_host || ''
    connection.database = status.configured_database || ''
  }

  function applyWelding(profile: WeldingConnection) {
    for (const key of Object.keys(weldingConnection)) {
      Object.assign(weldingConnection, { [key]: profile[key as keyof WeldingConnection] })
    }
  }

  async function runConnectionTest() {
    if (testing.value) return
    const line = configurationLine.value
    const welding = testIsWelding.value
    const revision = testRevision
    const isCurrent = () => line === configurationLine.value && welding === testIsWelding.value && revision === testRevision
    const weldingProfile = { ...weldingConnection }
    const sqlProfile = { ...connection }
    testing.value = true
    testResult.value = null
    testError.value = ''
    try {
      const result = welding
        ? { ...await testWeldingConnection({ ...weldingProfile, password: weldingProfile.password || null }, line), database: weldingProfile.database }
        : await testDatabaseConnection(sqlProfile, line)
      if (isCurrent()) testResult.value = result
    } catch (caught) {
      const exception = toError(caught)
      if (isCurrent()) testError.value = exception.message
    } finally {
      testing.value = false
    }
  }

  return {
    testing, testResult, testError, testSource, testIsWelding, connection, weldingConnection,
    activeTestConnection, runConnectionTest, readRevision: () => testRevision, applyStatus, applyWelding,
  }
}
