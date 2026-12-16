import { QueryClient } from '@tanstack/vue-query'

// A server snapshot has its own freshness and retry policy. Reconnecting must
// never replay a dispatch, confirmation or email delivery.
export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        gcTime: 0, retry: false, networkMode: 'always', refetchOnWindowFocus: false,
        refetchOnReconnect: false, structuralSharing: false,
      },
      mutations: { retry: false, networkMode: 'always', gcTime: 0 },
    },
  })
}

export const queryClient = createQueryClient()
