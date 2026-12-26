import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Table2 } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { ProposalCard } from './ProposalCard'
import { answerId, canCopy, Turn, useCopyAnswer } from './Turn'
import type { TurnContext, TurnView } from './Turn'

// How close to the end still counts as reading the newest words.
const FOLLOW_SLACK = 72

/** Moves the keyboard to an answer and brings it into view, clear of the composer. */
export function focusAnswer(key: string) {
  const element = document.getElementById(answerId(key))
  if (!element) return
  element.focus({ preventScroll: true })
  element.scrollIntoView({ block: 'nearest' })
}

/** Keys typed into a field, or inside a menu or a dialog, are theirs. */
function belongsElsewhere(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return Boolean(
    target.isContentEditable ||
    target.closest('input, textarea, select, [role="dialog"], [role="menu"], [role="listbox"]'),
  )
}

/**
 * The questions and answers of a conversation. It does not scroll by itself:
 * it lives in whatever scrolls around it, the sheet on the Ask screen or a
 * docked panel beside a page, with the composer pinned below it.
 *
 * From the keyboard, J and K move between answers, 1 to 9 open a source of the
 * answer the keyboard is on, and C copies it.
 */
export function Thread({ views, context }: { views: TurnView[]; context: TurnContext }) {
  const { t } = useTranslation('ask')
  const [selected, setSelected] = useState<string | null>(null)
  const copy = useCopyAnswer()
  const threadRef = useRef<HTMLDivElement>(null)
  const current = views.some((view) => view.key === selected)
    ? selected
    : (views.at(-1)?.key ?? null)

  const latest = useRef({ views, context, copy })
  useLayoutEffect(() => {
    latest.current = { views, context, copy }
  })

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (belongsElsewhere(event.target)) return
      // Only while reading: from the page itself, or from inside the thread.
      const focus = document.activeElement
      if (focus && focus !== document.body && !threadRef.current?.contains(focus)) return
      const { views, context, copy } = latest.current
      const key = event.key.toLowerCase()
      const on =
        focus instanceof HTMLElement
          ? focus.closest<HTMLElement>('[data-answer]')?.dataset.answer
          : undefined
      const index = views.findIndex((view) => view.key === on)

      if (key === 'j' || key === 'k') {
        if (!views.length) return
        event.preventDefault()
        // From outside the thread, both start at the newest answer.
        const next =
          index === -1
            ? views.length - 1
            : Math.min(views.length - 1, Math.max(0, index + (key === 'j' ? 1 : -1)))
        focusAnswer(views[next]!.key)
        return
      }
      const view = views[index]
      if (!view) return
      if (/^[1-9]$/.test(key)) {
        const source = view.sources?.find(
          (item) => item.state === 'available' && item.number === Number(key),
        )
        if (!source) return
        event.preventDefault()
        context.onOpenSource(source)
      } else if (key === 'c' && !event.shiftKey && canCopy(view.turn)) {
        event.preventDefault()
        void copy(view.turn)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  return (
    <div
      ref={threadRef}
      className="grid gap-6"
      onFocus={(event) => {
        const key = event.target.closest<HTMLElement>('[data-answer]')?.dataset.answer
        if (key) setSelected(key)
      }}
    >
      {views.map((view, index) => (
        <Turn
          key={view.key}
          view={view}
          context={context}
          position={{ index: index + 1, count: views.length }}
          tabbable={view.key === current}
          extra={
            view.proposals?.length || (view.shown && context.onShowRows) ? (
              <div className="@container">
                {view.shown && context.onShowRows ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    className="mt-2.5"
                    onClick={() => context.onShowRows?.(view.shown!)}
                  >
                    <Table2 aria-hidden />
                    {t('turn.showRows')}
                  </Button>
                ) : null}
                {view.proposals?.map((proposal) => (
                  <ProposalCard key={proposal.id} proposal={proposal} locked={!view.turn} />
                ))}
              </div>
            ) : null
          }
        />
      ))}
    </div>
  )
}

/**
 * Keeps the newest words in view while an answer is written, in the element
 * that scrolls the thread, and stops as soon as the person scrolls up to read;
 * scrolling back to the end follows again. `progress` changes whenever the
 * thread grows. Returns whether it is following, for callers that move the
 * scroll position themselves.
 */
export function useFollowAnswer(
  scroller: HTMLElement | null,
  progress: string,
): RefObject<boolean> {
  const followingRef = useRef(true)

  useEffect(() => {
    if (!scroller) return
    const onScroll = () => {
      followingRef.current =
        scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < FOLLOW_SLACK
    }
    scroller.addEventListener('scroll', onScroll, { passive: true })
    return () => scroller.removeEventListener('scroll', onScroll)
  }, [scroller])

  useLayoutEffect(() => {
    if (scroller && followingRef.current) scroller.scrollTo({ top: scroller.scrollHeight })
  }, [scroller, progress])

  return followingRef
}
