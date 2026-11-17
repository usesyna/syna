import { describe, expect, it } from 'vitest'
import { mentionsOf } from '../actions'
import { targetsOf } from '../references'
import { ownLink, withReferenceLinks } from './MessageBody'

const BOARD = '2d8f3d1e-2a4c-4c1e-9f7a-1d2e3f4a5b6c'

describe('references to whiteboards in messages', () => {
  it('turns [[whiteboard:id]] into a link the chip is drawn from', () => {
    expect(withReferenceLinks(`See [[whiteboard:${BOARD}]]`)).toBe(
      `See [whiteboard](syna:whiteboard/${BOARD})`,
    )
  })

  it('lists them among the mentions and the targets to resolve', () => {
    const mentions = mentionsOf(`Look at [[whiteboard:${BOARD.toUpperCase()}]]`)
    expect(mentions).toEqual([{ type: 'whiteboard', id: BOARD }])
    expect(targetsOf([{ mentions }])).toEqual([{ type: 'whiteboard', id: BOARD }])
  })

  it('recognises a pasted link to a page or a whiteboard of this app only', () => {
    const own = window.location.origin
    expect(ownLink(`${own}/w/acme/p/ops/whiteboards/${BOARD}`)).toEqual({
      kind: 'whiteboard',
      id: BOARD,
    })
    expect(ownLink(`${own}/w/acme/p/ops/pages/${BOARD}`)).toEqual({ kind: 'page', id: BOARD })
    expect(ownLink(`https://elsewhere.example/w/acme/p/ops/whiteboards/${BOARD}`)).toBeNull()
    expect(ownLink(`${own}/w/acme/p/ops/whiteboards/new`)).toBeNull()
  })
})
