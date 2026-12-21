<script setup lang="ts">
import { ref } from 'vue'
import { useEventListener } from '@vueuse/core'
import { useRouter } from 'vue-router'
import { Moon, Search, Sun } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { useRouteStore } from '@/store/modules/route'
import { useThemeStore } from '@/store/modules/theme'
import { $t } from '@/locales'

const search = ref(false)
const theme = useThemeStore()
const routes = useRouteStore()
const router = useRouter()
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K'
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
  <Button variant="ghost" size="sm" class="h-8 gap-2 border bg-card px-2 text-xs text-muted-foreground"
    :aria-label="$t('common.search')" aria-keyshortcuts="Control+K Meta+K" aria-haspopup="dialog" :aria-expanded="search" @click="search = true">
    <Search class="size-3.5" />
    <span class="hidden lg:inline">{{ $t('common.search') }}</span>
    <kbd class="hidden border-l pl-2 font-sans text-[11px] font-medium leading-[14px] tracking-[.02em] uppercase lg:inline">{{ shortcut }}</kbd>
  </Button>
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
  <Button variant="ghost" size="icon-sm" :title="theme.darkMode ? '切换到浅色模式' : '切换到深色模式'" :aria-label="theme.darkMode ? '切换到浅色模式' : '切换到深色模式'" @click="theme.mode = theme.darkMode ? 'light' : 'dark'">
    <Sun v-if="theme.darkMode" /><Moon v-else />
  </Button>
</template>
