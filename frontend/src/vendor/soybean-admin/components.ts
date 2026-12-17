import type { App } from 'vue'
import { h } from 'vue'
import { Icon } from '@iconify/vue/offline'
import { icons } from './icons.ts'
import { NBadge, NButton, NCheckbox, NColorPicker, NDivider, NDrawer, NDrawerContent, NInput, NInputNumber, NMenu, NSelect, NSwitch, NTab, NTabs, NTooltip, NModal, NEmpty, NInputGroup, NScrollbar, NDropdown } from 'naive-ui'
import SvgIcon from '../../components/common/SvgIcon.vue'
import IconTooltip from '../../components/common/IconTooltip.vue'
import DarkModeContainer from '../../components/common/DarkModeContainer.vue'
import ButtonIcon from '../../components/common/ButtonIcon.vue'
import MenuToggler from '../../components/common/MenuToggler.vue'
import PinToggler from '../../components/common/PinToggler.vue'

const components = {
  NBadge, NButton, NCheckbox, NColorPicker, NDivider, NDrawer,
  NDrawerContent, NInput, NInputNumber, NMenu, NSelect, NSwitch,
  NTab, NTabs, NTooltip, NModal, NEmpty, NInputGroup,
  NScrollbar, NDropdown, SvgIcon, IconTooltip, DarkModeContainer, ButtonIcon,
  MenuToggler, PinToggler,
}
export type SoybeanComponents = typeof components

export function setupSoybeanComponents(app: App) {
  for (const [name, icon] of Object.entries({ 'icon-uil-search': 'search', 'icon-mdi-keyboard-return': 'return', 'icon-mdi-arrow-up-thin': 'up', 'icon-mdi-arrow-down-thin': 'down', 'icon-mdi-keyboard-esc': 'escape', 'icon-ant-design-enter-outlined': 'return' })) app.component(name, { render: () => h(Icon, { icon: icons[icon] }) })
  for (const [name, component] of Object.entries(components)) app.component(name, component)
}
