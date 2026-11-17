import { describe, expect, it } from 'vitest'
import { isAllProjectsCurrent } from './places'

describe('isAllProjectsCurrent', () => {
  it('holds on all projects and its tabs', () => {
    expect(isAllProjectsCurrent('/w/acme/projects', 'acme')).toBe(true)
    expect(isAllProjectsCurrent('/w/acme/automations', 'acme')).toBe(true)
    expect(isAllProjectsCurrent('/w/acme/automations/42', 'acme')).toBe(true)
  })

  it('leaves the rule editor alone', () => {
    expect(isAllProjectsCurrent('/w/acme/automations/new', 'acme')).toBe(false)
    expect(isAllProjectsCurrent('/w/acme/automations/42/edit', 'acme')).toBe(false)
  })
})
