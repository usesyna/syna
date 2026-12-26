interface SnippetInline {
  type: string
  text?: string
  styles?: Record<string, unknown>
  content?: SnippetInline[]
}

export interface SnippetBlock {
  type: string
  content?: unknown
  children?: SnippetBlock[]
}

/** The characters people type stay characters: "a_b" is no italic. The editor does it for "<". */
function escaped(inline: SnippetInline): SnippetInline {
  if (inline.content) return { ...inline, content: inline.content.map(escaped) }
  if (inline.text === undefined || inline.styles?.code) return inline
  return { ...inline, text: inline.text.replace(/[\\*_`~]/g, '\\$&') }
}

/** A paragraph that starts with "- " or "1. " is no list. */
function plainStart([first, ...rest]: SnippetInline[]): SnippetInline[] {
  if (first?.text === undefined) return first ? [first, ...rest] : []
  const text = first.text.replace(/^(\d+)?([#>+.)-]+)(?=\s)/, '$1\\$2')
  return [{ ...first, text }, ...rest]
}

function escapedBlock(block: SnippetBlock): SnippetBlock {
  const inline =
    Array.isArray(block.content) && block.type !== 'codeBlock'
      ? (block.content as SnippetInline[]).map(escaped)
      : null
  return {
    ...block,
    content: inline ? (block.type === 'paragraph' ? plainStart(inline) : inline) : block.content,
    children: block.children?.map(escapedBlock),
  }
}

/** The Markdown of a snippet, written by the editor's own `write`. */
export function snippetMarkdown(
  blocks: SnippetBlock[],
  write: (blocks: SnippetBlock[]) => string,
): string {
  return write(blocks.map(escapedBlock)).replace(/\\\n /g, '\\\n').trim()
}

/** A message has no titles nor boxes to tick: they become bold lines and signs. */
export function snippetForMessage(body: string): string {
  let code = false
  return body
    .split('\n')
    .map((line) => {
      if (/^\s*```/.test(line)) code = !code
      if (code) return line
      return line
        .replace(/^#{1,6}\s+(.+?)\s*$/, (_, title: string) => `**${title.replace(/\*\*/g, '')}**`)
        .replace(/^(\s*[-*+]) \[ \] /, '$1 ☐ ')
        .replace(/^(\s*[-*+]) \[[xX]\] /, '$1 ☑ ')
    })
    .join('\n')
}
