import { expect, it } from 'vitest'
import { mayDo } from './hooks'
import type { Action, Role } from './hooks'

it('follows who the workspace lets do something', () => {
  const role_needed = { export: 'admin', guests: null } as const
  expect(mayDo({ role: 'editor', role_needed }, 'export')).toBe(false)
  expect(mayDo({ role: 'editor', role_needed }, 'export', 'admin')).toBe(true)
  expect(mayDo({ role: 'owner', role_needed }, 'guests')).toBe(false)
})

it('goes by the role alone with a server that does not say who may', () => {
  const may = (role: Role, action: Action) => mayDo({ role, guests: 'managers' }, action)
  for (const action of ['export', 'connect_apps'] as const) expect(may('guest', action)).toBe(true)
  for (const action of ['personal_sources', 'public_links'] as const) {
    expect(may('viewer', action)).toBe(false)
    expect(may('editor', action)).toBe(true)
  }
  for (const action of ['create_projects', 'create_agents'] as const) {
    expect(may('editor', action)).toBe(false)
    expect(may('admin', action)).toBe(true)
  }
  expect(may('guest', 'guests')).toBe(false)
  expect(may('viewer', 'guests')).toBe(true)
  expect(mayDo({ role: 'viewer', guests: 'admins' }, 'guests')).toBe(false)
  expect(mayDo({ role: 'owner', guests: 'off' }, 'guests')).toBe(false)
  expect(mayDo({ role: 'owner', guests: null }, 'guests')).toBe(false)
})
