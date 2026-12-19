import createClient from 'openapi-fetch'
import type { paths } from './schema'

// Types in ./schema.d.ts are generated from the backend's OpenAPI spec: `npm run gen:api`.
// In dev, Vite proxies /api to the backend, so the default base URL is same-origin.
export function createApiClient(options: { baseUrl?: string; fetch?: typeof fetch } = {}) {
  return createClient<paths>({
    baseUrl: options.baseUrl ?? import.meta.env.VITE_API_BASE_URL ?? '',
    fetch: options.fetch,
  })
}

export const api = createApiClient()
export type ApiClient = ReturnType<typeof createApiClient>
