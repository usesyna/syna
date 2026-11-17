import { useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { QUICK_REACTIONS, recentEmoji, rememberEmoji, searchEmoji, useEmojiSections } from './data'
import type { EmojiEntry, EmojiSection } from './data'

const COLUMNS = 8

interface EmojiPickerProps {
  onPick: (value: string) => void
  children: ReactNode
  open?: boolean
  onOpenChange?: (open: boolean) => void
  side?: 'top' | 'bottom' | 'left' | 'right'
  align?: 'start' | 'center' | 'end'
  /** Only standard emoji, without the custom ones of the workspace. */
  standardOnly?: boolean
}

/** Chooses an emoji: search in the language of the interface, recent ones first. */
export function EmojiPicker({
  onPick,
  children,
  open,
  onOpenChange,
  side = 'top',
  align = 'end',
  standardOnly = false,
}: EmojiPickerProps) {
  const [ownOpen, setOwnOpen] = useState(false)
  const isOpen = open ?? ownOpen
  const setOpen = onOpenChange ?? setOwnOpen
  return (
    <Popover open={isOpen} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent
        side={side}
        align={align}
        className="w-[min(22rem,calc(100vw-1rem))] p-0"
        onCloseAutoFocus={(event) => event.preventDefault()}
      >
        {isOpen ? (
          <EmojiGrid
            standardOnly={standardOnly}
            onPick={(value) => {
              rememberEmoji(value)
              onPick(value)
              setOpen(false)
            }}
          />
        ) : null}
      </PopoverContent>
    </Popover>
  )
}

function EmojiGrid({
  onPick,
  standardOnly,
}: {
  onPick: (value: string) => void
  standardOnly: boolean
}) {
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
    const recent = [...new Set([...recentEmoji(), ...QUICK_REACTIONS])]
      .filter((value) => !standardOnly || !value.startsWith(':'))
      .map((value) => byValue.get(value) ?? { value, label: value, shortcodes: [], keywords: [] })
      .slice(0, COLUMNS * 2)
    return [{ id: 'recent', label: t('emoji.recent'), entries: recent }, ...all]
  }, [sections.data, query, t, standardOnly])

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
    <div onKeyDown={move}>
      <div className="border-b border-glass-divider p-2">
        <SearchField
          autoFocus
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
  )
}

function sectionLabel(section: EmojiSection, t: TFunction<'conversations'>): string {
  if (section.id === 'custom') return t('emoji.custom')
  if (section.id === 'recent' || section.id === 'results') return section.label
  return t(`emoji.groups.${section.id as 'smileys'}`)
}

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
