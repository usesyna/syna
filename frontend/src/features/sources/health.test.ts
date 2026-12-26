import { describe, expect, it } from 'vitest'
import { creatableScopes, canManage } from './access'
import { isBusy, pollDelay } from './api'
import type { Connection } from './api'
import { guideLink, guideOf, guideVariant, irrelevantFields } from './connectors'
import { abilities, healthKind, needsAttention, pauseReason, sortConnections } from './health'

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

describe('healthKind', () => {
  it('follows the state first, then what the last runs say', () => {
    expect(healthKind(connection({ state: 'draft' }))).toBe('draft')
    expect(healthKind(connection({ state: 'error' }))).toBe('stopped')
    expect(healthKind(connection({ state: 'paused' }))).toBe('paused')
    expect(healthKind(connection({ state: 'disabled' }))).toBe('removing')
    expect(healthKind(connection({}, { running: true }))).toBe('running')
    expect(healthKind(connection({}, { consecutive_failures: 2 }))).toBe('failing')
    expect(healthKind(connection({}, { last_success_at: null }))).toBe('waiting')
    expect(healthKind(connection({ capabilities: ['webhook'] }, { last_success_at: null }))).toBe(
      'live',
    )
    expect(healthKind(connection())).toBe('ok')
  })

  it('puts what needs a person first', () => {
    const sorted = sortConnections([
      connection({ id: 'a', name: 'Alpha' }),
      connection({ id: 'b', name: 'Beta', state: 'draft' }),
      connection({ id: 'c', name: 'Gamma', state: 'error' }),
    ])
    expect(sorted.map((item) => item.id)).toEqual(['c', 'b', 'a'])
    expect(needsAttention(sorted[0]!)).toBe(true)
  })

  it('tells a pause asked by a person from one with a reason', () => {
    const manual = connection(
      { state: 'paused' },
      { sentence: 'Paused: nothing is imported until someone resumes it.' },
    )
    const owner = connection({ state: 'paused' }, { sentence: 'Paused: its owner left.' })
    expect(pauseReason(manual)).toBeNull()
    expect(pauseReason(owner)).toBe('Paused: its owner left.')
  })
})

describe('abilities', () => {
  it('offers what the API accepts in each state', () => {
    expect(abilities(connection())).toMatchObject({ sync: true, pause: true, retry: false })
    expect(abilities(connection({}, { running: true })).sync).toBe(false)
    expect(abilities(connection({ capabilities: ['webhook'] })).sync).toBe(false)
    expect(abilities(connection({ state: 'error' }))).toMatchObject({ retry: true, pause: true })
    expect(abilities(connection({ state: 'paused' }))).toMatchObject({ resume: true, pause: false })
    expect(abilities(connection({ state: 'draft' })).continueSetup).toBe(true)
  })
})

describe('access', () => {
  it('lets admins manage shared connections and owners their own', () => {
    const viewer = { kind: 'company', userId: 'u1' }
    expect(canManage(connection(), { ...viewer, role: 'admin' })).toBe(true)
    expect(canManage(connection(), { ...viewer, role: 'editor' })).toBe(false)
    const mine = connection({ scope: 'personal', owner_id: 'u1' })
    expect(canManage(mine, { ...viewer, role: 'editor' })).toBe(true)
    expect(canManage(mine, { ...viewer, role: 'viewer' })).toBe(false)
    expect(canManage(mine, { ...viewer, userId: 'u2', role: 'owner' })).toBe(false)
  })

  it('lets the instance admins who receive an instance connection manage it', () => {
    const instance = connection({ scope: 'instance', project_id: null, level_rank: null })
    expect(canManage(instance, { kind: 'company', userId: 'u1', role: 'viewer' })).toBe(true)
  })

  it('offers the kinds of connection a role may create', () => {
    const role_needed = { personal_sources: 'editor' as const }
    expect(creatableScopes({ role: 'owner', kind: 'company', role_needed })).toEqual([
      'shared',
      'personal',
    ])
    expect(creatableScopes({ role: 'editor', kind: 'company', role_needed })).toEqual(['personal'])
    expect(creatableScopes({ role: 'viewer', kind: 'company', role_needed })).toEqual([])
    expect(creatableScopes({ role: 'owner', kind: 'personal', role_needed })).toEqual(['personal'])
    // The workspace may keep it for some, or for nobody.
    const off = { role_needed: { personal_sources: null } }
    expect(creatableScopes({ role: 'owner', kind: 'company', ...off })).toEqual(['shared'])
    expect(creatableScopes({ role: 'editor', kind: 'company', ...off })).toEqual([])
  })
})

describe('polling', () => {
  it('backs off while something runs, up to fifteen seconds', () => {
    expect(pollDelay(0)).toBe(2000)
    expect(pollDelay(1)).toBe(3000)
    expect(pollDelay(20)).toBe(15_000)
  })

  it('watches a running import and a first one still to come', () => {
    expect(isBusy(connection({}, { running: true }))).toBe(true)
    expect(isBusy(connection({}, { last_success_at: null }))).toBe(true)
    expect(isBusy(connection())).toBe(false)
    expect(isBusy(connection({ capabilities: ['webhook'] }, { last_success_at: null }))).toBe(false)
  })
})

describe('guides', () => {
  it('pick the steps of the sign-in method or provider', () => {
    const drive = guideOf('google_drive')!
    expect(guideVariant(drive, {})).toBe('service_account')
    expect(guideVariant(drive, { auth: 'oauth' })).toBe('oauth')
    expect(guideLink(drive, 'oauth')).toContain('oauthplayground')
    expect(guideLink(drive, 'service_account')).toContain('console.cloud.google.com')
    expect(guideVariant(guideOf('github')!, { auth: 'oauth' })).toBe('default')
    expect(guideOf('unknown')).toBeUndefined()
  })

  it('hide what belongs to the other sign-in method', () => {
    expect(irrelevantFields('gmail', { auth: 'oauth' })).toEqual([
      'impersonate',
      'service_account_json',
    ])
    expect(irrelevantFields('google_drive', {})).toEqual([
      'client_id',
      'client_secret',
      'refresh_token',
    ])
    expect(irrelevantFields('github', {})).toEqual([])
  })
})
