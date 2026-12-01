import { describe, expect, it } from 'vitest'
import type { Workspace } from '@/api/hooks'
import type { Capture } from '@/features/capture/api'
import { briefing, covered, homeItems, prioritise } from './feed'
import type { Assigned, Feed, HomeItem } from './feed'

const acme = { id: 'acme', slug: 'acme', kind: 'company' } as Workspace
const personal = { id: 'personal', slug: 'personal', kind: 'personal' } as Workspace
const capture = { id: 'clipping', title: 'Clipping', created_at: '2026-11-20' } as Capture
const source = {
  id: 'p',
  workspace_id: 'acme',
  project_id: 'general-id',
  project_slug: 'general',
  project_name: 'General',
  title: 'Notes',
  updated_at: '2026-11-21',
}
const feed: Feed = {
  recent: [source],
  changes: [],
  mentions: [],
  replies: [],
  assigned: [],
  reviews: [],
  sources: [],
}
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
      from: 'conversation:c',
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

describe('Morning briefing', () => {
  const today = '2026-11-23'
  const item = (kind: 'mention' | 'reply' | 'page', id: string, at: string, from = id) =>
    ({
      kind,
      from,
      id,
      workspace: acme,
      title: id,
      href: '/w/acme',
      at,
    }) as HomeItem
  const task = (id: string, due: string | null) =>
    ({ ...source, id, due, updated_at: '2026-11-20' }) as Assigned
  const failing = {
    id: 'jira',
    workspace_id: 'acme',
    project_slug: 'general',
    project_name: 'General',
    name: 'Jira',
    state: 'error',
    last_success_at: '2026-11-21T03:18:00Z',
    updated_at: '2026-11-22T08:00:00Z',
  } as Feed['sources'][number]

  it('lists due rows by date, then takes one item of each topic in turn up to five', () => {
    const { queue, sources, ...rest } = homeItems(
      {
        ...feed,
        assigned: [task('today', today), task('late', '2026-11-20'), task('next', '2026-11-30')],
        sources: [failing],
      },
      [acme],
      [],
    )
    expect(sources[0]?.href).toBe('/w/acme/p/general/sources/jira')
    const items = {
      ...rest,
      sources,
      queue: [
        ...queue,
        item('mention', 'm1', '2026-11-23T07:00'),
        item('mention', 'm2', '2026-11-23T08:00'),
      ],
      changes: [item('page', 'c1', '2026-11-22T10:00'), item('page', 'c2', '2026-11-22T12:00')],
      replies: [item('reply', 'r1', '2026-11-23T09:00')],
    }
    const brief = briefing(items, today, {}, false)
    const ids = (b: typeof brief) => b.groups.map(([group, list]) => [group, list.map((i) => i.id)])
    expect(brief.total).toBe(8)
    expect(ids(brief)).toEqual([
      ['due', ['late', 'today']],
      ['change', ['c2']],
      ['review', ['jira']],
      ['message', ['r1']],
    ])
    expect(brief.keys.has('task:next')).toBe(false)
    expect(brief.keys.has('task:late')).toBe(true)
    expect(ids(briefing(items, today, {}, true))).toEqual([
      ['due', ['late', 'today']],
      ['change', ['c2', 'c1']],
      ['review', ['jira']],
      ['message', ['r1', 'm2', 'm1']],
    ])
    const snoozed = { late: '2026-11-24', r1: '2026-11-24', briefing: '2026-11-24' }
    expect(ids(briefing(items, today, snoozed, false))).toEqual([
      ['due', ['today']],
      ['change', ['c2', 'c1']],
      ['review', ['jira']],
      ['message', ['m2']],
    ])
    // The summary skips every item still snoozed, listed here or not, never the briefing's
    // own snooze nor one that is over.
    expect(brief.snoozed).toEqual([])
    const away = '6f1c2b1e-58c4-4e8a-9d1e-2b7c0f3a9e11'
    const back = '0a6c1d2e-3f4b-4c5d-8e6f-7a8b9c0d1e2f'
    expect(
      briefing(items, today, { ...snoozed, [away]: '2026-11-24', [back]: today }, false).snoozed,
    ).toEqual([away])
  })

  it('keeps the newest message of each conversation or page', () => {
    const items = {
      queue: [
        item('mention', 'm1', '2026-11-23T07:00', 'conversation:launch'),
        item('mention', 'm2', '2026-11-23T08:00', 'page:plan'),
      ],
      changes: [],
      sources: [],
      replies: Array.from({ length: 10 }, (_, i) =>
        item('reply', 'r' + i, `2026-11-23T09:0${i}`, 'conversation:busy'),
      ),
    }
    const messages = briefing(items, today, {}, true).groups.find(([g]) => g === 'message')
    expect(messages?.[1].map((i) => i.id)).toEqual(['r9', 'm2', 'm1'])
    const snoozed = briefing(items, today, { r9: '2026-11-24' }, true).groups
    expect(snoozed.find(([g]) => g === 'message')?.[1][0]?.id).toBe('r8')
  })
  it('leaves out the projects the person hid, never their direct messages, and lists every item', () => {
    const item = (id: string, kind: 'page' | 'reply', project?: string) =>
      ({ kind, id, project, at: '2026-11-21T08:00:00Z', from: id }) as HomeItem
    const items = {
      queue: [],
      changes: [item('kept', 'page', 'p1'), item('left', 'page', 'p2')],
      replies: [item('dm', 'reply')],
      sources: [],
    }
    const shown = covered(items, ['p2'])
    expect(shown.changes.map((i) => i.id)).toEqual(['kept'])
    expect(shown.replies.map((i) => i.id)).toEqual(['dm'])
    expect(covered(items, [])).toBe(items)
    const brief = briefing(shown, '2026-11-21', {}, false)
    expect([...brief.listed.keys()]).toEqual(['page:kept', 'reply:dm'])
  })
  it('leaves out messages on a page or in a channel of a hidden project', () => {
    const message = (id: string, project_id: string | null) =>
      ({
        id,
        workspace_id: 'acme',
        kind: 'comment_mention',
        source: { type: 'page', id: 'page-' + id },
        target: { type: 'comment', id: 'comment-' + id },
        place: 'Plan',
        excerpt: 'Look',
        path: '/w/acme/p/general/pages/page-' + id,
        project_id,
        created_at: '2026-11-21T08:00:00Z',
      }) as Feed['mentions'][number]
    const items = homeItems(
      {
        ...feed,
        mentions: [message('hidden', 'p2'), message('kept', 'p1')],
        replies: [message('reply', 'p2'), message('dm', null)],
      },
      [acme],
      [],
    )
    const shown = covered(items, ['p2'])
    expect(shown.queue.map((i) => i.id)).toEqual(['kept'])
    expect(shown.replies.map((i) => i.id)).toEqual(['dm'])
  })
})
