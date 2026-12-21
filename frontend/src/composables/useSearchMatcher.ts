import { useFilter } from 'reka-ui'
import { computed } from 'vue'

export function useSearchMatcher(search: () => string) {
  const { contains } = useFilter({ sensitivity: 'base' })
  const terms = computed(() => search().trim().split(/\s+/).filter(Boolean))
  return (text: string) => terms.value.every(term => contains(text, term))
}
