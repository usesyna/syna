/*
 * The composer writes Markdown, the format of message bodies (backend
 * messaging/schemas.py), and reads it back to edit a message.
 *
 * Only what the composer offers is written: paragraphs, quotes, lists, code
 * blocks, bold, italic, strikethrough, inline code, links and references
 * (`[[user:<id>]]` and the like). The text people type is escaped, so that a
 * stray `*` or `_` stays a character.
 */

export type ReferenceKind =
  'user' | 'group' | 'channel' | 'page' | 'whiteboard' | 'memory' | 'everyone' | 'here' | 'syna'

export interface Styles {
  bold?: boolean
  italic?: boolean
  strike?: boolean
  code?: boolean
}

export type Inline =
  | { type: 'text'; text: string; styles: Styles }
  | { type: 'link'; href: string; content: { type: 'text'; text: string; styles: Styles }[] }
  | { type: 'userMention'; props: { userId: string } }
  | { type: 'groupMention'; props: { groupId: string } }
  | { type: 'channelMention'; props: { conversationId: string } }
  | { type: 'broadcastMention'; props: { kind: 'everyone' | 'here' } }
  | { type: 'synaMention'; props: Record<string, never> }
  | { type: 'pageMention'; props: { pageId: string } }
  | { type: 'whiteboardMention'; props: { whiteboardId: string } }
  | { type: 'memoryCitation'; props: { itemId: string } }

export type BlockType = 'paragraph' | 'quote' | 'bulletListItem' | 'numberedListItem' | 'codeBlock'

export interface Block {
  type: BlockType
  content: Inline[]
  children?: Block[]
  props?: Record<string, unknown>
}

// --- Writing ----------------------------------------------------------------

function escapeText(text: string): string {
  return text.replace(/([\\`*_[\]~<>|])/g, '\\$1').replace(/\n/g, '\\\n')
}

/** Escapes what would start a block at the beginning of a line. */
function escapeLineStart(line: string): string {
  return line.replace(/^(\s*)([#>+-]|\d+[.)])(?=\s|$)/, (_, space: string, mark: string) =>
    /^\d/.test(mark) ? `${space}${mark.replace(/([.)])$/, '\\$1')}` : `${space}\\${mark}`,
  )
}

function codeSpan(text: string): string {
  const fence = text.includes('`') ? '``' : '`'
  const pad = text.startsWith('`') || text.endsWith('`') ? ' ' : ''
  return `${fence}${pad}${text}${pad}${fence}`
}

function styled(text: string, styles: Styles): string {
  if (!text) return ''
  if (styles.code) return codeSpan(text)
  // Markers must touch the words: spaces at the edges stay outside.
  const [, lead, core, trail] = /^(\s*)([\s\S]*?)(\s*)$/.exec(text)!
  if (!core) return escapeText(text)
  let out = escapeText(core)
  if (styles.strike) out = `~~${out}~~`
  if (styles.italic) out = `_${out}_`
  if (styles.bold) out = `**${out}**`
  return `${escapeText(lead!)}${out}${escapeText(trail!)}`
}

export function inlineToMarkdown(content: Inline[]): string {
  return content
    .map((item) => {
      switch (item.type) {
        case 'text':
          return styled(item.text, item.styles)
        case 'link': {
          const text = item.content.map((part) => styled(part.text, part.styles)).join('')
          return `[${text || escapeText(item.href)}](${item.href.replace(/[()\s]/g, encodeURIComponent)})`
        }
        case 'userMention':
          return `[[user:${item.props.userId}]]`
        case 'groupMention':
          return `[[group:${item.props.groupId}]]`
        case 'channelMention':
          return `[[channel:${item.props.conversationId}]]`
        case 'broadcastMention':
          return `[[${item.props.kind}]]`
        case 'synaMention':
          return '[[syna]]'
        case 'pageMention':
          return `[[page:${item.props.pageId}]]`
        case 'whiteboardMention':
          return `[[whiteboard:${item.props.whiteboardId}]]`
        case 'memoryCitation':
          return `[[memory:${item.props.itemId}]]`
      }
      return ''
    })
    .join('')
}

function plainText(content: Inline[]): string {
  return content.map((item) => (item.type === 'text' ? item.text : '')).join('')
}

function blockLines(block: Block, index: number, indent: string): string[] {
  const text = inlineToMarkdown(block.content)
  const children = blocksToLines(block.children ?? [], indent + '   ')
  switch (block.type) {
    case 'codeBlock': {
      const code = plainText(block.content)
      const fence = code.includes('```') ? '````' : '```'
      const language = typeof block.props?.language === 'string' ? block.props.language : ''
      return [`${fence}${language === 'text' ? '' : language}`, ...code.split('\n'), fence].map(
        (line) => indent + line,
      )
    }
    case 'quote':
      return text.split('\n').map((line) => `${indent}> ${line}`)
    case 'bulletListItem':
      return [`${indent}- ${text}`, ...children]
    case 'numberedListItem':
      return [`${indent}${index}. ${text}`, ...children]
    default:
      return [...text.split('\n').map((line) => indent + escapeLineStart(line)), ...children]
  }
}

const isList = (block: Block) =>
  block.type === 'bulletListItem' || block.type === 'numberedListItem'

function blocksToLines(blocks: Block[], indent = ''): string[] {
  const lines: string[] = []
  let number = 0
  blocks.forEach((block, position) => {
    const previous = blocks[position - 1]
    number = block.type === 'numberedListItem' && previous?.type === block.type ? number + 1 : 1
    // List items stay together; anything else is its own paragraph.
    if (previous && !(isList(previous) && isList(block) && previous.type === block.type)) {
      lines.push('')
    }
    lines.push(...blockLines(block, number, indent))
  })
  return lines
}

const isBlank = (block: Block) =>
  block.type === 'paragraph' &&
  !block.children?.length &&
  block.content.every((item) => item.type === 'text' && !item.text.trim())

/** The Markdown body of a message; empty when nothing was written. */
export function blocksToMarkdown(blocks: Block[]): string {
  const kept = [...blocks]
  while (kept.length && isBlank(kept[0]!)) kept.shift()
  while (kept.length && isBlank(kept.at(-1)!)) kept.pop()
  // Empty paragraphs in the middle are breathing room the person left: keep one.
  const compact = kept.filter((block, index) => !(isBlank(block) && isBlank(kept[index - 1]!)))
  return blocksToLines(compact.filter((block) => !isBlank(block))).join('\n')
}

// --- Reading ----------------------------------------------------------------

const REFERENCE =
  /^\[\[(?:(user|group|channel|page|whiteboard|memory):([0-9a-fA-F-]{36})|(everyone|here|syna))\]\]/

function referenceInline(kind: string, id: string): Inline {
  switch (kind) {
    case 'user':
      return { type: 'userMention', props: { userId: id } }
    case 'group':
      return { type: 'groupMention', props: { groupId: id } }
    case 'channel':
      return { type: 'channelMention', props: { conversationId: id } }
    case 'page':
      return { type: 'pageMention', props: { pageId: id } }
    case 'whiteboard':
      return { type: 'whiteboardMention', props: { whiteboardId: id } }
    default:
      return { type: 'memoryCitation', props: { itemId: id } }
  }
}

/** Reads the inline Markdown the composer writes. Anything else stays as text. */
export function markdownToInline(source: string, base: Styles = {}): Inline[] {
  const out: Inline[] = []
  const push = (text: string, styles: Styles) => {
    if (!text) return
    const last = out.at(-1)
    if (last?.type === 'text' && JSON.stringify(last.styles) === JSON.stringify(styles)) {
      last.text += text
    } else {
      out.push({ type: 'text', text, styles: { ...styles } })
    }
  }
  let index = 0
  let plain = ''
  const flush = () => {
    push(plain, base)
    plain = ''
  }
  while (index < source.length) {
    const rest = source.slice(index)
    const char = source[index]!
    if (char === '\\' && index + 1 < source.length) {
      const next = source[index + 1]!
      plain += next === '\n' ? '\n' : next
      index += 2
      continue
    }
    const reference = REFERENCE.exec(rest)
    if (reference) {
      flush()
      const [whole, kind, id, broadcast] = reference
      out.push(
        broadcast === 'syna'
          ? { type: 'synaMention', props: {} }
          : broadcast
            ? { type: 'broadcastMention', props: { kind: broadcast as 'everyone' | 'here' } }
            : referenceInline(kind!, id!),
      )
      index += whole.length
      continue
    }
    const code = /^(`+)([\s\S]*?[^`])\1(?!`)/.exec(rest)
    if (code) {
      flush()
      const text = code[2]!
      push(text.startsWith(' ') && text.endsWith(' ') ? text.slice(1, -1) : text, {
        ...base,
        code: true,
      })
      index += code[0].length
      continue
    }
    const link = /^\[((?:\\.|[^\]\\])*)\]\(([^)\s]+)\)/.exec(rest)
    if (link) {
      flush()
      const content = markdownToInline(link[1]!, base).filter(
        (item): item is Extract<Inline, { type: 'text' }> => item.type === 'text',
      )
      out.push({ type: 'link', href: decodeURIComponent(link[2]!), content })
      index += link[0].length
      continue
    }
    const marks: [RegExp, keyof Styles][] = [
      [/^\*\*((?:\\.|[^\\])+?)\*\*/, 'bold'],
      [/^~~((?:\\.|[^\\])+?)~~/, 'strike'],
      [/^_((?:\\.|[^\\_])+?)_(?![\p{L}\p{N}])/u, 'italic'],
      [/^\*((?:\\.|[^\\*])+?)\*/, 'italic'],
    ]
    const before = source[index - 1]
    const mark = marks.find(
      ([pattern, style]) =>
        pattern.test(rest) && !(style === 'italic' && before && /[\p{L}\p{N}]/u.test(before)),
    )
    if (mark) {
      flush()
      const [pattern, style] = mark
      const match = pattern.exec(rest)!
      for (const item of markdownToInline(match[1]!, { ...base, [style]: true })) {
        if (item.type === 'text') push(item.text, item.styles)
        else out.push(item)
      }
      index += match[0].length
      continue
    }
    plain += char
    index += 1
  }
  flush()
  return out
}

function unescapeLineStart(line: string): string {
  return line.replace(/^(\s*)\\([#>+-])/, '$1$2').replace(/^(\s*\d+)\\([.)])/, '$1$2')
}

/** Reads a message body back into blocks, to edit it. */
export function markdownToBlocks(markdown: string): Block[] {
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n')
  const blocks: Block[] = []
  let paragraph: string[] = []
  const endParagraph = () => {
    if (paragraph.length) {
      // A backslash at the end of a line is a line break inside the paragraph.
      const text = paragraph
        .map((line, index) => (index < paragraph.length - 1 ? line.replace(/\\$/, '') : line))
        .join('\n')
      blocks.push({ type: 'paragraph', content: markdownToInline(text) })
    }
    paragraph = []
  }
  let index = 0
  while (index < lines.length) {
    const line = lines[index]!
    const fence = /^(`{3,})(.*)$/.exec(line)
    if (fence) {
      endParagraph()
      const code: string[] = []
      index += 1
      while (index < lines.length && lines[index] !== fence[1]) {
        code.push(lines[index]!)
        index += 1
      }
      index += 1
      blocks.push({
        type: 'codeBlock',
        content: code.length ? [{ type: 'text', text: code.join('\n'), styles: {} }] : [],
        props: fence[2] ? { language: fence[2].trim() } : undefined,
      })
      continue
    }
    const quote = /^> ?(.*)$/.exec(line)
    const bullet = /^\s*[-*+] (.*)$/.exec(line)
    const numbered = /^\s*\d+[.)] (.*)$/.exec(line)
    if (quote || bullet || numbered) endParagraph()
    if (quote) {
      const previous = blocks.at(-1)
      const content = markdownToInline(quote[1]!.replace(/\\$/, ''))
      if (previous?.type === 'quote' && lines[index - 1]?.startsWith('>')) {
        previous.content.push({ type: 'text', text: '\n', styles: {} }, ...content)
      } else {
        blocks.push({ type: 'quote', content })
      }
    } else if (bullet) {
      blocks.push({ type: 'bulletListItem', content: markdownToInline(bullet[1]!) })
    } else if (numbered) {
      blocks.push({ type: 'numberedListItem', content: markdownToInline(numbered[1]!) })
    } else if (!line.trim()) {
      endParagraph()
    } else {
      paragraph.push(unescapeLineStart(line))
    }
    index += 1
  }
  endParagraph()
  return blocks.length ? blocks : [{ type: 'paragraph', content: [] }]
}

/** The references of a body, to check who a message mentions before it is sent. */
export function mentionedUsers(blocks: Block[]): string[] {
  const found = new Set<string>()
  const walk = (list: Block[]) => {
    for (const block of list) {
      for (const item of block.content) {
        if (item.type === 'userMention') found.add(item.props.userId)
      }
      walk(block.children ?? [])
    }
  }
  walk(blocks)
  return [...found]
}
