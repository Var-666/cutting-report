<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { RouterView } from 'vue-router'
import { ConfigProvider } from 'reka-ui'
import { Button } from '@/components/ui/button'
import { language } from './locales/language'
import { loadSession, session } from './state/session'
import { useThemeStore } from './store/modules/theme'

useThemeStore()
const WorkspaceProviders = defineAsyncComponent(() => import('./layouts/WorkspaceProviders.vue'))
</script>

<template>
  <ConfigProvider :locale="language">
    <div v-if="!session.ready" class="auth-loading" role="status" aria-live="polite">正在检查登录状态…</div>
    <div v-else-if="session.error && !session.user" class="auth-loading auth-failed" role="alert">
      <strong>系统初始化失败</strong><span>{{ session.error }}</span><Button @click="loadSession({ force: true })">重新连接</Button>
    </div>
    <WorkspaceProviders v-else-if="$route.meta.role"><RouterView /></WorkspaceProviders>
    <RouterView v-else />
  </ConfigProvider>
</template>
