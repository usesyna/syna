import { describe, expect, it } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import {
  projectAccess,
  searchIndex,
  searchSettings,
  settingsPlace,
  shortcutTarget,
  showsProjects,
  workspaceAccess,
  workspaceSections,
} from './registry'
import type { SearchNames } from './registry'
import { projectLists, recentFirst, recentProjectsOf } from './SettingsIndex'

function workspace(slug: string, role: Workspace['role'], kind: Workspace['kind'] = 'company') {
  return {
    id: `id-${slug}`,
    slug,
    name: slug[0]!.toUpperCase() + slug.slice(1),
    role,
    kind,
  } as Workspace
}

function project(slug: string, role: Project['role'], name = slug) {
  return { id: `p-${slug}`, slug, name, role, icon: null } as Project
}

const names: SearchNames = {
  you: (section) => ({ appearance: 'Appearance and language' })[section as 'appearance'] ?? section,
  workspace: (section) => ({ levels: 'Confidentiality levels' })[section as 'levels'] ?? section,
  server: (section) => section,
  row: (id) => ({ theme: 'Theme', invite: 'Invite people' })[id as 'theme'] ?? id,
  project: (name) => `Settings of ${name}`,
  group: (scope) => scope,
  workspaceName: (item) => item.name,
}

describe('who may change what', () => {
  it('lets owners and admins change every page of their workspace', () => {
    for (const role of ['owner', 'admin'] as const) {
      const sections = workspaceSections(workspace('acme', role))
      expect(sections).toHaveLength(13)
      expect(
        sections.every((section) => workspaceAccess(workspace('acme', role), section) === 'edit'),
      ).toBe(true)
    }
  })

  it('shows a member the rules that apply to them read-only and the rest locked, never hidden', () => {
    const editor = workspace('acme', 'editor')
    expect(workspaceSections(editor)).toHaveLength(13)
    expect(workspaceAccess(editor, 'general')).toBe('read')
    expect(workspaceAccess(editor, 'levels')).toBe('read')
    expect(workspaceAccess(editor, 'models')).toBe('read')
    expect(workspaceAccess(editor, 'calls')).toBe('read')
    expect(workspaceAccess(editor, 'pages')).toBe('read')
    expect(workspaceAccess(editor, 'people')).toBe('edit')
    expect(workspaceAccess(editor, 'emoji')).toBe('edit')
    expect(workspaceAccess(editor, 'groups')).toBe('edit')
    for (const section of ['access', 'sharing', 'data', 'bots', 'activity'] as const) {
      expect(workspaceAccess(workspace('acme', 'viewer'), section)).toBe('locked')
    }
  })

  it('shows a guest only who decides the rules, and no projects', () => {
    const guest = workspace('partner', 'guest')
    expect(workspaceSections(guest)).toEqual(['general'])
    expect(workspaceAccess(guest, 'general')).toBe('locked')
    expect(showsProjects(guest)).toBe(false)
  })

  it('gives a personal workspace only what it has to manage', () => {
    const personal = workspace('me', 'owner', 'personal')
    expect(workspaceSections(personal)).toEqual(['general', 'models', 'pages', 'sharing', 'data'])
    expect(showsProjects(personal)).toBe(true)
  })

  it('lets the people who manage a project change it; the others read it', () => {
    expect(projectAccess(project('atlas', 'admin'))).toBe('edit')
    expect(projectAccess(project('atlas', 'editor'))).toBe('read')
    expect(projectAccess(project('notes', 'owner'))).toBe('edit')
  })
})

describe('the addresses of Settings', () => {
  it('reads every place', () => {
    expect(settingsPlace('/settings')).toEqual({ scope: 'root' })
    expect(settingsPlace('/settings/you/appearance')).toEqual({
      scope: 'you',
      section: 'appearance',
    })
    expect(settingsPlace('/settings/you/tokens/connect')).toEqual({
      scope: 'you',
      section: 'tokens',
      connect: true,
    })
    expect(settingsPlace('/settings/w')).toEqual({ scope: 'spaces' })
    expect(settingsPlace('/settings/w/acme')).toEqual({
      scope: 'workspace',
      workspace: 'acme',
      section: 'general',
    })
    expect(settingsPlace('/settings/w/acme/levels')).toEqual({
      scope: 'workspace',
      workspace: 'acme',
      section: 'levels',
    })
    expect(settingsPlace('/settings/w/acme/projects')).toEqual({
      scope: 'projects',
      workspace: 'acme',
    })
    expect(settingsPlace('/settings/w/acme/p/atlas')).toEqual({
      scope: 'project',
      workspace: 'acme',
      project: 'atlas',
    })
    expect(settingsPlace('/settings/server/ask')).toEqual({ scope: 'server', section: 'ask' })
  })

  it('knows no other', () => {
    expect(settingsPlace('/w/acme/settings')).toBeNull()
    expect(settingsPlace('/settings/you/nothing')).toBeNull()
    expect(settingsPlace('/settings/w/acme/nothing')).toBeNull()
    expect(settingsPlace('/settings/server/nothing')).toBeNull()
  })

  it('opens the settings of the project ⌘, is pressed in, otherwise the fallback', () => {
    expect(shortcutTarget('/w/acme/p/atlas', '/settings/you/profile')).toBe(
      '/settings/w/acme/p/atlas',
    )
    expect(shortcutTarget('/w/acme/p/atlas/memories', '/x')).toBe('/settings/w/acme/p/atlas')
    expect(shortcutTarget('/w/acme/ask', '/settings/you/profile')).toBe('/settings/you/profile')
  })
})

describe('the search of Settings', () => {
  const acme = workspace('acme', 'owner')
  const north = workspace('north', 'editor')
  const personal = workspace('me', 'owner', 'personal')
  const partner = workspace('partner', 'guest')
  const index = searchIndex({
    workspaces: [acme, north, partner, personal],
    projects: {
      [acme.id]: [project('atlas', 'owner', 'Atlas'), project('vault', 'owner', 'Vault')],
      [north.id]: [project('beacon', 'editor', 'Beacon')],
      [personal.id]: [project('notes', 'owner', 'Notes')],
    },
    instanceAdmin: false,
    names,
  })

  it('finds the same page in every workspace, the current one first, saying who may change it', () => {
    const found = searchSettings(index, 'levels', north.id)
    expect(found.map((entry) => entry.workspace?.slug)).toEqual(['north', 'acme'])
    expect(found[0]).toMatchObject({ href: '/settings/w/north/levels', editable: false })
    expect(found[1]).toMatchObject({ href: '/settings/w/acme/levels', editable: true })
  })

  it('finds a setting inside a page, by its name or the words that lead to it', () => {
    const [first] = searchSettings(index, 'theme', acme.id)
    expect(first).toMatchObject({ label: 'Theme', href: '/settings/you/appearance', scope: 'you' })
    expect(searchSettings(index, 'dark', acme.id).map((entry) => entry.label)).toEqual([
      'Appearance and language',
      'Theme',
    ])
  })

  it('finds a project by its name, with the projects of every workspace', () => {
    expect(searchSettings(index, 'beacon', acme.id).map((entry) => entry.href)).toEqual([
      '/settings/w/north/p/beacon',
    ])
    expect(searchSettings(index, 'vault private', acme.id)[0]?.label).toBe('Settings of Vault')
  })

  it('finds editable personal project settings through the controls they offer', () => {
    expect(searchSettings(index, 'notes icon', personal.id)[0]).toMatchObject({
      href: '/settings/w/me/p/notes',
      editable: true,
    })
    expect(searchSettings(index, 'notes visibility', personal.id)).toEqual([])
  })

  it('narrows with the name of a workspace', () => {
    expect(searchSettings(index, 'levels acme', north.id).map((entry) => entry.href)).toEqual([
      '/settings/w/acme/levels',
    ])
  })

  it('leaves out what the person never reaches: the server, a guest workspace beyond its rules', () => {
    expect(index.some((entry) => entry.scope === 'server')).toBe(false)
    expect(
      index.filter((entry) => entry.workspace?.id === partner.id).map((entry) => entry.href),
    ).toEqual([
      '/settings/w/partner/general',
      '/settings/w/partner/general',
      '/settings/w/partner/general',
    ])
    expect(
      searchSettings(index, 'invite', acme.id).every((entry) => entry.workspace?.id !== partner.id),
    ).toBe(true)
  })

  it('finds nothing for nothing typed', () => {
    expect(searchSettings(index, '   ', acme.id)).toEqual([])
  })

  it('finds the Google account only where the profile shows it', () => {
    expect(searchSettings(index, 'google', acme.id)).toEqual([])
    const withGoogle = searchIndex({
      workspaces: [acme],
      projects: {},
      instanceAdmin: false,
      google: true,
      names,
    })
    expect(searchSettings(withGoogle, 'google', acme.id)).toMatchObject([
      { key: '/settings/you/profile#googleAccount', href: '/settings/you/profile' },
    ])
  })
})

describe('the index', () => {
  const all = ['a', 'b', 'c', 'd', 'e', 'f'].map((slug) => workspace(slug, 'editor'))

  it('lists the workspaces used last first, a few of them, else the one in use', () => {
    expect(recentFirst(all, ['e', 'gone', 'a'], all[0]).map((item) => item.slug)).toEqual([
      'e',
      'a',
    ])
    expect(recentFirst(all, [], all[2]).map((item) => item.slug)).toEqual(['c'])
    expect(recentFirst(all, ['a', 'b', 'c', 'd', 'e'], undefined)).toHaveLength(4)
  })

  it('filters the projects and keeps the read-only ones apart', () => {
    const projects = [
      project('zeta', 'admin', 'Zeta launch'),
      project('alpha', 'editor', 'Alpha launch'),
      project('beta', 'admin', 'Beta'),
    ]
    const lists = projectLists(projects, 'LAUNCH', 'en')
    expect(lists.editable.map((item) => item.slug)).toEqual(['zeta'])
    expect(lists.readOnly.map((item) => item.slug)).toEqual(['alpha'])
    expect(lists.readOnlyTotal).toBe(1)
    expect(lists.all.map((item) => item.slug)).toEqual(['alpha', 'beta', 'zeta'])
  })

  it('shows the projects used last under a workspace, else the first it manages', () => {
    const projects = [
      project('zeta', 'admin'),
      project('alpha', 'editor'),
      project('beta', 'admin'),
    ]
    expect(recentProjectsOf(projects, ['alpha', 'gone']).map((item) => item.slug)).toEqual([
      'alpha',
    ])
    expect(recentProjectsOf(projects, []).map((item) => item.slug)).toEqual(['beta', 'zeta'])
  })
})
