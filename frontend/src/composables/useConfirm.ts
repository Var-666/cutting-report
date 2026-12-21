import { inject, onBeforeUnmount, onDeactivated, type InjectionKey, type ShallowRef } from 'vue'

export interface ConfirmOptions {
  content: string
  title?: string
  type?: string
  positiveText?: string
  negativeText?: string
  closable?: boolean
  maskClosable?: boolean
}
export interface Confirmation extends ConfirmOptions { finish: (accepted: boolean) => void }
export const confirmationKey: InjectionKey<ShallowRef<Confirmation | undefined>> = Symbol('confirmation')

export function useConfirm() {
  const pending = inject(confirmationKey)
  if (!pending) throw new Error('确认操作需要工作区上下文')
  let current: Confirmation | undefined
  onBeforeUnmount(() => current?.finish(false))
  onDeactivated(() => current?.finish(false))
  return (input: string | ConfirmOptions): Promise<boolean> => {
    if (pending.value) return Promise.resolve(false)
    return new Promise(resolve => {
      current = {
        ...(typeof input === 'string' ? { content: input } : input),
        finish(accepted) {
          pending.value = undefined
          current = undefined
          resolve(accepted)
        },
      }
      pending.value = current
    })
  }
}
