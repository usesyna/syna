import { QueryClient } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { preloadInitialQueries } from './initialQueries'

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

/** The homes asked for when the app starts at an address: a workspace, or null for them all. */
async function homesAskedAt(pathname: string) {
  const homes: (string | null)[] = []
  const space = (id: string, kind: string) => ({ id, slug: id, kind, role: 'owner' })
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith('/auth/me'))
      return Response.json({
        user: { id: 'ada' },
        workspaces: [space('ada', 'personal'), space('studio', 'company')],
      })
    if (url.pathname.endsWith('/me/home')) homes.push(url.searchParams.get('workspace_id'))
    return Response.json({})
  })
  const client = new QueryClient()
  preloadInitialQueries(client, pathname, true)
  await vi.waitFor(() => expect(homes).not.toHaveLength(0))
  await vi.waitFor(() => expect(client.isFetching()).toBe(0))
  client.clear()
  return homes
}

it('asks for one home when the app starts, the one in view', async () => {
  expect(await homesAskedAt('/w/studio')).toEqual([null])
  localStorage.setItem('syna.sidebar.mode.ada', 'solo')
  expect(await homesAskedAt('/w/studio')).toEqual(['studio'])
})

it('asks for home at once where the root address leads', async () => {
  localStorage.setItem('syna.sidebar.mode.ada', 'solo')
  expect(await homesAskedAt('/')).toEqual(['studio'])
})
