<script setup lang="ts">
import { RouterView } from 'vue-router'
import { Button } from '@/components/ui/button'
import { Moon, Sun } from '@lucide/vue'
import projectLogo from '../assets/project-logo.png'
import DeviceSwitcher from '@/components/common/DeviceSwitcher.vue'
import { useThemeStore } from '@/store/modules/theme'
import { deviceSelection } from '../state/devices'
import { session } from '../state/session'
import { logout } from '../router'

const theme = useThemeStore()
</script>

<template>
  <div class="worker-shell flex h-dvh flex-col">
    <a class="skip-link" href="#worker-main">跳到主要内容</a>
    <header class="flex flex-wrap items-center gap-3 border-b px-4 py-3">
      <img :src="projectLogo" alt="" class="size-8" /><strong class="mr-auto">工人任务确认系统</strong>
      <DeviceSwitcher /><span>{{ session.user?.display_name }}</span>
      <Button variant="ghost" size="icon-sm" aria-label="切换明暗模式" @click="theme.mode = theme.darkMode ? 'light' : 'dark'"><Sun v-if="theme.darkMode" /><Moon v-else /></Button>
      <Button variant="outline" size="sm" @click="logout">退出登录</Button>
    </header>
    <main id="worker-main" tabindex="-1" class="worker-main m-0 w-full min-w-0 overflow-auto p-4"><RouterView v-if="deviceSelection.ready" :key="deviceSelection.id" /></main>
  </div>
</template>
