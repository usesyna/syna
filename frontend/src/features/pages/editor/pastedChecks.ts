import type { PageEditor } from './schema'

const MARK = /^\s*\[([ xX])\]\s+/

/**
 * Checklists as Notion and Markdown tools copy them, "[x] Logo ready" in a plain list, with
 * the checkboxes a page draws; null when there are none.
 */
export function withCheckboxes(html: string): string | null {
  const page = new DOMParser().parseFromString(html, 'text/html')
  let found = false
  for (const item of page.querySelectorAll('li')) {
    const words = page.createTreeWalker(item, NodeFilter.SHOW_TEXT)
    let first = words.nextNode()
    while (first && !first.textContent?.trim()) first = words.nextNode()
    const mark = MARK.exec(first?.textContent ?? '')
    if (!first || !mark || first.parentElement?.closest('li') !== item) continue
    first.textContent = first.textContent!.slice(mark[0].length)
    const box = page.createElement('input')
    box.type = 'checkbox'
    if (mark[1] !== ' ') box.setAttribute('checked', '')
    item.prepend(box)
    found = true
  }
  return found ? page.body.innerHTML : null
}

/** The paste handler of a page. */
export function pasteInPage({
  event,
  editor,
  defaultPasteHandler,
}: {
  event: ClipboardEvent
  editor: unknown
  defaultPasteHandler: () => boolean | undefined
}): boolean | undefined {
  const data = event.clipboardData
  // What was copied from a page of Syna is already what it should be.
  const html = data?.types.includes('blocknote/html') ? '' : data?.getData('text/html')
  const checked = html && /<li/i.test(html) ? withCheckboxes(html) : null
  if (!checked) return defaultPasteHandler()
  ;(editor as PageEditor).pasteHTML(checked)
  return true
}
