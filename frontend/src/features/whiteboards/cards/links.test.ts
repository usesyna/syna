import { describe, expect, it } from 'vitest'
import { cardLink, cardOf, isCardLink, parseAppLink, parsePastedLinks } from './links'
import { cardState, titleSize, TITLE_ONLY_ZOOM } from './state'
import type { BoardCard } from './state'

const ORIGIN = 'https://syna.example.com'
const ID = '0192fe43-338d-4688-8788-3f1f52311984'
const OTHER = '6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b'

describe('card links', () => {
  it('holds the path without workspace or project', () => {
    expect(cardLink({ kind: 'page', id: ID })).toBe(`/pages/${ID}`)
    expect(cardLink({ kind: 'database', id: ID })).toBe(`/pages/${ID}`)
    expect(cardLink({ kind: 'whiteboard', id: ID })).toBe(`/whiteboards/${ID}`)
  })

  it('accepts only the paths of cards as embeds', () => {
    expect(isCardLink(`/pages/${ID}`)).toBe(true)
    expect(isCardLink(`/whiteboards/${ID}`)).toBe(true)
    expect(isCardLink('https://www.youtube.com/watch?v=dQw4w9WgXcQ')).toBe(false)
    expect(isCardLink(`${ORIGIN}/pages/${ID}`)).toBe(false)
    expect(isCardLink('/pages/not-an-id')).toBe(false)
    expect(isCardLink(`/memory/${ID}`)).toBe(false)
  })

  it('reads a card as the server does', () => {
    const card = {
      type: 'embeddable',
      link: `/pages/${ID}`,
      customData: { syna: { kind: 'database', id: ID } },
    }
    expect(cardOf(card)).toEqual({ kind: 'database', id: ID })
    expect(cardOf({ ...card, isDeleted: true })).toBeNull()
    expect(cardOf({ ...card, type: 'rectangle' })).toBeNull()
    // The path must name the same target and the kind its place.
    expect(cardOf({ ...card, link: `/pages/${OTHER}` })).toBeNull()
    expect(cardOf({ ...card, link: `/whiteboards/${ID}` })).toBeNull()
    expect(cardOf({ ...card, customData: { syna: { kind: 'note', id: ID } } })).toBeNull()
    expect(cardOf({ ...card, customData: null })).toBeNull()
    // Odd metadata from elsewhere is simply not a card: the canvas never trips on it.
    expect(cardOf({ ...card, customData: { syna: { kind: 'page', id: 42 } } })).toBeNull()
    expect(cardOf({ ...card, customData: { syna: 'page' } })).toBeNull()
    expect(cardOf({ ...card, customData: { syna: null } })).toBeNull()
    expect(cardOf({ ...card, customData: { syna: [ID] } })).toBeNull()
    expect(cardOf({ type: 'embeddable', link: 'https://vimeo.com/1' })).toBeNull()
  })
})

describe('pasted links', () => {
  it('turns the app own addresses into targets', () => {
    expect(parseAppLink(`${ORIGIN}/w/acme/p/general/pages/${ID}`, ORIGIN)).toEqual({
      kind: 'page',
      id: ID,
    })
    expect(parseAppLink(`${ORIGIN}/w/acme/p/general/whiteboards/${ID}?x=1#top`, ORIGIN)).toEqual({
      kind: 'whiteboard',
      id: ID,
    })
    expect(parseAppLink(`  /pages/${ID.toUpperCase()}  `, ORIGIN)).toEqual({ kind: 'page', id: ID })
    expect(parseAppLink(`/whiteboards/${ID}`, ORIGIN)).toEqual({ kind: 'whiteboard', id: ID })
  })

  it('never takes another origin, another route or plain text', () => {
    expect(parseAppLink(`https://evil.example.com/w/acme/p/general/pages/${ID}`, ORIGIN)).toBeNull()
    expect(parseAppLink(`${ORIGIN}/w/acme/memories/${ID}`, ORIGIN)).toBeNull()
    expect(parseAppLink(`${ORIGIN}/w/acme/p/general/pages/${ID}/history`, ORIGIN)).toBeNull()
    expect(parseAppLink('Ship the spec', ORIGIN)).toBeNull()
  })

  it('makes cards only of a paste that holds nothing but app links', () => {
    expect(
      parsePastedLinks(`/pages/${ID}\n\n${ORIGIN}/w/a/p/b/whiteboards/${OTHER}\n`, ORIGIN),
    ).toEqual([
      { kind: 'page', id: ID },
      { kind: 'whiteboard', id: OTHER },
    ])
    expect(parsePastedLinks(`See /pages/${ID}`, ORIGIN)).toBeNull()
    expect(parsePastedLinks(`/pages/${ID}\nhello`, ORIGIN)).toBeNull()
    expect(parsePastedLinks('  \n ', ORIGIN)).toBeNull()
  })
})

describe('card state', () => {
  const entry = (state: BoardCard['state']) =>
    ({ kind: 'page', id: ID, state, breadcrumbs: [], can_restore: false }) as unknown as BoardCard

  it('follows the server, and waits only while an answer is coming', () => {
    expect(cardState(entry('available'), false)).toBe('available')
    expect(cardState(entry('removed'), true)).toBe('removed')
    expect(cardState(entry('restricted'), true)).toBe('restricted')
    expect(cardState(undefined, true)).toBe('loading')
    // Not listed and nothing on its way: it claims nothing.
    expect(cardState(undefined, false)).toBe('restricted')
  })

  it('keeps the title readable when the board is zoomed out', () => {
    expect(titleSize(1, 156)).toBe(15)
    // Zoomed out, the title grows in the scene so it reads the same on screen,
    // within the card.
    expect(titleSize(TITLE_ONLY_ZOOM / 2, 156)).toBe(47)
    expect(titleSize(0.1, 156)).toBe(47)
    expect(titleSize(3, 156)).toBe(12)
  })
})
