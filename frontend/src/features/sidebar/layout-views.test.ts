import { describe, expect, it } from 'vitest'
import {
  CONVERSATION_VIEW_KEYS,
  EMPTY_LAYOUT,
  arrange,
  hiddenCount,
  hide,
  moveEntry,
  putInSection,
  show,
} from './layout'
import type { SidebarDefaults, SidebarLayout } from './layout'

// Threads, Saved and Scheduled at the top of Conversations, arranged like the tool entries.

const defaults: SidebarDefaults = {
  sections: ['tools', 'projects', 'conversations', 'sources'],
  tools: ['home', 'search'],
  projects: [],
  conversationGroups: [],
  conversationViews: [...CONVERSATION_VIEW_KEYS],
}

function layout(fields: Partial<SidebarLayout>): SidebarLayout {
  return { ...EMPTY_LAYOUT, ...fields }
}

describe('conversation views', () => {
  it('come in their default order when nothing was saved', () => {
    const result = arrange(defaults, EMPTY_LAYOUT)
    expect(result.conversationViews.visible).toEqual(['threads', 'saved', 'scheduled'])
    expect(result.layout).toEqual(EMPTY_LAYOUT)
  })

  it('follow the saved order and leave the hidden ones out', () => {
    const result = arrange(
      defaults,
      layout({
        conversation_views: ['saved', 'threads', 'scheduled'],
        hidden_conversation_views: ['scheduled'],
      }),
    )
    expect(result.conversationViews.visible).toEqual(['saved', 'threads'])
    expect(result.conversationViews.hidden).toEqual(['scheduled'])
    expect(hiddenCount(result)).toBe(1)
  })

  it('drop the keys this app does not know from the layout to save, like tool entries', () => {
    const result = arrange(
      defaults,
      // A word of a newer app, stored before this one: the server keeps only the three it knows.
      layout({
        conversation_views: ['later', 'saved'] as string[] as SidebarLayout['conversation_views'],
        hidden_conversation_views: ['later'] as string[] as SidebarLayout['conversation_views'],
      }),
    )
    expect(result.conversationViews.visible).toEqual(['threads', 'saved', 'scheduled'])
    expect(result.layout.conversation_views).toEqual(['saved'])
    expect(result.layout.hidden_conversation_views).toEqual([])
  })

  it('are kept as saved while the views are unknown, and empty without Conversations', () => {
    const saved = layout({ conversation_views: ['saved'], hidden_conversation_views: ['threads'] })
    const unknown = arrange({ ...defaults, conversationViews: undefined }, saved)
    expect(unknown.layout).toEqual(saved)
    expect(unknown.conversationViews.visible).toEqual([])
    const personal = arrange({ ...defaults, sections: ['tools'], conversationViews: [] }, saved)
    expect(personal.conversationViews.order).toEqual([])
    expect(personal.layout.conversation_views).toEqual([])
    expect(personal.layout.hidden_conversation_views).toEqual([])
  })

  it('move, hide and show in their own lists', () => {
    const order = ['threads', 'saved', 'scheduled']
    const moved = moveEntry(EMPTY_LAYOUT, 'conversationView', order, 'saved', { before: 'threads' })
    expect(moved.conversation_views).toEqual(['saved', 'threads', 'scheduled'])
    expect(moved.tools).toEqual([])
    const hidden = hide(moved, 'conversationView', 'scheduled')
    expect(hidden.hidden_conversation_views).toEqual(['scheduled'])
    expect(hidden.hidden_tools).toEqual([])
    expect(show(hidden, 'conversationView', 'scheduled').hidden_conversation_views).toEqual([])
  })
})

describe('sections of conversations', () => {
  const sections = [
    { id: 'section.a', name: 'Clients', ids: ['one', 'two'] },
    { id: 'section.b', name: 'Later', ids: [] },
  ]

  it('hold a conversation in one section at most', () => {
    expect(putInSection(sections, 'one', 'section.b').map((item) => item.ids)).toEqual([
      ['two'],
      ['one'],
    ])
    expect(putInSection(sections, 'one', null).map((item) => item.ids)).toEqual([['two'], []])
  })

  it('forget the conversations that are gone, once the list is known', () => {
    const saved = layout({ conversation_sections: sections })
    const known = { ...defaults, conversationGroups: [{ key: 'section.a', ids: ['two'] }] }
    expect(arrange(known, saved).layout.conversation_sections[0]!.ids).toEqual(['two'])
    const loading = { ...defaults, conversationGroups: undefined }
    expect(arrange(loading, saved).layout.conversation_sections).toEqual(sections)
  })
})
