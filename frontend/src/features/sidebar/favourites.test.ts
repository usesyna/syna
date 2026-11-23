import { describe, expect, it } from 'vitest'
import {
  channelPlace,
  favouriteKey,
  favouriteOnScreen,
  inOrder,
  isFavourite,
  placed,
  refOf,
  stepped,
  withAdded,
  withRemoved,
} from './favourites'
import type { Favourite, FavouriteKind } from './favourites'
import { isAllProjectsCurrent, isProjectCurrent } from './places'

function favourite(kind: FavouriteKind, id: string, title = id): Favourite {
  return {
    kind,
    target_id: id,
    favourite_id: id,
    title,
    icon: null,
    page_kind: null,
    conversation_kind: null,
    is_private: null,
    project: null,
    path: [],
    workspace_id: null,
  }
}

const roadmap = favourite('page', 'p1', 'Roadmap')
const launch = favourite('conversation', 'c1', 'launch')
const atlas = favourite('project', 'x1', 'Atlas')
const list = [roadmap, launch, atlas]
const keys = (items: Favourite[]) => items.map((item) => item.title)

describe('favourite keys', () => {
  it('name the kind and the id, and read back', () => {
    expect(favouriteKey(roadmap)).toBe('page:p1')
    expect(refOf('conversation:4f1c')).toEqual({ kind: 'conversation', target_id: '4f1c' })
  })

  it('tell the same id of two kinds apart', () => {
    expect(isFavourite(list, { kind: 'page', target_id: 'p1' })).toBe(true)
    expect(isFavourite(list, { kind: 'whiteboard', target_id: 'p1' })).toBe(false)
    expect(isFavourite(undefined, { kind: 'page', target_id: 'p1' })).toBe(false)
  })
})

describe('adding and removing', () => {
  it('adds at the end, once', () => {
    const board = favourite('whiteboard', 'w1', 'Sketch')
    expect(keys(withAdded(list, board))).toEqual(['Roadmap', 'launch', 'Atlas', 'Sketch'])
    expect(keys(withAdded(list, { ...launch, title: 'renamed' }))).toEqual(keys(list))
  })

  it('removes only the one named', () => {
    expect(keys(withRemoved(list, { kind: 'conversation', target_id: 'c1' }))).toEqual([
      'Roadmap',
      'Atlas',
    ])
    expect(withRemoved(list, { kind: 'page', target_id: 'nope' })).toEqual(list)
  })
})

describe('ordering', () => {
  it('follows the keys, and keeps the ones left out after them as they were', () => {
    expect(keys(inOrder(list, ['project:x1', 'page:p1']))).toEqual(['Atlas', 'Roadmap', 'launch'])
    expect(keys(inOrder(list, ['gone:1', 'project:x1', 'project:x1']))).toEqual([
      'Atlas',
      'Roadmap',
      'launch',
    ])
  })

  it('drops a dragged favourite before or after another', () => {
    expect(placed(list, 'project:x1', { before: 'page:p1' })).toEqual([
      'project:x1',
      'page:p1',
      'conversation:c1',
    ])
    expect(placed(list, 'page:p1', { after: 'conversation:c1' })).toEqual([
      'conversation:c1',
      'page:p1',
      'project:x1',
    ])
  })

  it('moves one step from the menu, and not past the ends', () => {
    expect(stepped(list, 'conversation:c1', 'up')).toEqual([
      'conversation:c1',
      'page:p1',
      'project:x1',
    ])
    expect(stepped(list, 'conversation:c1', 'down')).toEqual([
      'page:p1',
      'project:x1',
      'conversation:c1',
    ])
    expect(stepped(list, 'project:x1', 'top')).toEqual(['project:x1', 'page:p1', 'conversation:c1'])
    expect(stepped(list, 'page:p1', 'up')).toBeNull()
    expect(stepped(list, 'page:p1', 'top')).toBeNull()
    expect(stepped(list, 'project:x1', 'down')).toBeNull()
  })
})

describe('the favourite on screen', () => {
  const projects = [{ id: 'x1', slug: 'atlas' }]
  const id = '0b8f3c1e-2a4d-4e5f-9a6b-7c8d9e0f1a2b'
  const at = (pathname: string) => favouriteOnScreen(pathname, 'acme', projects)

  it('is the page, database or whiteboard open', () => {
    expect(at('/w/acme/p/atlas/pages/abc')).toEqual({ kind: 'page', target_id: 'abc' })
    expect(at('/w/acme/p/atlas/whiteboards/b1')).toEqual({ kind: 'whiteboard', target_id: 'b1' })
  })

  it('is the conversation open, also with a thread beside it', () => {
    expect(at(`/w/acme/c/${id}`)).toEqual({ kind: 'conversation', target_id: id })
    expect(at(`/w/acme/c/${id}/t/${id}`)).toEqual({ kind: 'conversation', target_id: id })
    expect(at('/w/acme/c/threads')).toBeNull()
    expect(at('/w/acme/c')).toBeNull()
  })

  it('is the project on its page and every one of its tabs', () => {
    expect(at('/w/acme/p/atlas')).toEqual({ kind: 'project', target_id: 'x1' })
    expect(at('/w/acme/p/atlas/review')).toEqual({ kind: 'project', target_id: 'x1' })
    expect(at('/w/acme/p/atlas/settings')).toEqual({ kind: 'project', target_id: 'x1' })
  })

  it('is nothing elsewhere', () => {
    expect(at('/w/acme/p/atlas/trash')).toBeNull()
    expect(at('/w/acme/p/unknown')).toBeNull()
    expect(at('/w/acme/projects')).toBeNull()
    expect(at('/w/acme')).toBeNull()
    expect(at('/w/other/p/atlas/pages/abc')).toBeNull()
    expect(favouriteOnScreen('/w/acme/p/atlas', 'acme', undefined)).toBeNull()
  })
})

describe('the current row of Projects', () => {
  it('is All projects on its page and the workspace-wide tabs', () => {
    for (const path of ['projects', 'review', 'memories', 'automations', 'health', 'graph']) {
      expect(isAllProjectsCurrent(`/w/acme/${path}`, 'acme')).toBe(true)
    }
    expect(isAllProjectsCurrent('/w/acme/memories/trash', 'acme')).toBe(true)
    expect(isAllProjectsCurrent('/w/acme/health/pages', 'acme')).toBe(true)
    expect(isAllProjectsCurrent('/w/acme/p/atlas/review', 'acme')).toBe(false)
    expect(isAllProjectsCurrent('/w/acme/reviewers', 'acme')).toBe(false)
    expect(isAllProjectsCurrent('/w/acme', 'acme')).toBe(false)
  })

  it('is a project on its page and its tabs, not on its pages', () => {
    const href = '/w/acme/p/atlas'
    expect(isProjectCurrent(href, href)).toBe(true)
    expect(isProjectCurrent(`${href}/review`, href)).toBe(true)
    expect(isProjectCurrent(`${href}/settings/members`, href)).toBe(true)
    expect(isProjectCurrent(`${href}/pages/abc`, href)).toBe(false)
    expect(isProjectCurrent(`${href}/whiteboards/b1`, href)).toBe(false)
    expect(isProjectCurrent('/w/acme/p/atlas-two', href)).toBe(false)
  })
})

describe('channelPlace', () => {
  it('names the project of a channel, or the channel alone when its project is out of reach', () => {
    const project = { name: 'Launch' } as NonNullable<Parameters<typeof channelPlace>[0]>
    expect(channelPlace(project, 'go-no-go')).toBe('Launch / #go-no-go')
    expect(channelPlace(null, 'go-no-go')).toBe('#go-no-go')
  })
})
