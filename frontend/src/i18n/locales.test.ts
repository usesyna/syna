import { describe, expect, it } from 'vitest'
import { resources } from './index'
import en from './en'
import itLocales from './it'

/** Every leaf path with the placeholders of its text; plural suffixes are ignored. */
function leaves(value: unknown, path = ''): Record<string, string[]> {
  if (typeof value === 'string') {
    return {
      [path.replace(/_(one|other|zero|two|few|many)$/, '')]: [...value.matchAll(/{{(\w+)}}/g)]
        .map((m) => m[1]!)
        .filter((name) => name !== 'count')
        .sort(),
    }
  }
  return Object.assign(
    {},
    ...Object.entries(value as Record<string, unknown>).map(([key, item]) =>
      leaves(item, path ? `${path}.${key}` : key),
    ),
  )
}

const namespaces: Record<string, [unknown, unknown]> = {
  common: [resources.en.common, resources.it.common],
}
for (const [path, strings] of Object.entries(en)) {
  const name = path.split('/')[2]!
  namespaces[name] = [strings, itLocales[path.replace('/en.json', '/it.json')]]
}

describe('the Italian strings of each namespace', () => {
  for (const [name, [english, italian]] of Object.entries(namespaces)) {
    it(`cover every English one in ${name}, with the same placeholders`, () => {
      expect(italian).toBeDefined()
      expect(leaves(italian)).toEqual(leaves(english))
    })
  }
})
