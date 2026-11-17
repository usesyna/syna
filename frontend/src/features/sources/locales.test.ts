import { describe, expect, it } from 'vitest'
import fieldsEn from './fields/en.json'
import fieldsIt from './fields/it.json'
import en from './locales/en.json'
import italian from './locales/it.json'

/** Every leaf path, with the placeholders of its text. */
function leaves(value: unknown, path = ''): Record<string, string[]> {
  if (typeof value === 'string')
    return { [path]: [...value.matchAll(/{{(\w+)}}/g)].map((m) => m[1]!).sort() }
  if (Array.isArray(value)) {
    return Object.assign({}, ...value.map((item, index) => leaves(item, `${path}[${index}]`)))
  }
  return Object.assign(
    {},
    ...Object.entries(value as Record<string, unknown>).map(([key, item]) =>
      leaves(item, path ? `${path}.${key}` : key),
    ),
  )
}

describe('the Italian strings', () => {
  it('cover every English one, with the same placeholders', () => {
    expect(leaves(italian)).toEqual(leaves(en))
  })

  it('cover every field of the connectors', () => {
    expect(Object.keys(leaves(fieldsIt))).toEqual(Object.keys(leaves(fieldsEn)))
  })
})
