import createClient from 'openapi-fetch'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { paths } from '@/api/schema'

const publicApi = createClient<paths>({ baseUrl: window.location.origin, credentials: 'omit' })
const form = '/api/v1/databases/{database_id}/forms/{view_id}'
const publicForm = '/api/v1/public/forms/{token}'
const internalForm = '/api/v1/database-forms/{view_id}'
const params = (database_id: string, view_id: string) => ({ path: { database_id, view_id } })

export const formKey = (database: string, view: string) => ['database-form', database, view]
export const readFormSettings = (database: string, view: string) =>
  unwrap(api.GET(form, { params: params(database, view) }))
export const saveForm = (database: string, view: string, body: Schemas['FormSettings']) =>
  unwrap(api.PUT(form, { params: params(database, view), body }))
export const setFormAccepting = (database: string, view: string, enabled: boolean) =>
  unwrap(api.PATCH(`${form}/accepting`, { params: params(database, view), body: { enabled } }))
export const previewForm = (database: string, view: string) =>
  unwrap(api.GET(`${form}/public-preview`, { params: params(database, view) }))
export const publishForm = (database: string, view: string, digest: string) =>
  unwrap(
    api.POST(`${form}/public-link`, {
      params: params(database, view),
      body: { confirm: true, digest },
    }),
  )
export const revokeForm = (database: string, view: string) =>
  unwrap(api.DELETE(`${form}/public-link`, { params: params(database, view) }))

export const readPublicForm = (token: string) =>
  unwrap(publicApi.GET(publicForm, { params: { path: { token } } }))
export const submitPublicForm = (token: string, values: Record<string, unknown>) =>
  unwrap(
    publicApi.POST(`${publicForm}/submissions`, {
      params: { path: { token } },
      body: { values },
    }),
  )
export const readInternalForm = (view_id: string) =>
  unwrap(api.GET(internalForm, { params: { path: { view_id } } }))
export const submitInternalForm = (view_id: string, values: Record<string, unknown>) =>
  unwrap(
    api.POST(`${internalForm}/submissions`, {
      params: { path: { view_id } },
      body: { values },
    }),
  )
