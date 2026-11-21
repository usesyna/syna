import { describe, expect, it } from 'vitest'
import {
  EMPTY_LAYOUT,
  arrange,
  canStep,
  hiddenCount,
  hide,
  mergeOrder,
  moveEntry,
  placeIn,
  show,
  sortedProjectIds,
  stepPlacement,
} from './layout'
import type { SidebarDefaults, SidebarLayout } from './layout'

const defaults: SidebarDefaults = {
  sections: ['tools', 'projects', 'conversations', 'sources'],
  tools: ['home', 'ask', 'search', 'memories', 'review'],
  projects: ['p1', 'p2', 'p3'],
  conversationGroups: [
    { key: 'project.p1', ids: ['c1', 'c2'] },
    { key: 'direct', ids: ['d1', 'd2', 'd3'] },
  ],
}

function layout(fields: Partial<SidebarLayout>): SidebarLayout {
  return { ...EMPTY_LAYOUT, ...fields }
}

describe('mergeOrder', () => {
  it('is the default order when nothing was saved', () => {
    expect(mergeOrder(['a', 'b', 'c'], [])).toEqual(['a', 'b', 'c'])
  })

  it('follows the saved order', () => {
    expect(mergeOrder(['a', 'b', 'c'], ['c', 'a', 'b'])).toEqual(['c', 'a', 'b'])
  })

  it('puts what the layout never mentioned right after its default predecessor', () => {
    // "n" is new and comes after "b" by default: it follows "b" wherever "b" is now.
    expect(mergeOrder(['a', 'b', 'n', 'c'], ['c', 'b', 'a'])).toEqual(['c', 'b', 'n', 'a'])
    // New and first by default: first.
    expect(mergeOrder(['n', 'a', 'b'], ['b', 'a'])).toEqual(['n', 'b', 'a'])
    // Several new ones keep their default order among themselves.
    expect(mergeOrder(['a', 'n1', 'n2', 'b'], ['b', 'a'])).toEqual(['b', 'a', 'n1', 'n2'])
  })

  it('ignores saved keys that no longer exist, and repeated ones', () => {
    expect(mergeOrder(['a', 'b'], ['gone', 'b', 'b', 'a'])).toEqual(['b', 'a'])
  })
})

describe('arrange', () => {
  it('renders the defaults for a person who never changed anything', () => {
    const result = arrange(defaults, EMPTY_LAYOUT)
    expect(result.sections.visible).toEqual(defaults.sections)
    expect(result.tools.visible).toEqual(defaults.tools)
    expect(result.projects.visible).toEqual(['p1', 'p2', 'p3'])
    expect(result.conversationGroups.order).toEqual(['project.p1', 'direct'])
    expect(result.conversations.direct!.visible).toEqual(['d1', 'd2', 'd3'])
    expect(hiddenCount(result)).toBe(0)
    expect(result.layout).toEqual(EMPTY_LAYOUT)
  })

  it('applies the saved orders and hides what was hidden', () => {
    const result = arrange(
      defaults,
      layout({
        sections: ['conversations', 'tools', 'projects', 'sources'],
        tools: ['search', 'home', 'ask', 'memories', 'review'],
        hidden_tools: ['memories'],
        hidden_sections: ['sources'],
        projects: ['p3', 'p1', 'p2'],
        hidden_projects: ['p1'],
        conversations: ['d3', 'c2', 'd1', 'c1', 'd2'],
        hidden_conversations: ['d1'],
        conversation_groups: ['direct', 'project.p1'],
      }),
    )
    expect(result.sections.visible).toEqual(['conversations', 'tools', 'projects'])
    expect(result.sections.hidden).toEqual(['sources'])
    expect(result.tools.visible).toEqual(['search', 'home', 'ask', 'review'])
    expect(result.tools.hidden).toEqual(['memories'])
    expect(result.projects.visible).toEqual(['p3', 'p2'])
    expect(result.projects.hidden).toEqual(['p1'])
    expect(result.conversationGroups.order).toEqual(['direct', 'project.p1'])
    expect(result.conversations['project.p1']!.visible).toEqual(['c2', 'c1'])
    expect(result.conversations.direct!.visible).toEqual(['d3', 'd2'])
    expect(result.conversations.direct!.hidden).toEqual(['d1'])
    expect(hiddenCount(result)).toBe(4)
  })

  it('never hides what the layout does not mention: a new tool, project or channel', () => {
    const result = arrange(
      {
        ...defaults,
        tools: ['home', 'graph', 'ask'],
        projects: ['p1', 'new'],
        conversationGroups: [{ key: 'direct', ids: ['d1', 'joined'] }],
      },
      layout({
        tools: ['ask', 'home'],
        hidden_tools: ['home'],
        projects: ['p1'],
        hidden_projects: ['p1'],
        hidden_conversations: ['d1'],
      }),
    )
    expect(result.tools.visible).toEqual(['ask', 'graph'])
    expect(result.projects.visible).toEqual(['new'])
    expect(result.conversations.direct!.visible).toEqual(['joined'])
  })

  it('ignores ids that no longer exist and drops them from the layout to save', () => {
    const saved = layout({
      tools: ['gone', 'search', 'home'],
      hidden_tools: ['gone'],
      projects: ['deleted', 'p2'],
      hidden_projects: ['unreadable'],
      conversations: ['left', 'd2'],
      hidden_conversations: ['archived'],
      conversation_groups: ['project.gone', 'direct'],
    })
    const result = arrange(defaults, saved)
    expect(result.tools.hidden).toEqual([])
    expect(result.projects.hidden).toEqual([])
    expect(hiddenCount(result)).toBe(0)
    expect(result.layout).toEqual(
      layout({
        tools: ['search', 'home'],
        projects: ['p2'],
        conversations: ['d2'],
        conversation_groups: ['direct'],
      }),
    )
  })

  it('keeps what it says about lists still loading', () => {
    const saved = layout({
      projects: ['p9'],
      hidden_projects: ['p8'],
      hidden_conversations: ['c9'],
      tools: ['search'],
    })
    const result = arrange(
      {
        sections: defaults.sections,
        tools: undefined,
        projects: undefined,
        conversationGroups: undefined,
      },
      saved,
    )
    expect(result.layout).toEqual(saved)
    expect(result.projects.visible).toEqual([])
  })

  it('renders the tools known so far and keeps the rest of the layout while they settle', () => {
    const saved = layout({ tools: ['agents', 'search', 'home'], hidden_tools: ['agents'] })
    const result = arrange({ ...defaults, tools: ['home', 'search'], toolsSettled: false }, saved)
    expect(result.tools.visible).toEqual(['search', 'home'])
    expect(result.layout.tools).toEqual(['agents', 'search', 'home'])
    expect(result.layout.hidden_tools).toEqual(['agents'])
  })

  it('tells a section whose entries are all hidden from an empty one', () => {
    const all = arrange(defaults, layout({ hidden_projects: ['p1', 'p2', 'p3'] }))
    expect(all.projects.allHidden).toBe(true)
    expect(all.sections.visible).toContain('projects')
    const none = arrange({ ...defaults, projects: [] }, EMPTY_LAYOUT)
    expect(none.projects.allHidden).toBe(false)
  })

  it('leaves out a section the workspace does not have', () => {
    const personal = arrange(
      { ...defaults, sections: ['tools', 'projects', 'sources'] },
      layout({ sections: ['conversations', 'sources', 'tools', 'projects'] }),
    )
    expect(personal.sections.visible).toEqual(['sources', 'tools', 'projects'])
    expect(personal.layout.sections).toEqual(['sources', 'tools', 'projects'])
  })
})

describe('moves', () => {
  it('places an entry before or after another', () => {
    expect(placeIn(['a', 'b', 'c', 'd'], 'd', { before: 'b' })).toEqual(['a', 'd', 'b', 'c'])
    expect(placeIn(['a', 'b', 'c', 'd'], 'a', { after: 'c' })).toEqual(['b', 'c', 'a', 'd'])
    expect(placeIn(['a', 'b'], 'a', { before: 'a' })).toEqual(['a', 'b'])
    expect(placeIn(['a', 'b'], 'x', { before: 'a' })).toEqual(['a', 'b'])
  })

  it('steps among the visible entries, past the hidden ones', () => {
    const visible = ['home', 'search', 'review']
    expect(stepPlacement(visible, 'search', 'up')).toEqual({ before: 'home' })
    expect(stepPlacement(visible, 'search', 'down')).toEqual({ after: 'review' })
    expect(stepPlacement(visible, 'review', 'top')).toEqual({ before: 'home' })
    expect(stepPlacement(visible, 'home', 'up')).toBeNull()
    expect(stepPlacement(visible, 'home', 'top')).toBeNull()
    expect(stepPlacement(visible, 'review', 'down')).toBeNull()
    expect(canStep(visible, 'home', 'down')).toBe(true)
    expect(canStep(visible, 'home', 'up')).toBe(false)

    // "ask" is hidden between "home" and "search": moving "search" up passes "home".
    const order = ['home', 'ask', 'search', 'review']
    const placement = stepPlacement(visible, 'search', 'up')!
    expect(placeIn(order, 'search', placement)).toEqual(['search', 'home', 'ask', 'review'])
  })

  it('saves the full order of the list it moved in', () => {
    const result = arrange(defaults, EMPTY_LAYOUT)
    const next = moveEntry(EMPTY_LAYOUT, 'tool', result.tools.order, 'search', { before: 'home' })
    expect(next.tools).toEqual(['search', 'home', 'ask', 'memories', 'review'])
    expect(arrange(defaults, next).tools.visible).toEqual(next.tools)
    const sections = moveEntry(EMPTY_LAYOUT, 'section', result.sections.order, 'sources', {
      before: 'tools',
    })
    expect(arrange(defaults, sections).sections.visible).toEqual([
      'sources',
      'tools',
      'projects',
      'conversations',
    ])
  })

  it('moves a conversation within its group and leaves the other groups alone', () => {
    const start = layout({ conversations: ['c2', 'c1'] })
    const order = arrange(defaults, start).conversations.direct!.order
    const next = moveEntry(start, 'conversation', order, 'd3', { before: 'd1' })
    const result = arrange(defaults, next)
    expect(result.conversations.direct!.visible).toEqual(['d3', 'd1', 'd2'])
    expect(result.conversations['project.p1']!.visible).toEqual(['c2', 'c1'])
  })

  it('reorders the groups inside Conversations', () => {
    const order = arrange(defaults, EMPTY_LAYOUT).conversationGroups.order
    const next = moveEntry(EMPTY_LAYOUT, 'conversationGroup', order, 'direct', {
      before: 'project.p1',
    })
    expect(arrange(defaults, next).conversationGroups.order).toEqual(['direct', 'project.p1'])
  })

  it('hides and shows again', () => {
    const hidden = hide(EMPTY_LAYOUT, 'tool', 'search')
    expect(hide(hidden, 'tool', 'search')).toBe(hidden)
    expect(arrange(defaults, hidden).tools.hidden).toEqual(['search'])
    const section = hide(hidden, 'section', 'projects')
    expect(arrange(defaults, section).sections.visible).toEqual([
      'tools',
      'conversations',
      'sources',
    ])
    const shown = show(section, 'tool', 'search')
    expect(shown.hidden_tools).toEqual([])
    expect(shown.hidden_sections).toEqual(['projects'])
    const conversation = hide(EMPTY_LAYOUT, 'conversation', 'c1')
    expect(arrange(defaults, conversation).conversations['project.p1']!.visible).toEqual(['c2'])
    const project = hide(EMPTY_LAYOUT, 'project', 'p2')
    expect(arrange(defaults, project).projects.visible).toEqual(['p1', 'p3'])
  })
})

describe('the sidebar with three entries at the top', () => {
  const today: SidebarDefaults = {
    sections: ['tools', 'favourites', 'projects', 'conversations', 'sources'],
    tools: ['home', 'ask', 'capture'],
    toolsSettled: true,
    projects: ['p1'],
    conversationGroups: [],
  }

  it('ignores the entries that left the top and drops them on the next save', () => {
    const saved = layout({
      tools: ['search', 'capture', 'review', 'home', 'graph', 'ask'],
      hidden_tools: ['memories', 'ask', 'people', 'settings'],
    })
    const result = arrange(today, saved)
    // The survivors keep the order and the hiding the person chose.
    expect(result.tools.order).toEqual(['capture', 'home', 'ask'])
    expect(result.tools.visible).toEqual(['capture', 'home'])
    expect(result.tools.hidden).toEqual(['ask'])
    expect(result.layout.tools).toEqual(['capture', 'home', 'ask'])
    expect(result.layout.hidden_tools).toEqual(['ask'])
    expect(hiddenCount(result)).toBe(1)
  })

  it('keeps every saved entry while some may still appear', () => {
    const saved = layout({ tools: ['search', 'home'], hidden_tools: ['graph'] })
    const result = arrange({ ...today, toolsSettled: false }, saved)
    expect(result.tools.visible).toEqual(['home', 'ask', 'capture'])
    expect(result.layout.tools).toEqual(['search', 'home'])
    expect(result.layout.hidden_tools).toEqual(['graph'])
  })

  it('puts Favourites right after the tools of a layout saved before it existed', () => {
    const saved = layout({ sections: ['projects', 'tools', 'conversations', 'sources'] })
    expect(arrange(today, saved).sections.visible).toEqual([
      'projects',
      'tools',
      'favourites',
      'conversations',
      'sources',
    ])
  })

  it('loads a layout that still names Sources, a section of old, and drops it on the next save', () => {
    // Sources live in their projects: the shell no longer offers the section.
    const sections = today.sections.filter((key) => key !== 'sources')
    const saved = layout({
      sections: ['sources', 'projects', 'tools'],
      hidden_sections: ['sources'],
    })
    const result = arrange({ ...today, sections }, saved)
    // What it never mentioned takes its default place: right after what precedes it.
    expect(result.sections.visible).toEqual(['projects', 'conversations', 'tools', 'favourites'])
    expect(result.sections.hidden).toEqual([])
    expect(hiddenCount(result)).toBe(0)
    expect(result.layout.sections).toEqual(['projects', 'tools'])
    expect(result.layout.hidden_sections).toEqual([])
  })

  it('hides Favourites like any section, into More', () => {
    const result = arrange(today, layout({ hidden_sections: ['favourites'] }))
    expect(result.sections.visible).not.toContain('favourites')
    expect(result.sections.hidden).toEqual(['favourites'])
    expect(hiddenCount(result)).toBe(1)
  })
})

it('persists a sort and an individual move with more than 500 visible projects', () => {
  const projects = Array.from({ length: 501 }, (_, i) => ({
    id: String(i),
    name: String(501 - i).padStart(3, '0'),
  }))
  const layout = { ...EMPTY_LAYOUT, project_sort: 'name' as const }
  const ids = sortedProjectIds(projects, layout.project_sort)
  expect(ids[0]).toBe('500')
  const moved = moveEntry(layout, 'project', ids, '0', { before: '500' })
  expect(moved.projects).toEqual([])
  expect(moved.project_moves).toEqual([{ id: '0', side: 'before', anchor: '500' }])
  expect(arrange({ ...defaults, projects: ids }, moved).projects.visible).toEqual([
    '0',
    ...ids.slice(0, -1),
  ])
})
