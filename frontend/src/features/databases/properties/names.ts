import type { Property } from '../model/types'

export function uniquePropertyName(base: string, properties: Property[]): string {
  const taken = new Set(properties.map((prop) => prop.name.toLocaleLowerCase()))
  if (!taken.has(base.toLocaleLowerCase())) return base
  for (let index = 2; ; index += 1) {
    const candidate = `${base} ${index}`
    if (!taken.has(candidate.toLocaleLowerCase())) return candidate
  }
}
