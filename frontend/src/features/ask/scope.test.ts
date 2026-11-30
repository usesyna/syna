import { describe, expect, it } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import { scopeFromParams, scopeOf, scopeOfConversation, scopeParams, scopeRequest } from './scope'

const north = { id: 'w1', slug: 'north', name: 'North', role: 'viewer' } as Workspace
const south = { id: 'w2', slug: 'south', name: 'South', role: 'editor' } as Workspace
const release = { id: 'p1', slug: 'release', name: 'Release', workspace_id: 'w1' } as Project
const migration = { id: 'p2', slug: 'migration', name: 'Migration', workspace_id: 'w2' } as Project
const places = { workspaces: [north, south], projects: [release, migration] }
const read = (query: string, allByDefault = true) =>
  scopeFromParams(new URLSearchParams(query), places, north, allByDefault)

describe('ask scope', () => {
  it('defaults to every workspace, or to the one the sidebar shows', () => {
    expect(read('')).toEqual({ kind: 'all' })
    expect(read('', false)).toEqual({ kind: 'workspace', workspace: north })
    expect(read('scope=all', false)).toEqual({ kind: 'all' })
  })

  it('reads any readable workspace or project, without switching workspace', () => {
    expect(read('workspace=south')).toEqual({ kind: 'workspace', workspace: south })
    expect(read('workspace=south&project=migration')).toEqual({
      kind: 'project',
      workspace: south,
      project: migration,
    })
    // A project slug alone is one of the workspace in the address, as links made before say.
    expect(read('project=release')).toEqual({ kind: 'project', workspace: north, project: release })
    expect(read('project=migration')).toBeNull()
    expect(read('project_id=p2')).toEqual({ kind: 'project', workspace: south, project: migration })
    expect(read('workspace_id=w2')).toEqual({ kind: 'workspace', workspace: south })
    expect(read('workspace_id=w2&project_id=p2')).toEqual({
      kind: 'project',
      workspace: south,
      project: migration,
    })
  })

  it('never names a workspace or project the person does not read', () => {
    expect(read('workspace=elsewhere')).toBeNull()
    expect(read('workspace_id=w9')).toBeNull()
    // The parts of a scope must belong together.
    expect(read('workspace=north&project_id=p2')).toBeNull()
    expect(read('workspace_id=w1&project_id=p2')).toBeNull()
    expect(read('project_id=p9')).toBeNull()
    // Named both by slug and by ID, they must be the same project.
    expect(read('project=gone&project_id=p1')).toBeNull()
    expect(read('workspace=south&project=gone&project_id=p2')).toBeNull()
    expect(read('project=release&project_id=p2')).toBeNull()
    expect(read('project=release&project_id=p1')).toEqual({
      kind: 'project',
      workspace: north,
      project: release,
    })
    // Empty or contradictory parts never fall back to a default or to every workspace.
    expect(read('project=')).toBeNull()
    expect(read('workspace=&project=release')).toBeNull()
    expect(read('scope=all&workspace=south')).toBeNull()
    expect(read('scope=all&project_id=p2')).toBeNull()
    expect(read('scope=everything')).toBeNull()
    expect(read('scope=')).toBeNull()
    expect(scopeOfConversation({ workspace_id: 'w9', project_id: null }, places)).toBeNull()
  })

  it('writes the scope back to the address and into the request', () => {
    const project = { kind: 'project', workspace: south, project: migration } as const
    const written = scopeParams(new URLSearchParams('project_id=p1&q=hi'), project)
    expect(written.toString()).toBe('q=hi&workspace=south&project=migration')
    expect(read(written.toString())).toEqual(project)
    expect(scopeParams(new URLSearchParams('workspace=south'), { kind: 'all' }).toString()).toBe(
      'scope=all',
    )
    expect(scopeRequest(project)).toEqual({ workspace_id: 'w2', project_id: 'p2' })
    expect(scopeRequest({ kind: 'workspace', workspace: south })).toEqual({ workspace_id: 'w2' })
    expect(scopeRequest({ kind: 'all' })).toEqual({})
  })

  it('keeps the scope of a saved conversation', () => {
    expect(scopeOfConversation({ workspace_id: null, project_id: null }, places)).toEqual({
      kind: 'all',
    })
    expect(scopeOfConversation({ workspace_id: 'w2', project_id: 'p2' }, places)).toEqual({
      kind: 'project',
      workspace: south,
      project: migration,
    })
  })
})

describe('scope of ids', () => {
  it('refuses a project named with a workspace it does not belong to', () => {
    expect(scopeOf(places, 'w1', 'p2')).toBeNull()
    expect(scopeOf(places, 'w2', 'p2')).toEqual({
      kind: 'project',
      workspace: south,
      project: migration,
    })
    expect(scopeOf(places, null, 'p2')).toEqual({
      kind: 'project',
      workspace: south,
      project: migration,
    })
  })
})
