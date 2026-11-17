import { describe, expect, it } from 'vitest'
import { EMOJI_NAME, fileProblem, nameFromFile, withCustomEmoji } from './custom'
import type { CustomEmoji } from './custom'

const parrot = {
  id: 'e1',
  name: 'party-parrot',
  url: '/x',
  created_at: '',
  created_by_id: null,
} as CustomEmoji
const known = new Map([[':party-parrot:', parrot]])

describe('withCustomEmoji', () => {
  it('turns a known :name: into a link the renderer draws as a picture', () => {
    expect(withCustomEmoji('nice :party-parrot:!', known)).toBe(
      'nice [:party-parrot:](syna:emoji/e1)!',
    )
  })

  it('leaves unknown names and code alone', () => {
    expect(withCustomEmoji('a :nope: b', known)).toBe('a :nope: b')
    expect(withCustomEmoji('`:party-parrot:` ok', known)).toBe('`:party-parrot:` ok')
    expect(withCustomEmoji('```\n:party-parrot:\n```', known)).toBe('```\n:party-parrot:\n```')
  })

  it('does nothing without custom emoji', () => {
    expect(withCustomEmoji(':party-parrot:', new Map())).toBe(':party-parrot:')
  })
})

describe('names and files', () => {
  it('accepts the names the API accepts', () => {
    expect(EMOJI_NAME.test('party-parrot')).toBe(true)
    expect(EMOJI_NAME.test('+1_team')).toBe(false)
    expect(EMOJI_NAME.test('Party')).toBe(false)
    expect(EMOJI_NAME.test('a'.repeat(49))).toBe(false)
  })

  it('suggests a name from the file name', () => {
    expect(nameFromFile('Party Parrot.PNG')).toBe('party-parrot')
    expect(nameFromFile('__weird name!!.gif')).toBe('weird-name')
  })

  it('refuses a wrong type or a file over the limit', () => {
    expect(fileProblem({ type: 'image/jpeg', size: 10 })).toBe('type')
    expect(fileProblem({ type: 'image/png', size: 129 * 1024 })).toBe('size')
    expect(fileProblem({ type: 'image/gif', size: 1024 })).toBeNull()
  })
})
