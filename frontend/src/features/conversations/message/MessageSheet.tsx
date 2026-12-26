import { MessageSquareText, SmilePlus } from 'lucide-react'
import { Fragment, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { menuSeparatorClasses } from '@/components/ui/DropdownMenu'
import { iconLg } from '@/components/ui/icon'
import { PhoneSheet, PhoneSheetItem } from '@/components/ui/PhoneSheet'
import { quickReactions, rememberEmoji } from '../emoji/data'
import { EmojiGrid } from '../emoji/EmojiGrid'
import { Glyph } from '../emoji/Glyph'
import type { MessageAction } from './actions'

const reactionClasses =
  'press grid h-11 min-w-0 flex-1 cursor-pointer place-items-center rounded-md text-xl leading-none active:bg-glass-active focus-visible:shadow-focus focus-visible:outline-none'

/** What can be done with a message on a touch screen, where no toolbar appears on hover. */
export function MessageSheet({
  open,
  onOpenChange,
  picking,
  onPickingChange,
  author,
  moment,
  actions,
  onReact,
  onReply,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Shows every emoji in place of the actions. */
  picking: boolean
  onPickingChange: (picking: boolean) => void
  author: string
  /** When it was written, in full. */
  moment: string
  actions: MessageAction[]
  onReact: (emoji: string) => void
  onReply?: () => void
}) {
  const { t } = useTranslation('conversations')
  const opener = useRef<Element | null>(null)
  const change = (next: boolean) => {
    onOpenChange(next)
    if (!next) onPickingChange(false)
  }
  const react = (emoji: string) => {
    change(false)
    onReact(emoji)
  }
  return (
    <PhoneSheet
      open={open}
      onOpenChange={change}
      title={t('actions.more')}
      // The sheet itself takes the focus, so that no action looks chosen.
      onOpenAutoFocus={(event) => {
        opener.current = document.activeElement
        // Opened on the emoji from the keyboard: the search field takes it.
        if (picking) return
        event.preventDefault()
        ;(event.currentTarget as HTMLElement).focus()
      }}
      // Back to where it was, unless what an action has opened took it.
      onCloseAutoFocus={(event) => {
        event.preventDefault()
        const at = document.activeElement
        if (at && at !== document.body && !(event.currentTarget as Element).contains(at)) return
        if (opener.current instanceof HTMLElement) opener.current.focus()
      }}
    >
      {picking ? (
        <EmojiGrid
          autoFocus={false}
          onPick={(emoji) => {
            rememberEmoji(emoji)
            react(emoji)
          }}
        />
      ) : (
        <>
          <p className="flex items-baseline gap-2 px-2 pt-1 pb-1.5 text-xs text-fg-subtle">
            <b className="min-w-0 truncate text-sm font-semibold text-fg">{author}</b>
            <span className="shrink-0">{moment}</span>
          </p>
          <div className="flex gap-0.5">
            {quickReactions(6).map((emoji) => (
              <button
                key={emoji}
                type="button"
                aria-label={t('reactions.reactWith', { emoji })}
                onClick={() => react(emoji)}
                className={reactionClasses}
              >
                <Glyph value={emoji} />
              </button>
            ))}
            <button
              type="button"
              aria-label={t('reactions.add')}
              onClick={() => onPickingChange(true)}
              className={reactionClasses}
            >
              <SmilePlus aria-hidden className={`${iconLg} text-fg-subtle`} />
            </button>
          </div>
          <div aria-hidden className={menuSeparatorClasses} />
          {onReply ? (
            <PhoneSheetItem
              icon={<MessageSquareText aria-hidden />}
              onClick={() => {
                change(false)
                onReply()
              }}
            >
              {t('actions.replyInThread')}
            </PhoneSheetItem>
          ) : null}
          {actions.map((action) => (
            <Fragment key={action.label}>
              {action.danger ? <div aria-hidden className={menuSeparatorClasses} /> : null}
              <PhoneSheetItem
                icon={action.icon}
                danger={action.danger}
                onClick={() => {
                  change(false)
                  action.run()
                }}
              >
                {action.label}
              </PhoneSheetItem>
            </Fragment>
          ))}
        </>
      )}
    </PhoneSheet>
  )
}
