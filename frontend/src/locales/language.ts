import { ref } from 'vue'
import { localStg } from '@/utils/storage'

export const language = ref<App.I18n.LangType>(localStg.get('lang') || 'zh-CN')
