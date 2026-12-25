<script setup lang="ts">
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { Field, FieldLabel } from '@/components/ui/field'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import ActionInput from '@/components/common/ActionInput.vue'
import type { User } from '../types/auth'

import { toError } from '../utils/errors'
import { computed, nextTick, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { completeAuthentication, roleHome, session } from '../state/session'
import { bootstrapAccount, loginAccount } from '../api/auth.ts'
import loginIllustration from '../assets/login-illustration.png'
import projectLogo from '../assets/project-logo.png'

const route = useRoute()
const router = useRouter()
const ssoErrors = new Map([
  ['disabled', '统一登录尚未启用，请使用账号密码登录。'],
  ['unavailable', '统一认证服务暂时不可用，请重试或使用账号密码登录。'],
  ['busy', '统一登录请求过多，请稍后重试。'],
  ['state', '登录请求已过期或与当前浏览器不符，请重新登录。'],
  ['denied', '统一认证未完成，请重新登录。'],
  ['token', '统一认证结果验证失败，请联系管理员。'],
  ['account', '认证身份未关联有效的本站账号，请联系管理员核实。'],
])
const ssoError = computed(() => typeof route.query.sso_error === 'string'
  ? ssoErrors.get(route.query.sso_error) ?? '统一登录失败，请重新登录。'
  : '')

async function authenticated(user: User) {
  await completeAuthentication(user)
  const redirect = typeof route.query.redirect === 'string'
    && route.query.redirect.startsWith('/')
    && !route.query.redirect.startsWith('//')
    ? route.query.redirect
    : roleHome(user.role)
  await router.replace(redirect)
}

const loading = ref(false)
const error = ref('')
const errorElement = ref<InstanceType<typeof FeedbackAlert> | null>(null)
const form = reactive({ username: '', display_name: '', password: '' })

async function submit() {
  if (loading.value) return
  form.username = form.username.trim()
  form.display_name = form.display_name.trim()
  loading.value = true
  error.value = ''
  try {
    let result
    if (session.setupRequired) {
      result = await bootstrapAccount(form)
    } else {
      result = await loginAccount({
        username: form.username,
        password: form.password,
      })
    }
    await authenticated(result.user)
  } catch (caught) {
    const exception = toError(caught)
    error.value = exception.message
    await nextTick()
    errorElement.value?.$el.focus()
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-page grid min-h-svh w-full bg-background text-foreground lg:grid-cols-2">
    <div class="hidden min-w-0 items-center justify-center border-r border-border p-10 lg:flex">
      <img class="max-h-[80svh] w-full max-w-[720px] object-contain dark:rounded-xl" :src="loginIllustration" alt="" width="2048" height="2048" />
    </div>
    <section class="flex min-w-0 flex-col gap-8 p-6 sm:p-10">
      <div class="flex items-center justify-center gap-2.5 text-base font-semibold lg:justify-start">
        <img class="size-9 shrink-0 object-contain" :src="projectLogo" alt="" width="36" height="36" />
        切割生产智能产报系统
      </div>
      <form class="m-auto grid w-full max-w-sm min-w-0 gap-5 sm:pb-16" :aria-busy="loading" @submit.prevent="submit">
        <h1 class="mb-1 text-2xl font-semibold tracking-tight">{{ session.setupRequired ? '初始化管理员' : '系统登录' }}</h1>
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">{{ !session.setupRequired && session.workerDatabaseAuthEnabled ? '集团工号 / 管理员账号' : '管理员账号' }}</FieldLabel>
          <Input :id="controlId" v-model="form.username" name="username" autocapitalize="none" :readonly="loading" :minlength="session.setupRequired ? 2 : 1" autocomplete="username" :spellcheck="false" required :maxlength="64" />
        </Field>
        <Field v-if="session.setupRequired" v-slot="{ controlId }">
          <FieldLabel :for="controlId">显示姓名</FieldLabel>
          <Input :id="controlId" v-model="form.display_name" name="display_name" autocomplete="name" required :maxlength="64" />
        </Field>
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">{{ session.setupRequired ? '密码（至少 8 位）' : '密码' }}</FieldLabel>
          <ActionInput :id="controlId" v-model="form.password" type="password" name="password" :readonly="loading" :minlength="session.setupRequired ? 8 : 1" :autocomplete="session.setupRequired ? 'new-password' : 'current-password'" required :maxlength="128" />
        </Field>
        <FeedbackAlert v-if="error" ref="errorElement" tabindex="-1" severity="error">{{ error }}，请检查账号和密码后重试。</FeedbackAlert>
        <FeedbackAlert v-if="ssoError && !session.setupRequired" severity="error">{{ ssoError }}</FeedbackAlert>
        <Button class="w-full" type="submit" :loading="loading" :disabled="loading">{{ loading ? '正在提交' : session.setupRequired ? '创建并登录' : '登录' }}</Button>
      </form>
    </section>
  </main>
</template>
