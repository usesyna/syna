import { SmilePlus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Tooltip } from '@/components/ui/Tooltip'
import { cn } from '@/lib/cn'
import type { Reaction } from '../api'
import { EmojiPicker } from '../emoji/EmojiPicker'
import { useCustomEmoji } from '../emoji/custom'
import type { PeopleDirectory } from '../people'

/** The reactions under a message: one chip per emoji, the person's own ones marked. */
export function Reactions({
  reactions,
  people,
  onToggle,
}: {
  reactions: Reaction[]
  people: PeopleDirectory
  onToggle: (emoji: string) => void
}) {
  const { t } = useTranslation('conversations')
  const custom = useCustomEmoji()
  // What was there when the message was drawn stays still: only what arrives after it moves.
  const [settled] = useState(() => new Map(reactions.map((item) => [item.emoji, item.count])))
  if (!reactions.length) return null
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1">
      {reactions.map((reaction) => {
        const mine = reaction.user_ids.includes(people.me)
        const names = [
          ...reaction.user_ids.map((id) =>
            id === people.me ? t('reactions.you') : (people.name(id) ?? t('people.someone')),
          ),
          ...reaction.names,
        ]
        const who = t('reactions.who', { names: names.join(', '), emoji: reaction.emoji })
        return (
          <Tooltip key={reaction.emoji} content={who}>
            <button
              type="button"
              aria-pressed={mine}
              aria-label={t('reactions.label', { emoji: reaction.emoji, count: reaction.count })}
              onClick={() => onToggle(reaction.emoji)}
              className={cn(
                'inline-flex h-6 cursor-pointer items-center gap-1 rounded-sm border px-1.5 text-xs font-semibold tabular-nums pointer-coarse:h-8 pointer-coarse:px-2',
                'transition-colors duration-(--duration-fast) ease-out',
                !settled.has(reaction.emoji) &&
                  'motion-safe:animate-[syna-pop-in_var(--duration-base)_var(--ease-spring)]',
                mine
                  ? 'border-secondary-text/40 bg-secondary-soft text-secondary-text'
                  : 'border-border bg-subtle text-fg-muted hover:border-border-strong',
              )}
            >
              {custom.byValue.get(reaction.emoji) ? (
                <img
                  src={custom.byValue.get(reaction.emoji)!.url}
                  alt=""
                  className="size-4 object-contain"
                />
              ) : (
                <span className="text-sm leading-none">{reaction.emoji}</span>
              )}
              <span
                key={reaction.count}
                className={cn(
                  settled.get(reaction.emoji) !== reaction.count &&
                    'motion-safe:animate-[syna-count-in_var(--duration-base)_var(--ease-out)]',
                )}
              >
                {reaction.count}
              </span>
            </button>
          </Tooltip>
        )
      })}
      <EmojiPicker onPick={onToggle} side="top" align="start">
        <button
          type="button"
          aria-label={t('reactions.add')}
          className="inline-grid h-6 w-7 cursor-pointer place-items-center rounded-sm border border-transparent text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-hover/message:opacity-100 group-focus-within/message:opacity-100 hover:border-border hover:bg-subtle focus-visible:opacity-100 pointer-coarse:h-8 pointer-coarse:w-9 pointer-coarse:opacity-100"
        >
          <SmilePlus aria-hidden className="size-3.5" />
        </button>
      </EmojiPicker>
    </div>
  )
}
