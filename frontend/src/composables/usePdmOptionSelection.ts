import { computed, ref } from 'vue'
import { useSearchMatcher } from './useSearchMatcher'

export function usePdmOptionSelection<T extends string>(props: {
  options: readonly { label: string; value: T }[]
  modelValue: readonly T[]
}, selectedFirst: () => boolean) {
  const search = ref('')
  const matches = useSearchMatcher(() => search.value)
  const selected = computed(() => new Set(props.modelValue))
  const selection = computed(() => props.options.filter(option => selected.value.has(option.value)))
  const filtered = computed(() => {
    const options = selectedFirst() && selection.value.length
      ? [...selection.value, ...props.options.filter(option => !selected.value.has(option.value))]
      : props.options
    return search.value ? options.filter(option => matches(option.label)) : options
  })
  function toggle(value: T) {
    return selected.value.has(value) ? props.modelValue.filter(item => item !== value) : [...props.modelValue, value]
  }
  return { search, filtered, selected, selection, toggle }
}
