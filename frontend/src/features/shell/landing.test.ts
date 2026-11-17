import { afterEach, describe, expect, it } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { rememberWorkspace } from '@/lib/paths'
import { landingWorkspace } from './landing'

const space = (slug: string, kind: 'personal' | 'company') => ({ slug, kind }) as Workspace

describe('landingWorkspace', () => {
  afterEach(() => localStorage.clear())

  it('opens the first company before the personal space', () => {
    const list = [space('me', 'personal'), space('acme', 'company'), space('beta', 'company')]
    expect(landingWorkspace(list)?.slug).toBe('acme')
  })

  it('opens the personal space when it is the only one', () => {
    expect(landingWorkspace([space('me', 'personal')])?.slug).toBe('me')
  })

  it('opens the workspace used last', () => {
    rememberWorkspace('me')
    const list = [space('me', 'personal'), space('acme', 'company')]
    expect(landingWorkspace(list)?.slug).toBe('me')
  })
})
