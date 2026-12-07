import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { AskSource } from './api'
import { useSourceTargets } from './sourceLinks'

vi.mock('@/api/hooks', () => ({
  useWorkspaces: () => [
    { id: 'w1', kind: 'company' },
    { id: 'me', kind: 'personal' },
  ],
}))
vi.mock('@/features/shell/WorkspaceContext', () => ({
  useCurrentWorkspace: () => ({ id: 'w1', slug: 'acme', kind: 'company' }),
}))
vi.mock('@/features/shell/workspaceLabel', () => ({ useWorkspaceLabel: () => () => 'Acme' }))

const source = (workspace_id: string, source_type: string | null) =>
  ({ state: 'available', workspace_id, source_type, level_rank: 0 }) as AskSource

describe('the sources of an answer', () => {
  it('shows no level for the asker’s own memory or a personal workspace', () => {
    const { result } = renderHook(() => useSourceTargets())
    expect(result.current.isPersonal(source('w1', 'personal'))).toBe(true)
    expect(result.current.isPersonal(source('me', 'note'))).toBe(true)
    expect(result.current.isPersonal(source('w1', 'note'))).toBe(false)
  })
})
