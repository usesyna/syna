import { describe, expect, it } from 'vitest'
import type { Role } from '@/api/hooks'
import type { Connection } from './api'
import { sourcePaths } from './paths'
import { connectionGroups, connectionPath, isFailing, sourcesTab, waitingIn } from './scope'

function connection(
  overrides: Partial<Connection> = {},
  health: Partial<Connection['health']> = {},
) {
  return {
    id: 'c1',
    workspace_id: 'w1',
    project_id: 'p1',
    level_rank: 10,
    private: false,
    scope: 'shared',
    owner_id: null,
    created_by_id: 'u1',
    connector: 'github',
    connector_name: 'GitHub',
    capabilities: ['actions', 'discovery', 'pull', 'webhook'],
    name: 'Repos',
    config: {},
    secrets: {},
    state: 'active',
    sync_interval_minutes: 60,
    webhook_url: null,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
    ...overrides,
    health: {
      sentence: 'Up to date.',
      sentence_code: 'connection.health.up_to_date',
      sentence_params: {},
      running: false,
      last_success_at: '2026-11-17T00:00:00Z',
      next_sync_at: null,
      consecutive_failures: 0,
      problem: null,
      item_count: 3,
      ...health,
    },
  } satisfies Connection
}

const company = (role: Role) => ({
  kind: 'company' as const,
  role,
  role_needed: { personal_sources: 'editor' as const },
})
const support = { id: 'p1', slug: 'support', role: 'editor' as Role }
const sales = { id: 'p2', slug: 'sales', role: 'viewer' as Role }

describe('the addresses of sources', () => {
  it('lives under the project, or under "All projects" without one', () => {
    expect(sourcePaths.list('acme', 'support')).toBe('/w/acme/p/support/sources')
    expect(sourcePaths.list('acme')).toBe('/w/acme/sources')
    expect(sourcePaths.catalogue('acme', 'support')).toBe('/w/acme/p/support/sources/new')
    expect(sourcePaths.catalogue('acme')).toBe('/w/acme/sources/new')
    expect(sourcePaths.setup('acme', 'jira', 'support')).toBe('/w/acme/p/support/sources/new/jira')
    expect(sourcePaths.connection('acme', 'c1', 'support', 'settings')).toBe(
      '/w/acme/p/support/sources/c1?tab=settings',
    )
  })

  it('opens a connection under the project it imports into', () => {
    const projects = [support, sales]
    expect(connectionPath('acme', connection(), projects)).toBe('/w/acme/p/support/sources/c1')
    expect(connectionPath('acme', connection({ project_id: 'p2' }), projects)).toBe(
      '/w/acme/p/sales/sources/c1',
    )
    expect(
      connectionPath('acme', connection({ connector: 'jira' }), projects, { draft: true }),
    ).toBe('/w/acme/p/support/sources/new/jira?draft=c1')
  })

  it('falls back to the workspace address when the project is not one the person names', () => {
    expect(connectionPath('acme', connection({ project_id: 'gone' }), [support])).toBe(
      '/w/acme/sources/c1',
    )
  })
})

describe('the Sources tab', () => {
  it('needs attention only for a stopped or failing source', () => {
    expect(isFailing(connection({ state: 'error' }))).toBe(true)
    expect(isFailing(connection({}, { consecutive_failures: 2 }))).toBe(true)
    expect(isFailing(connection())).toBe(false)
    expect(isFailing(connection({ state: 'paused' }))).toBe(false)
    expect(isFailing(connection({ state: 'draft' }))).toBe(false)
  })

  it('shows to whoever may add a source to the project, even before the first one', () => {
    expect(sourcesTab(company('editor'), [], [support], support)).toEqual({
      shown: true,
      attention: false,
      failing: false,
      sorting: 0,
      canAdd: true,
    })
  })

  it('shows to a reader only the sources they can see, and marks a failing one', () => {
    const failing = connection({ project_id: 'p2', state: 'error' })
    expect(sourcesTab(company('viewer'), [], [sales], sales).shown).toBe(false)
    expect(sourcesTab(company('viewer'), [failing], [sales], sales)).toEqual({
      shown: true,
      attention: true,
      failing: true,
      sorting: 0,
      canAdd: false,
    })
    // A source of another project neither shows the tab nor marks it.
    expect(sourcesTab(company('viewer'), [connection({ state: 'error' })], [sales], sales)).toEqual(
      { shown: false, attention: false, failing: false, sorting: 0, canAdd: false },
    )
  })

  it('spans every project on "All projects"', () => {
    const failing = connection({ project_id: 'p2', state: 'error' })
    expect(sourcesTab(company('viewer'), [failing], [support, sales])).toEqual({
      shown: true,
      attention: true,
      failing: true,
      sorting: 0,
      canAdd: false,
    })
    expect(sourcesTab(company('editor'), [], [support, sales]).canAdd).toBe(true)
    expect(sourcesTab(company('editor'), [], [sales]).canAdd).toBe(false)
  })
})

describe('what waits to be sorted', () => {
  const counts = {
    items: [
      { workspace_id: 'w1', connection_id: 'c1', count: 240 },
      { workspace_id: 'w1', connection_id: 'instance', count: 2 },
      { workspace_id: 'w2', connection_id: 'c1', count: 5 },
    ],
    rules: [],
  }

  it('counts in full, by source, what waits in the workspace', () => {
    expect(waitingIn(counts, 'w1')).toEqual(
      new Map([
        ['c1', 240],
        ['instance', 2],
      ]),
    )
    expect(waitingIn(undefined, 'w1').size).toBe(0)
  })

  it('marks the tab of the project whose source has items to sort', () => {
    const source = connection({ project_id: 'p2' })
    const waiting = waitingIn(counts, 'w1')
    expect(sourcesTab(company('admin'), [source], [sales], sales, waiting)).toMatchObject({
      attention: true,
      sorting: 240,
    })
    expect(sourcesTab(company('admin'), [source], [support], support, waiting).attention).toBe(
      false,
    )
    expect(sourcesTab(company('admin'), [source], [sales], sales).attention).toBe(false)
    // On "All projects", what any source sent here.
    expect(sourcesTab(company('admin'), [], [sales], undefined, waitingIn(counts, 'w1'))).toEqual({
      shown: true,
      attention: true,
      failing: false,
      sorting: 242,
      canAdd: false,
    })
  })
})

describe('connectionGroups', () => {
  it('keeps the sources of the whole instance in a group of their own', () => {
    const groups = connectionGroups([
      { id: 'a', scope: 'shared' as const },
      { id: 'b', scope: 'instance' as const },
      { id: 'c', scope: 'personal' as const },
    ])
    expect(groups.instance.map((item) => item.id)).toEqual(['b'])
    expect(groups.shared.map((item) => item.id)).toEqual(['a'])
    expect(groups.personal.map((item) => item.id)).toEqual(['c'])
  })
})
