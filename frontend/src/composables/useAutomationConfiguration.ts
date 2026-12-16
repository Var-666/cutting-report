import type { Ref } from 'vue'
import { onScopeDispose, reactive, ref } from 'vue'
import { getAutomationConfiguration, saveAutomationConfiguration } from '../api/automation'
import { toError } from '../utils/errors'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'

export function useAutomationConfiguration({ hasUnsavedChanges, refresh }: { hasUnsavedChanges: Ref<boolean>; refresh: () => Promise<void> }) {
  const configurationLoaded = ref(false)
  const configurationMessage = ref('')
  const configurationError = ref('')
  const configuration = reactive({
    automation_enabled: true,
    automation_scan_seconds: 15,
    email_retry_base_seconds: 60,
    smtp_enabled: false,
    smtp_host: '',
    smtp_port: 587,
    smtp_username: '',
    smtp_password: '',
    smtp_password_configured: false,
    smtp_from_email: '',
    smtp_from_name: '切割生产智能产报系统',
    smtp_use_tls: true,
    smtp_use_ssl: false,
    smtp_timeout_seconds: 20,
  })

  let savedConfiguration = { ...configuration }
  let disposed = false
  const isDisposed = () => disposed
  onScopeDispose(() => { disposed = true }, true)

  function resetConfiguration() {
    Object.assign(configuration, savedConfiguration)
    configurationError.value = ''
    hasUnsavedChanges.value = false
  }

  function selectTls() {
    if (configuration.smtp_use_tls) configuration.smtp_use_ssl = false
  }

  function selectSsl() {
    if (configuration.smtp_use_ssl) configuration.smtp_use_tls = false
  }

  const queryKey = ['settings', 'automation']
  const { isFetching: configurationLoading, refetch } = useQuery({
    queryKey, enabled: false,
    queryFn: async ({ signal }) => ({ ...await getAutomationConfiguration(signal), smtp_password: '' }),
  }, queryClient)
  async function loadConfiguration() {
    if (isDisposed() || configurationLoading.value || configurationSaving.value) return
    configurationError.value = ''
    const { data, error } = await refetch()
    if (isDisposed()) return
    if (error) configurationError.value = error.message
    else if (data) {
      savedConfiguration = { ...configuration, ...data }
      resetConfiguration()
      configurationLoaded.value = true
    }
  }

  const { mutateAsync, isPending: configurationSaving } = useMutation({
    mutationKey: queryKey,
    mutationFn: () => saveAutomationConfiguration({
      automation_enabled: configuration.automation_enabled,
      automation_scan_seconds: Number(configuration.automation_scan_seconds),
      email_retry_base_seconds: Number(configuration.email_retry_base_seconds),
      smtp_enabled: configuration.smtp_enabled,
      smtp_host: configuration.smtp_host,
      smtp_port: Number(configuration.smtp_port),
      smtp_username: configuration.smtp_username,
      smtp_password: configuration.smtp_password || null,
      smtp_from_email: configuration.smtp_from_email,
      smtp_from_name: configuration.smtp_from_name,
      smtp_use_tls: configuration.smtp_use_tls,
      smtp_use_ssl: configuration.smtp_use_ssl,
      smtp_timeout_seconds: Number(configuration.smtp_timeout_seconds),
    }),
    onSuccess: async result => {
      if (isDisposed()) return
      if (configuration.smtp_password) configuration.smtp_password_configured = true
      configuration.smtp_password = ''
      savedConfiguration = { ...configuration }
      configurationMessage.value = result.message
      hasUnsavedChanges.value = false
      await refresh()
    },
  }, queryClient)
  async function submitConfiguration() {
    if (isDisposed() || configurationSaving.value || configurationLoading.value || !configurationLoaded.value) return
    configurationMessage.value = ''
    configurationError.value = ''
    try { await mutateAsync() }
    catch (cause) { if (!isDisposed()) configurationError.value = toError(cause).message }
  }

  return { configurationLoading, configurationLoaded, configurationSaving, configurationMessage, configurationError, configuration, selectTls, selectSsl, loadConfiguration, submitConfiguration, resetConfiguration }
}
