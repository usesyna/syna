import type { CommentNode } from './api'

/*
 * A comment body is a list of inline nodes (backend comments/schemas.py):
 * text with marks, hardBreak, userMention, pageMention and memoryCitation.
 * The composer is a small contenteditable element whose references are
 * atomic chips; these helpers go between the two.
 */

export type ReferenceKind = 'userMention' | 'pageMention' | 'memoryCitation'

const ATTRIBUTE: Record<ReferenceKind, 'userId' | 'pageId' | 'itemId'> = {
  userMention: 'userId',
  pageMention: 'pageId',
  memoryCitation: 'itemId',
}

const URL_PATTERN = /\b(https?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)\]}])/g

export function referenceNode(kind: ReferenceKind, id: string): CommentNode {
  if (kind === 'userMention') return { type: 'userMention', attrs: { userId: id } }
  if (kind === 'pageMention') return { type: 'pageMention', attrs: { pageId: id } }
  return { type: 'memoryCitation', attrs: { itemId: id } }
}

/** Plain text runs with their web addresses turned into links. */
export function linkify(text: string): CommentNode[] {
  const nodes: CommentNode[] = []
  let last = 0
  for (const match of text.matchAll(URL_PATTERN)) {
    const start = match.index
    if (start > last) nodes.push({ type: 'text', text: text.slice(last, start), marks: [] })
    nodes.push({
      type: 'text',
      text: match[0],
      marks: [{ type: 'link', attrs: { href: match[0] } }],
    })
    last = start + match[0].length
  }
  if (last < text.length) nodes.push({ type: 'text', text: text.slice(last), marks: [] })
  return nodes
}

/** Joins neighbouring text, drops empty runs and the line breaks around the whole. */
export function normalize(nodes: CommentNode[]): CommentNode[] {
  const merged: CommentNode[] = []
  for (const node of nodes) {
    const previous = merged[merged.length - 1]
    if (node.type === 'text') {
      if (!node.text) continue
      if (previous?.type === 'text' && !previous.marks?.length && !node.marks?.length) {
        merged[merged.length - 1] = { ...previous, text: previous.text + node.text }
        continue
      }
    }
    merged.push(node)
  }
  const isBlank = (node: CommentNode | undefined) =>
    node?.type === 'hardBreak' || (node?.type === 'text' && !node.text.trim())
  while (isBlank(merged[0])) merged.shift()
  while (isBlank(merged[merged.length - 1])) merged.pop()
  const first = merged[0]
  if (first?.type === 'text') merged[0] = { ...first, text: first.text.trimStart() }
  const lastIndex = merged.length - 1
  const last = merged[lastIndex]
  if (last?.type === 'text') merged[lastIndex] = { ...last, text: last.text.trimEnd() }
  return merged.filter((node) => node.type !== 'text' || node.text)
}

/** Whether a body has something to send: text that is not only spaces, or a reference. */
export function hasContent(nodes: CommentNode[]): boolean {
  return nodes.some((node) => (node.type === 'text' ? node.text.trim() : node.type !== 'hardBreak'))
}

/** The ids of the people a body mentions. */
export function mentionedUsers(nodes: CommentNode[]): string[] {
  return nodes.flatMap((node) => (node.type === 'userMention' ? [node.attrs.userId] : []))
}

// --- The composer element ---------------------------------------------------

const BLOCKS = new Set(['DIV', 'P'])
const NBSP = new RegExp(String.fromCharCode(160), 'g')

/** The body written in a composer element. */
export function readComposer(root: HTMLElement): CommentNode[] {
  const raw: CommentNode[] = []
  let text = ''
  const flush = () => {
    if (text) raw.push(...linkify(text.replace(NBSP, ' ')))
    text = ''
  }
  const walk = (node: Node, isFirst: boolean) => {
    if (node.nodeType === Node.TEXT_NODE) {
      text += node.textContent ?? ''
      return
    }
    if (!(node instanceof HTMLElement)) return
    const kind = node.dataset.reference as ReferenceKind | undefined
    if (kind && node.dataset.id) {
      flush()
      raw.push(referenceNode(kind, node.dataset.id))
      return
    }
    if (node.tagName === 'BR') {
      flush()
      // The last line break of a block only keeps an empty line open.
      if (node.nextSibling !== null || node.parentElement === root) {
        raw.push({ type: 'hardBreak' })
      }
      return
    }
    if (BLOCKS.has(node.tagName) && !isFirst) {
      flush()
      raw.push({ type: 'hardBreak' })
    }
    node.childNodes.forEach((child, index) => walk(child, index === 0))
  }
  root.childNodes.forEach((child, index) => walk(child, index === 0))
  flush()
  return normalize(raw)
}

/** A chip standing for a reference in the composer: atomic, labelled, removable as a whole. */
export function referenceChip(kind: ReferenceKind, id: string, label: string): HTMLElement {
  const chip = document.createElement('span')
  chip.contentEditable = 'false'
  chip.dataset.reference = kind
  chip.dataset.id = id
  chip.className = 'syna-comment-chip'
  chip.textContent = kind === 'userMention' ? `@${label}` : label
  return chip
}

/** Fills a composer element with a body, to edit a comment. */
export function writeComposer(
  root: HTMLElement,
  nodes: CommentNode[],
  label: (kind: ReferenceKind, id: string) => string,
): void {
  root.replaceChildren()
  for (const node of nodes) {
    if (node.type === 'text') root.append(document.createTextNode(node.text))
    else if (node.type === 'hardBreak') root.append(document.createElement('br'))
    else {
      const id = (node.attrs as Record<string, string>)[ATTRIBUTE[node.type]]!
      root.append(referenceChip(node.type, id, label(node.type, id)))
    }
  }
}
