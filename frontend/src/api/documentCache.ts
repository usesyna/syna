// The editor registers idle sessions here without making the shell import Yjs.
const idle = new Set<() => void>()
let generation = 0

export function documentCacheGeneration() {
  return generation
}

export function registerIdleDocument(drop: () => void) {
  idle.add(drop)
  return () => idle.delete(drop)
}

export function dropIdleDocuments() {
  generation += 1
  for (const drop of idle) drop()
}
