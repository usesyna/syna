import { describe, expect, it } from 'vitest'
import type { Role } from '@/api/hooks'
import { projectTabs, tabPath, workspaceTabs } from './tabs'

const company = (role: Role) => ({ kind: 'company' as const, role })
const project = (role: Role) => ({ role })

describe('the Sources tab among the others', () => {
  it('sits after automations and before health on a project', () => {
    expect(projectTabs(project('admin'), true)).toEqual([
      'overview',
      'review',
      'memories',
      'files',
      'automations',
      'sources',
      'health',
      'graph',
      'settings',
    ])
  })

  it('is the only tool a reader gains, and only when told so', () => {
    expect(projectTabs(project('viewer'), true)).toEqual([
      'overview',
      'memories',
      'files',
      'sources',
      'graph',
    ])
    expect(projectTabs(project('viewer'))).not.toContain('sources')
  })

  it('is a tab of "All projects" at the workspace address', () => {
    expect(workspaceTabs(company('editor'), [project('editor')], true)).toEqual([
      'overview',
      'review',
      'memories',
      'automations',
      'sources',
      'health',
      'graph',
    ])
    expect(tabPath('acme', 'sources')).toBe('/w/acme/sources')
    expect(tabPath('acme', 'sources', 'support')).toBe('/w/acme/p/support/sources')
  })
})
