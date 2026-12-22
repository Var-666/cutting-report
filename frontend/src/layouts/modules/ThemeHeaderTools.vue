<script setup lang="ts">
import { useEventListener } from '@vueuse/core'
import { useRouter } from 'vue-router'
import { Moon, Sun } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { useRouteStore } from '@/store/modules/route'
import { useThemeStore } from '@/store/modules/theme'

const search = defineModel<boolean>('open', { default: false })
const theme = useThemeStore()
const routes = useRouteStore()
const router = useRouter()
useEventListener(window, 'keydown', (event) => {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey
    || !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'k') return
  if (!search.value && document.querySelector('[role="dialog"], [role="alertdialog"]')) return
  event.preventDefault()
  if (!event.repeat) search.value = !search.value
})
async function navigate(path: string) {
  if (!await router.push(path)) search.value = false
}
</script>
<template>
  <CommandDialog v-model:open="search" title="搜索页面" description="输入页面或产线名称">
    <CommandInput class="pr-9" placeholder="搜索页面或产线" aria-label="搜索页面或产线" />
    <CommandList class="max-h-[min(54dvh,360px)] px-1 py-1">
      <CommandEmpty>未找到匹配的页面或产线</CommandEmpty>
      <CommandGroup>
        <CommandItem class="cursor-pointer rounded-md px-3 py-2" v-for="item in routes.searchMenus" :key="item.routePath" :value="item.routePath" :text-value="item.label" @select="navigate(item.routePath)">
          <component :is="item.icon" v-if="item.icon" />{{ item.label }}
        </CommandItem>
      </CommandGroup>
    </CommandList>
    <footer class="flex items-center justify-end gap-4 border-t bg-muted/50 px-4 py-2 text-xs text-muted-foreground">
      <span>↑ ↓ 选择</span><span>Enter 打开</span><span>Esc 关闭</span>
    </footer>
  </CommandDialog>
  <Button variant="ghost" size="icon-sm" class="text-muted-foreground hover:text-foreground" :title="theme.darkMode ? '切换到浅色模式' : '切换到深色模式'" :aria-label="theme.darkMode ? '切换到浅色模式' : '切换到深色模式'" @click="theme.mode = theme.darkMode ? 'light' : 'dark'">
    <Sun v-if="theme.darkMode" /><Moon v-else />
  </Button>
</template>
