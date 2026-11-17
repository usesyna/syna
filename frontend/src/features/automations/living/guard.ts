/*
 * A living block is written by its rule: people read it, cite it, move it or
 * remove it as a whole, but do not type into it. Changes from the shared
 * document (the rule's writes, other people) always pass; local changes that
 * touch the inside of a living block without covering all of it are refused.
 */
import { createExtension } from '@blocknote/core'
import { setBlockUi } from './uiState'

interface Region {
  from: number
  to: number
  ruleId: string
}

interface NodeLike {
  type: { name: string }
  nodeSize: number
  firstChild: NodeLike | null
  attrs: Record<string, unknown>
  descendants: (visit: (node: NodeLike, pos: number) => boolean | void) => void
}

interface StepLike {
  getMap: () => { forEach: (visit: (from: number, to: number) => void) => void }
  toJSON: () => { pos?: number; from?: number; to?: number }
}

interface TransactionLike {
  docChanged: boolean
  before: NodeLike
  steps: StepLike[]
  mapping: {
    slice: (from: number, to?: number) => { map: (pos: number, assoc?: number) => number }
  }
  getMeta: (key: string) => unknown
}

let bypass = 0

/** Runs a change of the editor's own making that may rewrite a living block, such as moving it. */
export function asOwnChange<T>(change: () => T): T {
  bypass += 1
  try {
    return change()
  } finally {
    bypass -= 1
  }
}

function regions(doc: NodeLike): Region[] {
  const found: Region[] = []
  doc.descendants((node, pos) => {
    if (node.type.name !== 'blockContainer') return true
    const first = node.firstChild
    if (first?.type.name === 'livingBlock') {
      found.push({ from: pos, to: pos + node.nodeSize, ruleId: String(first.attrs.ruleId ?? '') })
      return false
    }
    return true
  })
  return found
}

/** The living block a transaction would change partly, if any. */
export function refusedRegion(tr: TransactionLike): Region | null {
  if (!tr.docChanged || bypass > 0 || tr.getMeta('y-sync$')) return null
  const living = regions(tr.before)
  if (!living.length) return null
  for (let index = 0; index < tr.steps.length; index += 1) {
    const step = tr.steps[index]!
    const mapping = tr.mapping.slice(0, index)
    const here = living.map((region) => ({
      ...region,
      from: mapping.map(region.from, 1),
      to: mapping.map(region.to, -1),
    }))
    const touched: [number, number][] = []
    step.getMap().forEach((from, to) => touched.push([from, to]))
    const json = step.toJSON()
    if (typeof json.pos === 'number') touched.push([json.pos, json.pos + 1])
    else if (touched.length === 0 && typeof json.from === 'number') {
      touched.push([json.from, json.to ?? json.from])
    }
    for (const [from, to] of touched) {
      const hit = here.find(
        (region) =>
          from < region.to && to > region.from && !(from <= region.from && to >= region.to),
      )
      if (hit) return hit
    }
  }
  return null
}

export const livingBlockGuard = createExtension(({ editor }) => ({
  key: 'livingBlockGuard',
  mount: () =>
    editor.onBeforeChange(({ tr }) => {
      const refused = refusedRegion(tr as unknown as TransactionLike)
      if (!refused) return true
      setBlockUi(refused.ruleId, { refused: true })
      return false
    }),
}))
