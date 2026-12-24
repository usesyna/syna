import { describe, expect, it } from 'vitest'
import type { Role } from '@/api/hooks'
import { projectTabs, splitTabs, tabPath, workspaceTabs } from './tabs'

const company = (role: Role) => ({ kind: 'company' as const, role })
const project = (role: Role) => ({ role })

describe('projectTabs', () => {
  it('gives the people who manage a project every tab', () => {
    expect(projectTabs(project('admin'))).toEqual([
      'overview',
      'review',
      'memories',
      'files',
      'automations',
      'health',
      'graph',
      'settings',
    ])
  })

  it('gives an editor the tools but not the settings', () => {
    expect(projectTabs(project('editor'))).toEqual([
      'overview',
      'review',
      'memories',
      'files',
      'automations',
      'health',
      'graph',
    ])
  })

  it('gives a reader what they can read', () => {
    expect(projectTabs(project('viewer'))).toEqual(['overview', 'memories', 'files', 'graph'])
  })

  it('puts the files of the project after its memories for everyone', () => {
    for (const role of ['viewer', 'editor', 'admin'] as const) {
      const tabs = projectTabs(project(role))
      expect(tabs.indexOf('files')).toBe(tabs.indexOf('memories') + 1)
    }
    expect(workspaceTabs(company('owner'), [project('owner')])).not.toContain('files')
  })

  it('follows the project role', () => {
    expect(projectTabs(project('admin'))).toContain('settings')
    expect(projectTabs(project('viewer'))).not.toContain('review')
  })

  it('gives a project owner the settings and health tools', () => {
    expect(projectTabs(project('owner'))).toContain('settings')
    expect(projectTabs(project('owner'))).toContain('health')
  })
})

describe('splitTabs', () => {
  const all = projectTabs(project('admin'), true, true, true)

  it('keeps four tabs in view and the rest under "More"', () => {
    const { shown, more } = splitTabs(all, { waiting: false })
    expect(shown).toEqual(['overview', 'files', 'automations', 'sources'])
    expect(more).toEqual(['review', 'memories', 'skills', 'health', 'graph', 'site', 'settings'])
  })

  it('brings the inbox forward while something waits, and the open tool always', () => {
    expect(splitTabs(all, { waiting: true }).shown).toContain('review')
    const open = splitTabs(all, { waiting: false, current: 'graph' })
    expect(open.shown).toContain('graph')
    expect(open.more).not.toContain('graph')
  })
})

describe('workspaceTabs', () => {
  it('never has settings: those are the workspace settings', () => {
    expect(workspaceTabs(company('owner'), [project('owner')])).toEqual([
      'overview',
      'review',
      'memories',
      'automations',
      'health',
      'graph',
    ])
  })

  it('shows the review inbox and automations to an editor of one project', () => {
    const tabs = workspaceTabs(company('viewer'), [project('viewer'), project('editor')])
    expect(tabs).toContain('review')
    expect(tabs).toContain('automations')
    // Health spans the workspace: it follows the workspace role.
    expect(tabs).not.toContain('health')
  })

  it('gives a reader memories and the graph', () => {
    expect(workspaceTabs(company('viewer'), [project('viewer')])).toEqual([
      'overview',
      'memories',
      'graph',
    ])
  })

  it('lets an admin write workspace-wide rules even without a project', () => {
    expect(workspaceTabs(company('admin'), [])).toContain('automations')
  })
})

describe('tabPath', () => {
  it('puts a project tab under the project', () => {
    expect(tabPath('acme', 'overview', 'launch')).toBe('/w/acme/p/launch')
    expect(tabPath('acme', 'review', 'launch')).toBe('/w/acme/p/launch/review')
    expect(tabPath('acme', 'files', 'launch')).toBe('/w/acme/p/launch/files')
    expect(tabPath('acme', 'settings', 'launch')).toBe('/settings/w/acme/p/launch')
  })

  it('gives the overview its own address when the project opens on a page', () => {
    expect(tabPath('acme', 'home', 'launch', true)).toBe('/w/acme/p/launch')
    expect(tabPath('acme', 'overview', 'launch', true)).toBe('/w/acme/p/launch/overview')
  })

  it('keeps the workspace-wide tools at their addresses', () => {
    expect(tabPath('acme', 'overview')).toBe('/w/acme/projects')
    expect(tabPath('acme', 'review')).toBe('/w/acme/review')
    expect(tabPath('acme', 'graph')).toBe('/w/acme/graph')
  })
})
