import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Follow } from './following'

const entry: Follow = {
  id: 'imp-1',
  workspaceSlug: 'ws',
  projectSlug: 'atlas',
  projectName: 'Atlas',
  fileName: 'vault.zip',
  format: 'obsidian',
}

async function load() {
  vi.resetModules()
  return import('./following')
}

describe('following', () => {
  beforeEach(() => localStorage.clear())

  it('keeps an import once, however many times it is followed', async () => {
    const { follow } = await load()
    follow(entry)
    follow(entry)
    expect(JSON.parse(localStorage.getItem('syna.imports.following')!)).toHaveLength(1)
  })

  it('lets go of an import', async () => {
    const { follow, unfollow } = await load()
    follow(entry)
    unfollow('imp-1')
    expect(JSON.parse(localStorage.getItem('syna.imports.following')!)).toEqual([])
  })

  it('picks up what an earlier visit left, so a reload loses nothing', async () => {
    localStorage.setItem('syna.imports.following', JSON.stringify([entry]))
    const { follow } = await load()
    follow({ ...entry, id: 'imp-2' })
    expect(
      JSON.parse(localStorage.getItem('syna.imports.following')!).map((item: Follow) => item.id),
    ).toEqual(['imp-1', 'imp-2'])
  })

  it('starts empty when the stored value is garbage', async () => {
    localStorage.setItem('syna.imports.following', '{not json')
    const { follow } = await load()
    follow(entry)
    expect(JSON.parse(localStorage.getItem('syna.imports.following')!)).toHaveLength(1)
  })
})
