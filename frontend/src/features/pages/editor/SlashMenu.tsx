import { useDictionary } from '@blocknote/react'
import type { DefaultReactSuggestionItem, SuggestionMenuProps } from '@blocknote/react'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Kbd } from '@/components/ui/Kbd'
import { cn } from '@/lib/cn'
import { useWritingControls, WritingSlashNotice } from './WritingTools'

const HELP_ID = 'bn-suggestion-menu-help'

const APPLE = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.userAgent)

/** "⌘-Alt-1" as the palette writes it: "⌘⌥1" on Apple devices, "Ctrl+Alt+1" elsewhere. */
export function shortcutLabel(badge: string, apple = APPLE): string {
  const keys = badge.replace(/-([a-z])$/, (_, key: string) => `-${key.toUpperCase()}`)
  if (!apple) return keys.replaceAll('-', '+')
  return keys
    .replace(/\bAlt\b/g, '⌥')
    .replace(/\bShift\b/g, '⇧')
    .replace(/\bCtrl\b/g, '⌃')
    .replaceAll('-', '')
}

/**
 * The "/" menu of blocks, in the same box as the "@" menu: one compact row per block, and
 * under the list the help of the highlighted block, when it has one.
 */
export function SlashMenu({
  items,
  selectedIndex,
  onItemClick,
}: SuggestionMenuProps<DefaultReactSuggestionItem>) {
  const { t } = useTranslation('pages')
  const dictionary = useDictionary()
  const writing = useWritingControls()
  const listRef = useRef<HTMLDivElement>(null)
  const help = selectedIndex === undefined ? undefined : items[selectedIndex]?.subtext

  // The chosen row stays in view as the arrows move, scrolling the list alone, never the page.
  useEffect(() => {
    const list = listRef.current
    const row = list?.querySelector<HTMLElement>(`#bn-suggestion-menu-item-${selectedIndex}`)
    if (!list || !row) return
    const top = row.offsetTop
    if (top < list.scrollTop) list.scrollTop = top
    else if (top + row.offsetHeight > list.scrollTop + list.clientHeight)
      list.scrollTop = top + row.offsetHeight - list.clientHeight
  }, [selectedIndex])

  return (
    <div
      id="bn-suggestion-menu"
      role="listbox"
      aria-label={t('editor.blocks')}
      className="flex max-h-[inherit] w-88 max-w-[calc(100vw-2rem)] flex-col overflow-hidden glass rounded-lg text-sm text-fg"
    >
      <div ref={listRef} className="relative max-h-80 min-h-0 overflow-y-auto p-1">
        {items.map((item, index) => (
          <div key={`${item.group}-${item.title}`}>
            {item.group && (index === 0 || items[index - 1]!.group !== item.group) ? (
              <div
                className="px-2 pt-2 pb-1 text-xs font-semibold text-fg-subtle"
                role="presentation"
              >
                {item.group}
              </div>
            ) : null}
            <div
              id={`bn-suggestion-menu-item-${index}`}
              role="option"
              aria-selected={index === selectedIndex}
              aria-describedby={index === selectedIndex && help ? HELP_ID : undefined}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => onItemClick?.(item)}
              className={cn(
                'flex h-8 pointer-coarse:h-11 cursor-pointer items-center gap-2.5 rounded-md px-2 transition-colors duration-(--duration-fast)',
                index === selectedIndex ? 'bg-glass-accent' : 'hover:bg-glass-hover',
              )}
            >
              <span
                aria-hidden
                className="flex size-4 shrink-0 items-center justify-center text-fg-subtle [&>svg]:size-4"
              >
                {item.icon}
              </span>
              <span className="min-w-0 flex-1 truncate">{item.title}</span>
              {item.badge ? <Kbd className="shrink-0">{shortcutLabel(item.badge)}</Kbd> : null}
            </div>
          </div>
        ))}
        {items.length === 0 ? (
          <div className="flex h-8 items-center px-2 text-fg-subtle" role="presentation">
            {dictionary.suggestion_menu.no_items_title}
          </div>
        ) : null}
      </div>
      {help ? (
        <p
          id={HELP_ID}
          className="border-t border-glass-divider px-3 py-1.5 text-xs text-fg-subtle"
        >
          {help}
        </p>
      ) : null}
      {writing?.noModel ? <WritingSlashNotice workspaceSlug={writing.workspaceSlug} /> : null}
    </div>
  )
}
