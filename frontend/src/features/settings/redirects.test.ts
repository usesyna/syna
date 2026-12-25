import { describe, expect, it } from 'vitest'
import { oldAddress } from './redirects'

describe('the addresses of before Settings was one place', () => {
  it('lead the account pages to You, keeping their query', () => {
    expect(oldAddress('/account', {}, '')).toBe('/settings/you/profile')
    expect(oldAddress('/account/notifications', { section: 'notifications' }, '')).toBe(
      '/settings/you/notifications',
    )
    expect(oldAddress('/account/security', { section: 'security' }, '?setup=1&next=%2Fw%2Fa')).toBe(
      '/settings/you/security?setup=1&next=%2Fw%2Fa',
    )
    expect(oldAddress('/account/unknown', { section: 'unknown' }, '')).toBe('/settings/you/profile')
  })

  it('lead the workspace settings, People and a project tab to the workspace in Settings', () => {
    const acme = { workspace: 'acme' }
    expect(oldAddress('/w/acme/settings', acme, '')).toBe('/settings/w/acme/general')
    expect(oldAddress('/w/acme/settings/levels', { ...acme, section: 'levels' }, '')).toBe(
      '/settings/w/acme/people?open=ws.levels',
    )
    expect(oldAddress('/w/acme/people', acme, '')).toBe('/settings/w/acme/people')
    expect(oldAddress('/w/acme/p/atlas/settings', { ...acme, project: 'atlas' }, '')).toBe(
      '/settings/w/acme/p/atlas',
    )
    expect(oldAddress('/w/acme/settings/projects/atlas', { ...acme, project: 'atlas' }, '')).toBe(
      '/settings/w/acme/p/atlas',
    )
  })

  it('lead connecting an agent to Agents and apps, from the workspace it names', () => {
    expect(
      oldAddress('/w/acme/settings/agents', { workspace: 'acme', section: 'agents' }, ''),
    ).toBe('/settings/you/tokens/connect?workspace=acme')
    expect(oldAddress('/connect-agent', {}, '?workspace=acme')).toBe(
      '/settings/you/tokens/connect?workspace=acme',
    )
    expect(oldAddress('/connect-agent', {}, '')).toBe('/settings/you/tokens/connect')
  })

  it('lead the administration to the server', () => {
    expect(oldAddress('/admin', {}, '')).toBe('/settings/server/users')
    expect(oldAddress('/admin/usage', { section: 'usage' }, '')).toBe(
      '/settings/server/status?open=server.cost',
    )
    expect(oldAddress('/admin/appearance', { section: 'appearance' }, '')).toBe(
      '/settings/server/appearance',
    )
  })
})
