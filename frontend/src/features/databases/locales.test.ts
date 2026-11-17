import { describe, expect, it } from 'vitest'
import en from './locales/en.json'
import italian from './locales/it.json'

/** Every leaf path, with the placeholders of its text. */
function leaves(value: unknown, path = ''): Record<string, string[]> {
  if (typeof value === 'string') {
    return { [path]: [...value.matchAll(/{{(\w+)}}/g)].map((match) => match[1]!).sort() }
  }
  return Object.assign(
    {},
    ...Object.entries(value as Record<string, unknown>).map(([key, item]) =>
      leaves(item, path ? `${path}.${key}` : key),
    ),
  )
}

describe('the Italian strings of databases', () => {
  it('cover every English one, with the same placeholders', () => {
    expect(leaves(italian)).toEqual(leaves(en))
  })
})
