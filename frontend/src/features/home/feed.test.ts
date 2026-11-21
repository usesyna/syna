import { describe, expect, it } from 'vitest'
import type { Workspace } from '@/api/hooks'
import type { Capture } from '@/features/capture/api'
import { homeItems, prioritise } from './feed'
import type { Assigned, Feed, HomeItem } from './feed'

const acme = { id: 'acme', slug: 'acme', kind: 'company' } as Workspace
const personal = { id: 'personal', slug: 'personal', kind: 'personal' } as Workspace
const capture = { id: 'clipping', title: 'Clipping', created_at: '2026-11-20' } as Capture
const source = {
  id: 'p',
  workspace_id: 'acme',
  project_slug: 'general',
  project_name: 'General',
  title: 'Notes',
  updated_at: '2026-11-21',
}
const feed: Feed = { recent: [source], mentions: [], assigned: [], reviews: [] }
describe('Home sources', () => {
  it('places unfiled captures only in Personal and drops sources outside the selected workspaces', () => {
    expect(homeItems(feed, [acme], [capture]).queue).toEqual([])
    expect(homeItems(feed, [personal], [capture]).recent).toEqual([])
    const all = homeItems(feed, [personal, acme], [capture])
    expect(all.recent[0]?.href).toBe('/w/acme/p/general/pages/p')
    expect(all.queue[0]?.workspace).toBe(personal)
  })
  it('keeps other due rows by identity, even when titles match, and includes undated assignments', () => {
    const today = '2026-11-21'
    const tasks = Array.from(
      { length: 9 },
      (_, i) => ({ ...source, id: String(i), due: i === 8 ? null : today }) as Assigned,
    )
    const { queue: items } = homeItems({ ...feed, assigned: tasks }, [acme], [])
    const groups = prioritise(items, today, {}, false)
    expect(groups.queue).toHaveLength(7)
    expect(groups.due).toHaveLength(1)
    expect(new Set([...groups.queue, ...groups.due].map((i) => i.id)).size).toBe(8)
    expect(groups.later.map((i) => i.id)).toEqual(['8'])
    expect(prioritise(items, today, {}, true).due).toEqual([])
  })
  it('excludes snoozed items from counts until their return date', () => {
    const item: HomeItem = {
      kind: 'mention',
      id: 'm',
      workspace: acme,
      title: 'Read this',
      href: '/w/acme',
      at: '2026-11-20',
    }
    expect(prioritise([item], '2026-11-21', { m: '2026-11-22' }, false).total).toBe(0)
    expect(prioritise([item], '2026-11-22', { m: '2026-11-22' }, false).queue).toEqual([item])
  })
})
