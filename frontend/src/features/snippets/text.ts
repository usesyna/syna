export interface SnippetBlock {
  type: string
  content?: unknown
  children?: SnippetBlock[]
}

/** The Markdown of a snippet, written by the editor's own `write`. */
export function snippetMarkdown(
  blocks: SnippetBlock[],
  write: (blocks: SnippetBlock[]) => string,
): string {
  return write(blocks).replace(/\\\n /g, '\\\n').trim()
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
