<script setup lang="ts">
import { toError } from '../utils/errors'

import { computed, onBeforeUnmount, onDeactivated, ref, shallowRef } from 'vue'
import { downloadReportPdf } from '../api/reportExport.ts'

const props = defineProps({ reportId: { type: String, required: true }, compact: Boolean })
const controller = shallowRef<AbortController>()
const loading = computed(() => !!controller.value)
const error = ref('')

async function download() {
  if (loading.value) return
  error.value = ''
  controller.value = new AbortController()
  try {
    await downloadReportPdf(props.reportId, { signal: controller.value.signal })
  } catch (caught) {
    const exception = toError(caught)
    if (exception.name !== 'AbortError') error.value = `${exception.message}。可重试 PDF，或下载已归档的 HTML。`
  } finally {
    controller.value = undefined
  }
}
onDeactivated(() => controller.value?.abort())
onBeforeUnmount(() => controller.value?.abort())
</script>

<template>
  <span class="pdf-download" :class="{ 'pdf-download--compact': compact }">
    <NButton attr-type="button" :class="{ compact }" :text="compact" :loading="loading" :disabled="loading" @click="download">{{ loading ? '准备 PDF…' : '下载 PDF' }}</NButton>
    <span v-if="error" class="pdf-error" role="alert" :title="error">{{ error }}</span>
  </span>
</template>

<style scoped>
.pdf-download { display:inline-flex; flex-wrap:wrap; align-items:center; gap:var(--gap-compact); }
.pdf-download--compact { flex-wrap:nowrap; }
.pdf-download--compact .pdf-error { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.pdf-error { max-width:280px; color:rgb(var(--error-color)); font-size:var(--font-auxiliary); white-space:normal; }
</style>
