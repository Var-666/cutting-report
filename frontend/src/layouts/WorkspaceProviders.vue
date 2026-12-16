<script setup lang="ts">
import { defineComponent, onUnmounted } from 'vue'
import { NDialogProvider, NMessageProvider, useMessage } from 'naive-ui'

const Messages = defineComponent({ setup() {
  window.$message = useMessage()
  onUnmounted(() => { delete window.$message })
  return () => null
} })
</script>

<template>
  <NDialogProvider><NMessageProvider><Messages /><slot /></NMessageProvider></NDialogProvider>
</template>
