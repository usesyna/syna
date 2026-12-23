import { api, unwrap } from '@/api/client'

/** Looks an address up with the service of the instance: only when a person asks. */
export function searchPlaces(databaseId: string, query: string, language: string) {
  return unwrap(
    api.GET('/api/v1/databases/{database_id}/places', {
      params: {
        path: { database_id: databaseId },
        query: { query, language: language.slice(0, 2) },
      },
    }),
  )
}
