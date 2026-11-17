import type { Workspace } from '@/api/hooks'
import { isGuest } from '@/features/guests/access'
import type { Block, Inline } from './markdown'

/*
 * Asking Syna from the composer. The server answers only a real mention node
 * (`[[syna]]`, backend messaging/assistant.py) posted from a browser session,
 * and never reads plain text as one: the composer offers the node in its "@"
 * menu and turns "@Syna" typed in full into it before sending.
 */

/**
 * Whether Syna is offered in this composer. A guest reads nothing of the memory, so an answer
 * written from what they can read would always be empty; an edit never wakes the assistant.
 */
export function mayAskSyna(workspace: Pick<Workspace, 'role'>, editing: boolean): boolean {
  return !editing && !isGuest(workspace)
}

// "@Syna" as a word of its own: not inside an address or a longer name, not "@syna.example".
const TYPED = /(?<![\p{L}\p{N}_.@/-])@syna(?![\p{L}\p{N}_@-]|\.[\p{L}\p{N}])/giu

const hasNode = (blocks: Block[]): boolean =>
  blocks.some(
    (block) =>
      block.content.some((item) => item.type === 'synaMention') || hasNode(block.children ?? []),
  )

function convertInline(content: Inline[]): Inline[] {
  const out: Inline[] = []
  for (const item of content) {
    // Inline code and links keep what was typed: only plain words become a mention.
    if (item.type !== 'text' || item.styles.code) {
      out.push(item)
      continue
    }
    let last = 0
    for (const match of item.text.matchAll(TYPED)) {
      const start = match.index
      if (start > last) out.push({ ...item, text: item.text.slice(last, start) })
      out.push({ type: 'synaMention', props: {} })
      last = start + match[0].length
    }
    if (last === 0) out.push(item)
    else if (last < item.text.length) out.push({ ...item, text: item.text.slice(last) })
  }
  return out
}

function convertBlocks(blocks: Block[]): Block[] {
  return blocks.map((block) =>
    block.type === 'codeBlock'
      ? block
      : {
          ...block,
          content: convertInline(block.content),
          children: block.children ? convertBlocks(block.children) : block.children,
        },
  )
}

/**
 * The message as if "@Syna" typed in full had been chosen from the menu. A message that
 * already mentions Syna through the menu is left as it is.
 */
export function withTypedSyna(blocks: Block[]): Block[] {
  return hasNode(blocks) ? blocks : convertBlocks(blocks)
}

/** Whether the body of a message asks Syna (the reference the server answers). */
export function asksSyna(mentions: { type: string }[]): boolean {
  return mentions.some((mention) => mention.type === 'syna')
}
