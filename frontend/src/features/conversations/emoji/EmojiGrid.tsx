import { useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { QUICK_REACTIONS, recentEmoji, searchEmoji, useEmojiSections } from './data'
import type { EmojiEntry, EmojiSection } from './data'

const COLUMNS = 8

/** A row of chosen emoji shown before the standard set while nothing is typed. */
export interface LeadingSection {
  id: string
  label: string
  values: string[]
}

export interface EmojiGridProps {
  onPick: (value: string) => void
  /** Only standard emoji, without the custom ones of the workspace. */
  standardOnly?: boolean
  /** Rows before the standard set; by default the recent ones and the quick reactions. */
  leading?: LeadingSection[]
  /** Drawn above the search, outside its keyboard handling: actions such as Random. */
  header?: ReactNode
  /** False where a keyboard would cover the grid (a phone sheet). */
  autoFocus?: boolean
}

/** The searchable grid of every emoji: shared by reactions, statuses and page icons. */
export function EmojiGrid({
  onPick,
  standardOnly = false,
  leading,
  header,
  autoFocus = true,
}: EmojiGridProps) {
  const { t } = useTranslation('conversations')
  const sections = useEmojiSections({ standardOnly })
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const listRef = useRef<HTMLDivElement>(null)

  const shown = useMemo<EmojiSection[]>(() => {
    const all = sections.data ?? []
    if (query.trim()) {
      return [{ id: 'results', label: t('emoji.results'), entries: searchEmoji(all, query, 80) }]
    }
    const byValue = new Map(all.flatMap((section) => section.entries).map((e) => [e.value, e]))
    const entryOf = (value: string): EmojiEntry =>
      byValue.get(value) ?? { value, label: value, shortcodes: [], keywords: [] }
    if (leading) {
      const rows = leading
        .filter((row) => row.values.length > 0)
        .map((row) => ({ id: row.id, label: row.label, entries: row.values.map(entryOf) }))
      return [...rows, ...all]
    }
    const recent = [...new Set([...recentEmoji(), ...QUICK_REACTIONS])]
      .filter((value) => !standardOnly || !value.startsWith(':'))
      .map(entryOf)
      .slice(0, COLUMNS * 2)
    return [{ id: 'recent', label: t('emoji.recent'), entries: recent }, ...all]
  }, [sections.data, query, t, standardOnly, leading])

  const flat = useMemo(() => shown.flatMap((section) => section.entries), [shown])
  const current = flat[Math.min(active, flat.length - 1)]

  function move(event: KeyboardEvent) {
    const steps: Record<string, number> = {
      ArrowRight: 1,
      ArrowLeft: -1,
      ArrowDown: COLUMNS,
      ArrowUp: -COLUMNS,
    }
    if (event.key in steps) {
      event.preventDefault()
      const next = Math.max(0, Math.min(flat.length - 1, active + steps[event.key]!))
      setActive(next)
      listRef.current?.querySelector(`[data-index="${next}"]`)?.scrollIntoView({ block: 'nearest' })
    } else if (event.key === 'Enter' && current) {
      event.preventDefault()
      onPick(current.value)
    }
  }

  let index = 0
  return (
    <div>
      {header}
      <div onKeyDown={move}>
        <div className="border-b border-glass-divider p-2">
          <SearchField
            autoFocus={autoFocus}
            label={t('emoji.search')}
            placeholder={t('emoji.search')}
            value={query}
            onValueChange={(value) => {
              setQuery(value)
              setActive(0)
            }}
            aria-activedescendant={current ? `emoji-${active}` : undefined}
            aria-controls="emoji-grid"
          />
        </div>
        <div
          ref={listRef}
          id="emoji-grid"
          role="listbox"
          aria-label={t('emoji.label')}
          className="h-64 overflow-y-auto overscroll-contain px-2 pb-2"
        >
          {sections.isPending ? (
            <div className="grid grid-cols-8 gap-1 pt-3">
              {Array.from({ length: 24 }, (_, item) => (
                <Skeleton key={item} className="size-8 rounded-sm" />
              ))}
            </div>
          ) : null}
          {shown.map((section) => (
            <div key={section.id} role="group" aria-label={sectionLabel(section, t)}>
              <div className="sticky top-0 z-1 bg-raised pt-2 pb-1 text-xs font-semibold text-fg-subtle">
                {sectionLabel(section, t)}
              </div>
              {section.entries.length === 0 ? (
                <p className="py-3 text-sm text-fg-subtle">{t('emoji.none')}</p>
              ) : (
                <div className="grid grid-cols-8 gap-0.5">
                  {section.entries.map((entry) => {
                    const position = index++
                    return (
                      <EmojiButton
                        key={`${section.id}-${entry.value}`}
                        entry={entry}
                        index={position}
                        active={position === active}
                        onPick={onPick}
                        onHover={() => setActive(position)}
                      />
                    )
                  })}
                </div>
              )}
            </div>
          ))}
        </div>
        <div className="flex h-9 items-center gap-2 border-t border-glass-divider px-3 text-sm text-fg-muted">
          {current ? (
            <>
              {current.image ? (
                <img src={current.image} alt="" className="size-5 object-contain" />
              ) : (
                <span aria-hidden className="text-lg leading-none">
                  {current.value}
                </span>
              )}
              <span className="truncate">{current.label}</span>
              {current.shortcodes[0] ? (
                <span className="ml-auto shrink-0 font-mono text-xs text-fg-subtle">
                  :{current.shortcodes[0]}:
                </span>
              ) : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function sectionLabel(section: EmojiSection, t: TFunction<'conversations'>): string {
  if (section.id === 'custom') return t('emoji.custom')
  if (!section.id || !GROUP_IDS.has(section.id)) return section.label
  return t(`emoji.groups.${section.id as 'smileys'}`)
}

const GROUP_IDS = new Set([
  'smileys',
  'people',
  'nature',
  'food',
  'travel',
  'activities',
  'objects',
  'symbols',
  'flags',
])

function EmojiButton({
  entry,
  index,
  active,
  onPick,
  onHover,
}: {
  entry: EmojiEntry
  index: number
  active: boolean
  onPick: (value: string) => void
  onHover: () => void
}) {
  return (
    <button
      type="button"
      id={`emoji-${index}`}
      data-index={index}
      role="option"
      aria-selected={active}
      aria-label={entry.label}
      tabIndex={-1}
      onClick={() => onPick(entry.value)}
      onPointerEnter={onHover}
      className={cn(
        'grid size-9 cursor-pointer place-items-center rounded-sm text-xl leading-none',
        active ? 'bg-glass-accent' : 'hover:bg-glass-hover',
      )}
    >
      {entry.image ? (
        <img src={entry.image} alt="" className="size-6 object-contain" />
      ) : (
        entry.value
      )}
    </button>
  )
}
