import { describe, expect, it } from 'vitest'
import { isAllProjectsCurrent, isProjectCurrent } from './places'

describe('sources in the places of the sidebar', () => {
  it('keeps a project current on its Sources tab and on its sources', () => {
    expect(isProjectCurrent('/w/acme/p/support/sources', '/w/acme/p/support')).toBe(true)
    expect(isProjectCurrent('/w/acme/p/support/sources/c1', '/w/acme/p/support')).toBe(true)
    expect(isProjectCurrent('/w/acme/p/support/sources/new/jira', '/w/acme/p/support')).toBe(true)
  })

  it('makes "All projects" current on the Sources tab of the workspace', () => {
    expect(isAllProjectsCurrent('/w/acme/sources', 'acme')).toBe(true)
  })
})
