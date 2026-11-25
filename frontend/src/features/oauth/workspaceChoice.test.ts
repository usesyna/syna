import { describe, expect, it } from 'vitest'
import { ALL_WORKSPACES, approvalWorkspace } from './workspaceChoice'

describe('approvalWorkspace', () => {
  const workspaces = [{ id: 'acme' }, { id: 'personal' }]

  it('grants every workspace only when that was chosen', () => {
    expect(approvalWorkspace(ALL_WORKSPACES, workspaces)).toBeNull()
  })

  it('keeps a chosen workspace', () => {
    expect(approvalWorkspace('acme', workspaces)).toBe('acme')
  })

  it('asks to choose again when the chosen workspace went away', () => {
    expect(approvalWorkspace('acme', [{ id: 'personal' }])).toBeUndefined()
    expect(approvalWorkspace('acme', [])).toBeUndefined()
  })
})
