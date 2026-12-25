import { afterEach, expect, it, vi } from 'vitest'
import { readEvents, startOfDay } from './events'

afterEach(() => vi.unstubAllGlobals())

it('asks for a family of actions at once, with the last day of the range included', async () => {
  let asked = new URLSearchParams()
  vi.stubGlobal('fetch', async (request: Request) => {
    asked = new URL(request.url).searchParams
    return Response.json({ items: [], next_cursor: null })
  })
  const filters = { actions: ['a.one', 'a.two'], actor: '', from: '2026-11-17', to: '2026-11-18' }
  await readEvents({ kind: 'instance' }, filters, null)
  expect(asked.getAll('action')).toEqual(['a.one', 'a.two'])
  expect(asked.get('since')).toBe(startOfDay('2026-11-17'))
  expect(asked.get('until')).toBe(startOfDay('2026-11-19'))
})
